"""doc Artifact 専用バンドル（S3 /apps/_docs/<id>/ 複数 Markdown + 画像）ハンドラー。"""

from __future__ import annotations

import json
from pathlib import PurePosixPath
import re
from typing import Any, Callable
import unicodedata

from common.auth_context import AuthContext
from common.ddb import (
    from_ddb_item,
    is_conditional_check_failed,
    now_epoch,
    now_iso,
    to_ddb_item,
    to_ddb_value,
)
from common.http import error_response, get_query_params, json_response
from common.validation import ValidationError, validate_id
from handlers.app_bundles import (
    MAX_BUNDLE_TOTAL_BYTES,
    MAX_FILE_PATH_LENGTH,
    MAX_RESPONSE_CONTENT_CHARS,
    encode_file_content,
    get_header,
    guess_content_type,
    invalidate_cache_path,
    list_existing_objects,
    parse_json_bundle,
    parse_zip_bundle,
    resolve_infra_config,
)

DOC_S3_PREFIX_ROOT = "apps/_docs"
MAX_DOC_BUNDLE_FILES = 100
# body_md（最大 300KB）と同一 META に格納するため、目次メタデータ単体の上限を 60KB に抑える
MAX_BUNDLE_META_BYTES = 60 * 1024

DOC_BUNDLE_ALLOWED_EXTENSIONS = frozenset(
    {
        ".md",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif",
        ".svg",
    }
)

# 同一オリジン SVG 配信時の多層防御として、スクリプト実行・UI 埋め込みに繋がる構文を拒否する
_UNSAFE_SVG_PATTERN = re.compile(
    r"<\s*script\b|<\s*foreignObject\b|\bon[a-z]+\s*=|javascript\s*:",
    re.IGNORECASE,
)


def _validate_doc_artifact_id(raw_id: Any) -> str:
    """doc バンドル対象の Artifact ID を検証する（CloudFront Function の '..' 拒否と整合）。"""
    item_id = validate_id(raw_id)
    if ".." in item_id:
        raise ValidationError(
            "バンドル対象の Artifact ID に '..' は使用できません"
        )
    return item_id


def _validate_doc_bundle_path(raw_path: Any) -> str:
    """doc バンドル内の相対ファイルパスを NFC 正規化・検証する。"""
    if not isinstance(raw_path, str) or not raw_path:
        raise ValidationError("ファイルパスは空でない文字列で指定してください")

    normalized = unicodedata.normalize("NFC", raw_path)
    if len(normalized) > MAX_FILE_PATH_LENGTH:
        raise ValidationError(
            f"ファイルパスは {MAX_FILE_PATH_LENGTH} 文字以内で指定してください: {normalized}"
        )
    if "\\" in normalized or normalized.startswith("/") or normalized.endswith("/"):
        raise ValidationError(f"不正なファイルパスです: {normalized}")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in normalized):
        raise ValidationError(f"ファイルパスに制御文字は使用できません: {normalized}")
    # CloudFront Function が uri.includes('..') を一律 404 で拒否するため、セグメント途中の '..' も禁止する
    if ".." in normalized:
        raise ValidationError(f"ファイルパスに '..' は使用できません: {normalized}")

    parts = normalized.split("/")
    for part in parts:
        if part in ("", ".", ".."):
            raise ValidationError(
                f"ファイルパスに '..' や空セグメントは使用できません: {normalized}"
            )
        # ドットファイル・隠しディレクトリは誤同梱防止のため拒否する
        if part.startswith("."):
            raise ValidationError(
                f"ドット始まりのファイルまたはディレクトリは使用できません: {normalized}"
            )

    ext = PurePosixPath(normalized).suffix.lower()
    if ext not in DOC_BUNDLE_ALLOWED_EXTENSIONS:
        raise ValidationError(
            f"許可されていないファイル拡張子です: {normalized}"
            f"（許可: {sorted(DOC_BUNDLE_ALLOWED_EXTENSIONS)}）"
        )
    return normalized


def _validate_svg_safety(path: str, data: bytes) -> None:
    """SVG ファイルにスクリプト・イベントハンドラ・foreignObject が含まれないことを検証する。"""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValidationError(
            f"SVG ファイル '{path}' は UTF-8 でエンコードしてください"
        ) from exc
    if _UNSAFE_SVG_PATTERN.search(text):
        raise ValidationError(
            f"SVG ファイル '{path}' に許可されていない要素または属性（script / foreignObject / イベント属性等）が含まれています"
        )


def _authorize_doc_artifact(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    item_id: str,
    *,
    require_write: bool,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """親 Artifact を取得し、存在 → role_scopes 認可（403）→ artifact_kind='doc'（400）の順で検証する。"""
    res = ddb_client.get_item(
        TableName=table_name,
        Key=to_ddb_item({"PK": f"ITEM#{item_id}", "SK": "META"}),
    )
    raw = res.get("Item")
    if not raw:
        return None, error_response(
            404, "NOT_FOUND", "指定された Artifact が見つかりません"
        )
    item = from_ddb_item(raw)
    if item.get("type") != "artifact":
        return None, error_response(
            404, "NOT_FOUND", "指定された Artifact が見つかりません"
        )

    # 権限外ロールに artifact_kind 等の情報を漏らさないよう、種別判定より先に認可を検証する
    scopes = item.get("role_scopes") or ["shared"]
    allowed = auth.can_write_roles(scopes) if require_write else auth.can_read_roles(scopes)
    if not allowed:
        action_label = "更新・削除" if require_write else "参照"
        return None, error_response(
            403, "FORBIDDEN", f"この Artifact のバンドルを{action_label}する権限がありません"
        )

    if item.get("artifact_kind", "doc") != "doc":
        return None, error_response(
            400,
            "VALIDATION_ERROR",
            "artifact_kind が 'doc' の Artifact のみバンドルを操作できます",
        )
    return item, None


def deploy_doc_bundle(
    ddb_client: Any,
    table_name: str,
    s3_client: Any,
    cf_client: Any,
    web_bucket: str | None,
    distribution_id: str | None,
    auth: AuthContext,
    item_id: str,
    event: dict[str, Any],
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """JSON または ZIP で送信された doc バンドルを S3 (/apps/_docs/<id>/) へ同期する。"""
    item_id = _validate_doc_artifact_id(item_id)
    artifact, err = _authorize_doc_artifact(
        ddb_client, table_name, auth, item_id, require_write=True
    )
    if err is not None:
        return err
    assert artifact is not None

    bucket, dist_id = resolve_infra_config(web_bucket, distribution_id)
    if not bucket:
        return error_response(
            500, "CONFIG_ERROR", "WEB_BUCKET_NAME が設定されていません"
        )

    content_type_header = get_header(event, "content-type").split(";", 1)[0].strip().lower()
    if content_type_header in ("application/zip", "application/octet-stream"):
        files = parse_zip_bundle(
            event,
            validate_path_fn=_validate_doc_bundle_path,
            max_files=MAX_DOC_BUNDLE_FILES,
            max_total_bytes=MAX_BUNDLE_TOTAL_BYTES,
        )
    elif content_type_header in ("", "application/json"):
        files = parse_json_bundle(
            event,
            validate_path_fn=_validate_doc_bundle_path,
            max_files=MAX_DOC_BUNDLE_FILES,
            max_total_bytes=MAX_BUNDLE_TOTAL_BYTES,
        )
    else:
        raise ValidationError(
            "Content-Type は application/json または application/zip を指定してください"
        )

    if not any(PurePosixPath(f.path).suffix.lower() == ".md" for f in files):
        raise ValidationError("doc バンドルには 1 件以上の .md ファイルが必須です")

    sorted_files = sorted(files, key=lambda x: x.path)
    bundle_meta: list[dict[str, Any]] = []
    for f in sorted_files:
        if PurePosixPath(f.path).suffix.lower() == ".svg":
            _validate_svg_safety(f.path, f.data)
        bundle_meta.append(
            {
                "path": f.path,
                "size": len(f.data),
                "content_type": f.content_type,
            }
        )

    # S3 書き込み前に META 保存用の目次サイズ上限を検証する（DynamoDB 400KB 上限の保護）
    meta_bytes = len(json.dumps(bundle_meta, ensure_ascii=False).encode("utf-8"))
    if meta_bytes > MAX_BUNDLE_META_BYTES:
        raise ValidationError(
            f"バンドル目次のメタデータサイズ（{meta_bytes} bytes）が上限（{MAX_BUNDLE_META_BYTES} bytes）を超えています"
        )

    prefix = f"{DOC_S3_PREFIX_ROOT}/{item_id}/"
    existing_objects = list_existing_objects(s3_client, bucket, prefix)
    existing_keys = {obj["Key"] for obj in existing_objects if "Key" in obj}

    uploaded_paths: list[str] = []
    new_keys: set[str] = set()
    total_bytes = 0

    for f in sorted_files:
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

    epoch = (now_fn or now_epoch)()
    timestamp = now_iso(epoch)
    try:
        ddb_client.update_item(
            TableName=table_name,
            Key=to_ddb_item({"PK": f"ITEM#{item_id}", "SK": "META"}),
            UpdateExpression=(
                "SET bundle_files = :files, bundle_file_count = :count, "
                "updated_at = :ts, GSI1SK = :gsi1sk"
            ),
            ConditionExpression=(
                "attribute_exists(PK) AND "
                "(artifact_kind = :doc OR attribute_not_exists(artifact_kind))"
            ),
            ExpressionAttributeValues={
                ":files": to_ddb_value(bundle_meta),
                ":count": to_ddb_value(len(bundle_meta)),
                ":ts": to_ddb_value(timestamp),
                ":gsi1sk": to_ddb_value(f"{timestamp}#{item_id}"),
                ":doc": to_ddb_value("doc"),
            },
        )
    except Exception as exc:
        if is_conditional_check_failed(exc):
            return error_response(
                409,
                "CONFLICT",
                "更新中に Artifact の状態が変更されました。最新を確認してください",
            )
        raise

    invalidation_id = invalidate_cache_path(
        cf_client, dist_id, f"/{DOC_S3_PREFIX_ROOT}/{item_id}/*", f"doc-{item_id}", now_fn
    )

    return json_response(
        200,
        {
            "artifact_id": item_id,
            "url_path": f"/{DOC_S3_PREFIX_ROOT}/{item_id}/",
            "uploaded": uploaded_paths,
            "deleted": deleted_paths,
            "total_bytes": total_bytes,
            "bundle_file_count": len(bundle_meta),
            "invalidation_id": invalidation_id,
        },
    )


def get_doc_bundle(
    ddb_client: Any,
    table_name: str,
    s3_client: Any,
    web_bucket: str | None,
    auth: AuthContext,
    item_id: str,
    event: dict[str, Any],
) -> dict[str, Any]:
    """doc Artifact のバンドルファイル一覧（任意で中身込み）を返す。"""
    item_id = _validate_doc_artifact_id(item_id)
    artifact, err = _authorize_doc_artifact(
        ddb_client, table_name, auth, item_id, require_write=False
    )
    if err is not None:
        return err
    assert artifact is not None

    bucket, _ = resolve_infra_config(web_bucket, None)
    if not bucket:
        return error_response(
            500, "CONFIG_ERROR", "WEB_BUCKET_NAME が設定されていません"
        )

    prefix = f"{DOC_S3_PREFIX_ROOT}/{item_id}/"
    objects = list_existing_objects(s3_client, bucket, prefix)
    if not objects:
        return error_response(
            404, "NOT_FOUND", f"Artifact '{item_id}' のバンドルは見つかりません"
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
            "content_type": guess_content_type(rel_path),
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
            "artifact_id": item_id,
            "url_path": f"/{DOC_S3_PREFIX_ROOT}/{item_id}/",
            "files": files_meta,
        },
    )


def get_doc_bundle_file(
    ddb_client: Any,
    table_name: str,
    s3_client: Any,
    web_bucket: str | None,
    auth: AuthContext,
    item_id: str,
    file_path: str,
) -> dict[str, Any]:
    """doc Artifact バンドル内の単一ファイルを取得する。"""
    item_id = _validate_doc_artifact_id(item_id)
    artifact, err = _authorize_doc_artifact(
        ddb_client, table_name, auth, item_id, require_write=False
    )
    if err is not None:
        return err
    assert artifact is not None

    clean_path = _validate_doc_bundle_path(file_path)
    bucket, _ = resolve_infra_config(web_bucket, None)
    if not bucket:
        return error_response(
            500, "CONFIG_ERROR", "WEB_BUCKET_NAME が設定されていません"
        )

    key = f"{DOC_S3_PREFIX_ROOT}/{item_id}/{clean_path}"
    try:
        res = s3_client.get_object(Bucket=bucket, Key=key)
    except Exception as exc:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code")
        if code in ("NoSuchKey", "404"):
            return error_response(
                404, "NOT_FOUND", f"ファイル '{clean_path}' が見つかりません"
            )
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
            "artifact_id": item_id,
            "path": clean_path,
            "size": len(raw),
            "content_type": res.get("ContentType", guess_content_type(clean_path)),
            "encoding": encoding,
            "content": content,
        },
    )


def delete_doc_bundle(
    ddb_client: Any,
    table_name: str,
    s3_client: Any,
    cf_client: Any,
    web_bucket: str | None,
    distribution_id: str | None,
    auth: AuthContext,
    item_id: str,
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """doc Artifact のバンドル（/apps/_docs/<id>/*）を全削除しメタデータもクリアする。"""
    item_id = _validate_doc_artifact_id(item_id)
    artifact, err = _authorize_doc_artifact(
        ddb_client, table_name, auth, item_id, require_write=True
    )
    if err is not None:
        return err
    assert artifact is not None

    bucket, dist_id = resolve_infra_config(web_bucket, distribution_id)
    if not bucket:
        return error_response(
            500, "CONFIG_ERROR", "WEB_BUCKET_NAME が設定されていません"
        )

    prefix = f"{DOC_S3_PREFIX_ROOT}/{item_id}/"
    objects = list_existing_objects(s3_client, bucket, prefix)
    has_meta_bundle = bool(
        artifact.get("bundle_files") or artifact.get("bundle_file_count")
    )
    # S3 削除後に META 更新だけ失敗した不整合をリトライで解消できるよう、META 残存時は続行する
    if not objects and not has_meta_bundle:
        return error_response(
            404, "NOT_FOUND", f"Artifact '{item_id}' のバンドルは見つかりません"
        )

    deleted_paths: list[str] = []
    for obj in sorted(objects, key=lambda o: str(o.get("Key", ""))):
        key = str(obj["Key"])
        s3_client.delete_object(Bucket=bucket, Key=key)
        deleted_paths.append(key.removeprefix(prefix))

    epoch = (now_fn or now_epoch)()
    timestamp = now_iso(epoch)
    ddb_client.update_item(
        TableName=table_name,
        Key=to_ddb_item({"PK": f"ITEM#{item_id}", "SK": "META"}),
        UpdateExpression=(
            "REMOVE bundle_files, bundle_file_count "
            "SET updated_at = :ts, GSI1SK = :gsi1sk"
        ),
        ConditionExpression="attribute_exists(PK)",
        ExpressionAttributeValues={
            ":ts": to_ddb_value(timestamp),
            ":gsi1sk": to_ddb_value(f"{timestamp}#{item_id}"),
        },
    )

    invalidation_id = (
        invalidate_cache_path(
            cf_client, dist_id, f"/{DOC_S3_PREFIX_ROOT}/{item_id}/*", f"doc-{item_id}", now_fn
        )
        if deleted_paths
        else None
    )

    return json_response(
        200,
        {
            "deleted": True,
            "artifact_id": item_id,
            "deleted_files": deleted_paths,
            "invalidation_id": invalidation_id,
        },
    )
