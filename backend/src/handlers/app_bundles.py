"""個別 Artifact PWA バンドル（S3 配信ファイル群）の API 経由デプロイ・取得・削除ハンドラー。"""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
import io
import mimetypes
import os
from pathlib import PurePosixPath
import time
from typing import Any, Callable
import zipfile

from common.auth_context import AuthContext
from common.http import error_response, get_query_params, json_response, parse_json_body
from common.validation import RESERVED_APP_SLUGS, ValidationError, validate_slug

MAX_BUNDLE_FILES = 50
MAX_BUNDLE_TOTAL_BYTES = 4 * 1024 * 1024  # 4 MiB（Lambda 同期ペイロード 6MB 上限に余白確保）
# GET レスポンスは base64 化や JSON エスケープで膨張するため、エンコード後文字列長で別途上限を設ける
MAX_RESPONSE_CONTENT_CHARS = 4 * 1024 * 1024
MAX_FILE_PATH_LENGTH = 256

ALLOWED_EXTENSIONS = frozenset(
    {
        ".html",
        ".js",
        ".mjs",
        ".css",
        ".json",
        ".webmanifest",
        ".svg",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif",
        ".ico",
        ".txt",
        ".md",
        ".woff2",
    }
)

_TEXT_EXTENSIONS = frozenset(
    {
        ".html",
        ".js",
        ".mjs",
        ".css",
        ".json",
        ".webmanifest",
        ".svg",
        ".txt",
        ".md",
    }
)

_EXPLICIT_CONTENT_TYPES: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".woff2": "font/woff2",
}

_s3_client: Any = None
_cf_client: Any = None


@dataclass(frozen=True)
class BundleFile:
    """検証済みのデプロイ対象ファイル。"""

    path: str
    data: bytes
    content_type: str


def get_s3_client() -> Any:
    """S3 クライアントを遅延初期化して返す。"""
    global _s3_client
    if _s3_client is None:
        import boto3

        _s3_client = boto3.client("s3")
    return _s3_client


def get_cloudfront_client() -> Any:
    """CloudFront クライアントを遅延初期化して返す。"""
    global _cf_client
    if _cf_client is None:
        import boto3

        _cf_client = boto3.client("cloudfront")
    return _cf_client


def _get_header(event: dict[str, Any], name: str) -> str:
    """HTTP ヘッダーを大文字小文字非依存で取得する。"""
    headers = event.get("headers")
    if not isinstance(headers, dict):
        return ""
    target = name.lower()
    for k, v in headers.items():
        if str(k).lower() == target and isinstance(v, str):
            return v
    return ""


def _validate_bundle_path(raw_path: Any) -> str:
    """バンドル内の相対ファイルパスを検証する（パストラバーサル・不正拡張子を拒否）。"""
    if not isinstance(raw_path, str) or not raw_path:
        raise ValidationError("ファイルパスは空でない文字列で指定してください")
    if len(raw_path) > MAX_FILE_PATH_LENGTH:
        raise ValidationError(
            f"ファイルパスは {MAX_FILE_PATH_LENGTH} 文字以内で指定してください: {raw_path}"
        )
    if "\\" in raw_path or raw_path.startswith("/") or raw_path.endswith("/"):
        raise ValidationError(f"不正なファイルパスです: {raw_path}")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_path):
        raise ValidationError(f"ファイルパスに制御文字は使用できません: {raw_path}")

    parts = raw_path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValidationError(f"ファイルパスに '..' や空セグメントは使用できません: {raw_path}")

    ext = PurePosixPath(raw_path).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValidationError(
            f"許可されていないファイル拡張子です: {raw_path}（許可: {sorted(ALLOWED_EXTENSIONS)}）"
        )
    return raw_path


def guess_content_type(file_path: str) -> str:
    """拡張子ホワイトリストに基づきサーバー側で安全な Content-Type を決定する。"""
    ext = PurePosixPath(file_path).suffix.lower()
    if ext in _EXPLICIT_CONTENT_TYPES:
        return _EXPLICIT_CONTENT_TYPES[ext]
    guessed, _ = mimetypes.guess_type(file_path)
    return guessed or "application/octet-stream"


def parse_json_bundle(
    event: dict[str, Any],
    validate_path_fn: Callable[[Any], str] = _validate_bundle_path,
    max_files: int = MAX_BUNDLE_FILES,
    max_total_bytes: int = MAX_BUNDLE_TOTAL_BYTES,
) -> list[BundleFile]:
    """JSON 形式のバンドル定義を解析・検証してファイル一覧を返す。"""
    try:
        body = parse_json_body(event)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    files_obj = body.get("files")
    if not isinstance(files_obj, dict) or not files_obj:
        raise ValidationError("files は 1 件以上のファイル定義を含むオブジェクトで指定してください")

    if len(files_obj) > max_files:
        raise ValidationError(
            f"ファイル数が上限（{max_files} 件）を超えています"
        )

    parsed_files: list[BundleFile] = []
    seen_paths: set[str] = set()
    total_bytes = 0

    for raw_path, spec in files_obj.items():
        clean_path = validate_path_fn(raw_path)
        if clean_path in seen_paths:
            raise ValidationError(f"正規化後のファイルパスが重複しています: {clean_path}")
        seen_paths.add(clean_path)

        if isinstance(spec, str):
            data = spec.encode("utf-8")
            content_type = guess_content_type(clean_path)
        elif isinstance(spec, dict):
            content = spec.get("content")
            if not isinstance(content, str):
                raise ValidationError(f"ファイル '{clean_path}' の content は文字列で指定してください")
            encoding = spec.get("encoding", "utf-8")
            if encoding == "utf-8":
                data = content.encode("utf-8")
            elif encoding == "base64":
                try:
                    data = base64.b64decode(content, validate=True)
                except (binascii.Error, ValueError) as exc:
                    raise ValidationError(
                        f"ファイル '{clean_path}' の base64 デコードに失敗しました"
                    ) from exc
            else:
                raise ValidationError(
                    f"ファイル '{clean_path}' の encoding は 'utf-8' または 'base64' を指定してください"
                )
            content_type = guess_content_type(clean_path)
        else:
            raise ValidationError(
                f"ファイル '{clean_path}' の定義は文字列またはオブジェクトで指定してください"
            )

        total_bytes += len(data)
        if total_bytes > max_total_bytes:
            raise ValidationError(
                f"バンドルの合計サイズが上限（{max_total_bytes} bytes）を超えています"
            )

        parsed_files.append(
            BundleFile(path=clean_path, data=data, content_type=content_type)
        )

    return parsed_files


def _extract_raw_bytes(event: dict[str, Any]) -> bytes:
    """HTTP API イベントからバイナリボディを復元する。"""
    raw_body = event.get("body")
    if raw_body is None or raw_body == "":
        raise ValidationError("リクエストボディが空です")
    if isinstance(raw_body, bytes):
        return raw_body
    if not isinstance(raw_body, str):
        raise ValidationError("リクエストボディの形式が不正です")

    if event.get("isBase64Encoded"):
        try:
            return base64.b64decode(raw_body)
        except (binascii.Error, ValueError) as exc:
            raise ValidationError("Base64 デコードに失敗しました") from exc
    return raw_body.encode("latin-1")


def parse_zip_bundle(
    event: dict[str, Any],
    validate_path_fn: Callable[[Any], str] = _validate_bundle_path,
    max_files: int = MAX_BUNDLE_FILES,
    max_total_bytes: int = MAX_BUNDLE_TOTAL_BYTES,
) -> list[BundleFile]:
    """ZIP 形式のバンドルを展開・検証してファイル一覧を返す（ZIP 爆弾対策込み）。"""
    raw_bytes = _extract_raw_bytes(event)
    if len(raw_bytes) > max_total_bytes:
        raise ValidationError(
            f"ZIP ペイロードサイズが上限（{max_total_bytes} bytes）を超えています"
        )

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes))
    except zipfile.BadZipFile as exc:
        raise ValidationError("ZIP ファイルの形式が不正です") from exc

    parsed_files: list[BundleFile] = []
    seen_paths: set[str] = set()
    total_bytes = 0

    with zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            clean_path = validate_path_fn(info.filename)
            if clean_path in seen_paths:
                raise ValidationError(f"ZIP 内に重複パスが存在します: {clean_path}")
            seen_paths.add(clean_path)

            if len(seen_paths) > max_files:
                raise ValidationError(
                    f"ファイル数が上限（{max_files} 件）を超えています"
                )

            # 展開前に宣言サイズでも上限チェックし、さらに読み込み時もチャンク上限を強制する
            remaining = max_total_bytes - total_bytes
            with zf.open(info, "r") as member:
                data = member.read(remaining + 1)
            if len(data) > remaining:
                raise ValidationError(
                    f"ZIP 展開後の合計サイズが上限（{max_total_bytes} bytes）を超えています"
                )
            total_bytes += len(data)

            parsed_files.append(
                BundleFile(
                    path=clean_path,
                    data=data,
                    content_type=guess_content_type(clean_path),
                )
            )

    if not parsed_files:
        raise ValidationError("ZIP 内にデプロイ対象ファイルが含まれていません")

    return parsed_files


def list_existing_objects(s3_client: Any, bucket: str, prefix: str) -> list[dict[str, Any]]:
    """指定プレフィックス配下の S3 オブジェクトメタデータ一覧をページネーション取得する。"""
    objects: list[dict[str, Any]] = []
    token: str | None = None
    while True:
        kwargs: dict[str, Any] = {"Bucket": bucket, "Prefix": prefix}
        if token is not None:
            kwargs["ContinuationToken"] = token
        res = s3_client.list_objects_v2(**kwargs)
        for obj in res.get("Contents", []):
            objects.append(obj)
        if not res.get("IsTruncated"):
            break
        token = res.get("NextContinuationToken")
        if not token:
            break
    return objects


def invalidate_cache_path(
    cf_client: Any,
    distribution_id: str | None,
    path_pattern: str,
    caller_prefix: str,
    now_fn: Callable[[], int] | None,
) -> str | None:
    """指定パスパターンの CloudFront キャッシュを無効化する（distribution_id 未設定時はスキップ）。"""
    if not distribution_id:
        return None
    ts = (now_fn or (lambda: int(time.time())))()
    caller_ref = f"agent-hub-{caller_prefix}-{ts}-{time.monotonic_ns()}"
    res = cf_client.create_invalidation(
        DistributionId=distribution_id,
        InvalidationBatch={
            "Paths": {"Quantity": 1, "Items": [path_pattern]},
            "CallerReference": caller_ref,
        },
    )
    return res.get("Invalidation", {}).get("Id")


def encode_file_content(file_path: str, raw_bytes: bytes) -> tuple[str, str]:
    """テキスト系ファイルは UTF-8、バイナリは base64 でエンコードして返す。"""
    ext = PurePosixPath(file_path).suffix.lower()
    if ext in _TEXT_EXTENSIONS:
        try:
            return raw_bytes.decode("utf-8"), "utf-8"
        except UnicodeDecodeError:
            pass
    return base64.b64encode(raw_bytes).decode("ascii"), "base64"


def resolve_infra_config(
    web_bucket: str | None,
    distribution_id: str | None,
) -> tuple[str, str | None]:
    """環境変数または引数から配信 S3 バケット名と Distribution ID を解決する。"""
    bucket = web_bucket or os.environ.get("WEB_BUCKET_NAME", "")
    dist = distribution_id if distribution_id is not None else os.environ.get("DISTRIBUTION_ID", "")
    return bucket, (dist or None)


def get_header(event: dict[str, Any], name: str) -> str:
    """HTTP ヘッダーを大文字小文字非依存で取得する。"""
    return _get_header(event, name)


def deploy_bundle(
    s3_client: Any,
    cf_client: Any,
    web_bucket: str | None,
    distribution_id: str | None,
    auth: AuthContext,
    slug: str,
    event: dict[str, Any],
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """JSON または ZIP で送信された PWA バンドルを S3 (/apps/<slug>/) へ同期デプロイする。"""
    slug = validate_slug(slug)
    if slug in RESERVED_APP_SLUGS:
        return error_response(
            403,
            "FORBIDDEN",
            f"システム予約アプリ '{slug}' は API 経由で変更できません（CDK デプロイを使用してください）",
        )
    if not auth.can_deploy_app(slug):
        return error_response(
            403, "FORBIDDEN", f"アプリ '{slug}' のデプロイ権限がありません"
        )

    bucket, dist_id = resolve_infra_config(web_bucket, distribution_id)
    if not bucket:
        return error_response(
            500, "CONFIG_ERROR", "WEB_BUCKET_NAME が設定されていません"
        )

    content_type_header = _get_header(event, "content-type").split(";", 1)[0].strip().lower()
    if content_type_header in ("application/zip", "application/octet-stream"):
        files = parse_zip_bundle(event)
    elif content_type_header in ("", "application/json"):
        files = parse_json_bundle(event)
    else:
        raise ValidationError(
            "Content-Type は application/json または application/zip を指定してください"
        )

    rel_paths = {f.path for f in files}
    if "index.html" not in rel_paths:
        raise ValidationError("PWA バンドルにはルート直下の 'index.html' が必須です")

    prefix = f"apps/{slug}/"
    existing_objects = list_existing_objects(s3_client, bucket, prefix)
    existing_keys = {obj["Key"] for obj in existing_objects if "Key" in obj}

    uploaded_paths: list[str] = []
    new_keys: set[str] = set()
    total_bytes = 0

    for f in sorted(files, key=lambda x: x.path):
        key = f"{prefix}{f.path}"
        new_keys.add(key)
        s3_client.put_object(
            Bucket=bucket,
            Key=key,
            Body=f.data,
            ContentType=f.content_type,
            CacheControl="no-cache",
        )
        uploaded_paths.append(f.path)
        total_bytes += len(f.data)

    stale_keys = sorted(existing_keys - new_keys)
    deleted_paths: list[str] = []
    for key in stale_keys:
        s3_client.delete_object(Bucket=bucket, Key=key)
        deleted_paths.append(key.removeprefix(prefix))

    invalidation_id = invalidate_cache_path(
        cf_client, dist_id, f"/apps/{slug}/*", slug, now_fn
    )

    return json_response(
        200,
        {
            "app_slug": slug,
            "url_path": f"/apps/{slug}/",
            "uploaded": uploaded_paths,
            "deleted": deleted_paths,
            "total_bytes": total_bytes,
            "invalidation_id": invalidation_id,
        },
    )


def get_bundle(
    s3_client: Any,
    web_bucket: str | None,
    auth: AuthContext,
    slug: str,
    event: dict[str, Any],
) -> dict[str, Any]:
    """デプロイ済み PWA バンドルのファイル一覧（任意で中身込み）を返す。"""
    slug = validate_slug(slug)
    if not auth.can_deploy_app(slug):
        return error_response(
            403, "FORBIDDEN", f"アプリ '{slug}' のバンドル参照権限がありません"
        )

    bucket, _ = resolve_infra_config(web_bucket, None)
    if not bucket:
        return error_response(
            500, "CONFIG_ERROR", "WEB_BUCKET_NAME が設定されていません"
        )

    prefix = f"apps/{slug}/"
    objects = list_existing_objects(s3_client, bucket, prefix)
    if not objects:
        return error_response(
            404, "NOT_FOUND", f"アプリ '{slug}' のバンドルは見つかりません"
        )

    params = get_query_params(event)
    include_content = params.get("include_content", "").lower() in ("true", "1", "yes")

    files_meta: list[dict[str, Any]] = []
    total_content_chars = 0

    for obj in sorted(objects, key=lambda o: str(o.get("Key", ""))):
        key = str(obj.get("Key", ""))
        rel_path = key.removeprefix(prefix)
        if not rel_path:
            continue
        size = int(obj.get("Size", 0))
        entry: dict[str, Any] = {
            "path": rel_path,
            "size": size,
        }
        if "LastModified" in obj and obj["LastModified"] is not None:
            lm = obj["LastModified"]
            entry["last_modified"] = lm.isoformat() if hasattr(lm, "isoformat") else str(lm)

        if include_content:
            if size > MAX_BUNDLE_TOTAL_BYTES:
                return error_response(
                    413,
                    "PAYLOAD_TOO_LARGE",
                    "バンドル合計サイズが上限を超えるため個別ファイル取得を使用してください",
                )
            res = s3_client.get_object(Bucket=bucket, Key=key)
            raw = res["Body"].read(MAX_BUNDLE_TOTAL_BYTES + 1)
            if len(raw) > MAX_BUNDLE_TOTAL_BYTES:
                return error_response(
                    413,
                    "PAYLOAD_TOO_LARGE",
                    "バンドル合計サイズが上限を超えるため個別ファイル取得を使用してください",
                )
            content, encoding = encode_file_content(rel_path, raw)
            total_content_chars += len(content)
            if total_content_chars > MAX_RESPONSE_CONTENT_CHARS:
                return error_response(
                    413,
                    "PAYLOAD_TOO_LARGE",
                    "バンドル合計サイズが上限を超えるため個別ファイル取得を使用してください",
                )
            entry["content_type"] = res.get("ContentType", guess_content_type(rel_path))
            entry["encoding"] = encoding
            entry["content"] = content

        files_meta.append(entry)

    return json_response(
        200,
        {
            "app_slug": slug,
            "url_path": f"/apps/{slug}/",
            "files": files_meta,
        },
    )


def get_bundle_file(
    s3_client: Any,
    web_bucket: str | None,
    auth: AuthContext,
    slug: str,
    file_path: str,
) -> dict[str, Any]:
    """デプロイ済み PWA バンドル内の単一ファイルを取得する。"""
    slug = validate_slug(slug)
    if not auth.can_deploy_app(slug):
        return error_response(
            403, "FORBIDDEN", f"アプリ '{slug}' のバンドル参照権限がありません"
        )

    clean_path = _validate_bundle_path(file_path)
    bucket, _ = resolve_infra_config(web_bucket, None)
    if not bucket:
        return error_response(
            500, "CONFIG_ERROR", "WEB_BUCKET_NAME が設定されていません"
        )

    key = f"apps/{slug}/{clean_path}"
    try:
        res = s3_client.get_object(Bucket=bucket, Key=key)
    except Exception as exc:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code")
        if code in ("NoSuchKey", "404"):
            return error_response(404, "NOT_FOUND", f"ファイル '{clean_path}' が見つかりません")
        raise

    content_length = res.get("ContentLength")
    if isinstance(content_length, int) and content_length > MAX_BUNDLE_TOTAL_BYTES:
        return error_response(
            413,
            "PAYLOAD_TOO_LARGE",
            f"ファイル '{clean_path}' のサイズが上限を超えています",
        )

    raw = res["Body"].read(MAX_BUNDLE_TOTAL_BYTES + 1)
    if len(raw) > MAX_BUNDLE_TOTAL_BYTES:
        return error_response(
            413,
            "PAYLOAD_TOO_LARGE",
            f"ファイル '{clean_path}' のサイズが上限を超えています",
        )
    content, encoding = encode_file_content(clean_path, raw)
    if len(content) > MAX_RESPONSE_CONTENT_CHARS:
        return error_response(
            413,
            "PAYLOAD_TOO_LARGE",
            f"ファイル '{clean_path}' のレスポンスサイズが上限を超えています",
        )
    return json_response(
        200,
        {
            "app_slug": slug,
            "path": clean_path,
            "size": len(raw),
            "content_type": res.get("ContentType", guess_content_type(clean_path)),
            "encoding": encoding,
            "content": content,
        },
    )


def delete_bundle(
    s3_client: Any,
    cf_client: Any,
    web_bucket: str | None,
    distribution_id: str | None,
    auth: AuthContext,
    slug: str,
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """デプロイ済み PWA バンドル（/apps/<slug>/*）を全削除しキャッシュを無効化する。"""
    slug = validate_slug(slug)
    if slug in RESERVED_APP_SLUGS:
        return error_response(
            403,
            "FORBIDDEN",
            f"システム予約アプリ '{slug}' は API 経由で削除できません",
        )
    if not auth.can_deploy_app(slug):
        return error_response(
            403, "FORBIDDEN", f"アプリ '{slug}' の削除権限がありません"
        )

    bucket, dist_id = resolve_infra_config(web_bucket, distribution_id)
    if not bucket:
        return error_response(
            500, "CONFIG_ERROR", "WEB_BUCKET_NAME が設定されていません"
        )

    prefix = f"apps/{slug}/"
    objects = list_existing_objects(s3_client, bucket, prefix)
    if not objects:
        return error_response(
            404, "NOT_FOUND", f"アプリ '{slug}' のバンドルは見つかりません"
        )

    deleted_paths: list[str] = []
    for obj in sorted(objects, key=lambda o: str(o.get("Key", ""))):
        key = str(obj["Key"])
        s3_client.delete_object(Bucket=bucket, Key=key)
        deleted_paths.append(key.removeprefix(prefix))

    invalidation_id = invalidate_cache_path(
        cf_client, dist_id, f"/apps/{slug}/*", slug, now_fn
    )

    return json_response(
        200,
        {
            "deleted": True,
            "app_slug": slug,
            "deleted_files": deleted_paths,
            "invalidation_id": invalidation_id,
        },
    )
