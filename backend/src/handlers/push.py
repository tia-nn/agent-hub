"""PWA プッシュ通知（VAPID / Web Push）購読管理・送信ハンドラー。"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
from typing import Any, Callable
from urllib.parse import unquote, urljoin, urlparse

from common.auth_context import AuthContext
from common.ddb import (
    from_ddb_item,
    get_error_code,
    now_epoch,
    now_iso,
    to_ddb_item,
    to_ddb_value,
)
from common.http import error_response, json_response, parse_json_body
from common.validation import ValidationError, validate_non_empty_str, validate_slug

logger = logging.getLogger(__name__)

_DEFAULT_VAPID_PUBLIC_KEY_PARAM_NAME = "/agent-hub/vapid-public-key"
_DEFAULT_VAPID_CACHE_TTL_SECONDS = 300
_PUSH_PK_PREFIX = "PUSH#"
_SUB_SK_PREFIX = "SUB#"

_MAX_ENDPOINT_LEN = 2048
_MAX_TITLE_LEN = 200
_MAX_BODY_LEN = 1000
_MAX_URL_LEN = 512
_MAX_TAG_LEN = 128
# RFC 8291 (aes128gcm) 上限 4096B - ヘッダ 86B - デリミタ 1B - GCM タグ 16B = 3993B
_MAX_PAYLOAD_BYTES = 3993
_MAX_SUBSCRIPTIONS_PER_APP = 100
_DEFAULT_TTL_SECONDS = 86400
_MAX_TTL_SECONDS = 2419200  # 28 日
_VALID_URGENCIES = frozenset({"very-low", "low", "normal", "high"})

_BASE64URL_PATTERN = re.compile(r"^[A-Za-z0-9_-]+={0,2}$")
_HOST_LABEL_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_EXACT_PUSH_HOSTS = frozenset(
    {
        "fcm.googleapis.com",
        "web.push.apple.com",
        "updates.push.services.mozilla.com",
    }
)
_SUFFIX_PUSH_HOSTS = (
    ".push.apple.com",
    ".notify.windows.com",
)

_lambda_client: Any = None
_cached_vapid_param: str | None = None
_cached_vapid_public_key: str | None = None
_cached_vapid_expires_at: int = 0


def get_lambda_client() -> Any:
    """Lambda クライアントを遅延初期化して返す。"""
    global _lambda_client
    if _lambda_client is None:
        import boto3

        _lambda_client = boto3.client("lambda")
    return _lambda_client


def clear_vapid_cache() -> None:
    """テストや鍵ローテーション検証用に VAPID 公開鍵キャッシュを初期化する。"""
    global _cached_vapid_param, _cached_vapid_public_key, _cached_vapid_expires_at
    _cached_vapid_param = None
    _cached_vapid_public_key = None
    _cached_vapid_expires_at = 0


def _resolve_vapid_public_key_param_name(param_name: str | None) -> str:
    return (
        param_name
        or os.environ.get("VAPID_PUBLIC_KEY_PARAM_NAME")
        or _DEFAULT_VAPID_PUBLIC_KEY_PARAM_NAME
    )


def _resolve_vapid_cache_ttl_seconds() -> int:
    raw = os.environ.get("VAPID_CACHE_TTL_SECONDS")
    if raw is None or not raw.strip():
        return _DEFAULT_VAPID_CACHE_TTL_SECONDS
    try:
        parsed = int(raw.strip())
    except ValueError:
        return _DEFAULT_VAPID_CACHE_TTL_SECONDS
    if parsed < 0:
        return _DEFAULT_VAPID_CACHE_TTL_SECONDS
    return parsed


def _resolve_push_sender_function_name(function_name: str | None) -> str:
    return (
        function_name or os.environ.get("PUSH_SENDER_FUNCTION_NAME", "")
    ).strip()


def _endpoint_hash(endpoint: str) -> str:
    """購読エンドポイント URL の SHA-256（hex）を返す。"""
    return hashlib.sha256(endpoint.encode("utf-8")).hexdigest()


def _has_control_char(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def _decode_base64url(value: Any, field_name: str) -> tuple[str, bytes]:
    """base64url 形式を検証し、パディング除去済み文字列とデコード済みバイト列を返す。"""
    if not isinstance(value, str) or not value or not _BASE64URL_PATTERN.match(value):
        raise ValidationError(f"{field_name} は base64url 形式で指定してください")
    stripped = value.rstrip("=")
    if not stripped:
        raise ValidationError(f"{field_name} は base64url 形式で指定してください")
    padding = "=" * ((4 - len(stripped) % 4) % 4)
    try:
        decoded = base64.urlsafe_b64decode(stripped + padding)
    except Exception as exc:
        raise ValidationError(f"{field_name} の base64url デコードに失敗しました") from exc
    return stripped, decoded


def _is_allowed_push_host(hostname: str) -> bool:
    """既知の主要 Web Push サービスホストのみ許可する（SSRF 対策）。"""
    host = hostname.lower()
    if host in _EXACT_PUSH_HOSTS:
        return True
    for suffix in _SUFFIX_PUSH_HOSTS:
        if host.endswith(suffix):
            prefix = host[: -len(suffix)]
            if not prefix:
                return False
            labels = prefix.split(".")
            if all(_HOST_LABEL_PATTERN.match(label) for label in labels):
                return True
    return False


def validate_push_endpoint(value: Any) -> str:
    """PushSubscription の endpoint を検証する（https + 既知ホストのみ許可）。"""
    if not isinstance(value, str):
        raise ValidationError("endpoint は文字列で指定してください")
    if _has_control_char(value):
        raise ValidationError("endpoint に制御文字を含めることはできません")
    endpoint = value.strip()
    if not endpoint or len(endpoint) > _MAX_ENDPOINT_LEN:
        raise ValidationError(
            f"endpoint は 1〜{_MAX_ENDPOINT_LEN} 文字の URL で指定してください"
        )
    if any(ch.isspace() for ch in endpoint):
        raise ValidationError("endpoint に空白文字を含めることはできません")
    if "#" in endpoint:
        raise ValidationError("endpoint にフラグメント（#）を含めることはできません")

    parsed = urlparse(endpoint)
    if parsed.scheme.lower() != "https":
        raise ValidationError("endpoint は https URL である必要があります")
    if parsed.fragment:
        raise ValidationError("endpoint にフラグメント（#）を含めることはできません")
    if parsed.username is not None or parsed.password is not None:
        raise ValidationError("endpoint に認証情報を含めることはできません")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValidationError("endpoint のポート指定が不正です") from exc
    if port is not None and port != 443:
        raise ValidationError("endpoint に非標準ポートは指定できません")
    if not parsed.hostname or not _is_allowed_push_host(parsed.hostname):
        raise ValidationError("endpoint のホストは許可されたプッシュサービスではありません")
    if not parsed.path or parsed.path == "/":
        raise ValidationError("endpoint のパスが不正です")
    return endpoint


def validate_push_keys(value: Any) -> dict[str, str]:
    """PushSubscription の keys（p256dh / auth）を検証する。"""
    if not isinstance(value, dict):
        raise ValidationError("keys はオブジェクトで指定してください")
    p256dh_norm, p256dh_bytes = _decode_base64url(value.get("p256dh"), "keys.p256dh")
    if len(p256dh_bytes) != 65 or p256dh_bytes[0] != 0x04:
        raise ValidationError(
            "keys.p256dh は非圧縮 P-256 公開鍵（65 バイト）の base64url である必要があります"
        )
    auth_norm, auth_bytes = _decode_base64url(value.get("auth"), "keys.auth")
    if len(auth_bytes) != 16:
        raise ValidationError(
            "keys.auth は 16 バイトの base64url である必要があります"
        )
    return {"p256dh": p256dh_norm, "auth": auth_norm}


def validate_notification_url(value: Any, slug: str) -> str:
    """通知クリック時の遷移先 URL を自アプリ配下（/apps/{slug}/ 始まり）の同一オリジン相対パスのみ許可する。"""
    app_prefix = f"/apps/{slug}/"
    if value is None:
        return app_prefix
    if not isinstance(value, str):
        raise ValidationError("url は文字列で指定してください")
    if _has_control_char(value):
        raise ValidationError("url に制御文字を含めることはできません")
    url = value.strip()
    if not url:
        return app_prefix
    if len(url) > _MAX_URL_LEN:
        raise ValidationError(f"url は {_MAX_URL_LEN} 文字以内で指定してください")
    if not url.startswith("/") or url.startswith("//") or "\\" in url:
        raise ValidationError(
            f"url は自アプリ配下（{app_prefix} 始まり）の同一オリジン相対パスで指定してください"
        )

    parsed = urlparse(url)
    if parsed.scheme or parsed.netloc:
        raise ValidationError("url にスキームやホスト名を含めることはできません")

    raw_path = parsed.path
    decoded_path = unquote(raw_path)
    if (
        "\\" in decoded_path
        or _has_control_char(decoded_path)
        or ".." in raw_path.split("/")
        or ".." in decoded_path.split("/")
    ):
        raise ValidationError("url にパストラバーサル（..）や不正文字を含めることはできません")
    if not raw_path.startswith(app_prefix) or not decoded_path.startswith(app_prefix):
        raise ValidationError(
            f"url は自アプリ配下（{app_prefix} 始まり）である必要があります"
        )

    base_origin = "https://agent-hub.invalid"
    resolved = urlparse(urljoin(base_origin, url))
    if (
        resolved.scheme != "https"
        or resolved.netloc != "agent-hub.invalid"
        or not resolved.path.startswith(app_prefix)
    ):
        raise ValidationError(
            f"url は自アプリ配下（{app_prefix} 始まり）の同一オリジンパスである必要があります"
        )
    return url


def validate_notification_tag(value: Any) -> str | None:
    """通知タグ（任意）を検証する。"""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError("tag は文字列で指定してください")
    if _has_control_char(value):
        raise ValidationError("tag に制御文字は含められません")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > _MAX_TAG_LEN:
        raise ValidationError(f"tag は {_MAX_TAG_LEN} 文字以内で指定してください")
    return cleaned


def validate_notification_ttl(value: Any) -> int:
    """通知 TTL（秒）を検証する。"""
    if value is None:
        return _DEFAULT_TTL_SECONDS
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError("ttl は整数（秒）で指定してください")
    if value < 0 or value > _MAX_TTL_SECONDS:
        raise ValidationError(
            f"ttl は 0〜{_MAX_TTL_SECONDS} の範囲で指定してください"
        )
    return value


def validate_notification_urgency(value: Any) -> str:
    """通知 Urgency（RFC 8030）を検証する。"""
    if value is None:
        return "normal"
    if not isinstance(value, str) or value not in _VALID_URGENCIES:
        raise ValidationError(
            f"urgency は {sorted(_VALID_URGENCIES)} のいずれかを指定してください"
        )
    return value


def _find_pwa_artifacts_by_app_slug(
    ddb_client: Any, table_name: str, slug: str
) -> list[dict[str, Any]]:
    """GSI1（TYPE#artifact）から app_slug 一致・artifact_kind=='pwa'・status!='archived' の全 Artifact を収集する。"""
    matched: list[dict[str, Any]] = []
    last_key: dict[str, Any] | None = None
    while True:
        kwargs: dict[str, Any] = {
            "TableName": table_name,
            "IndexName": "GSI1",
            "KeyConditionExpression": "GSI1PK = :pk",
            "ExpressionAttributeValues": {":pk": {"S": "TYPE#artifact"}},
            "ProjectionExpression": "#t, app_slug, artifact_kind, #s, role_scopes",
            "ExpressionAttributeNames": {"#t": "type", "#s": "status"},
            "ScanIndexForward": False,
        }
        if last_key is not None:
            kwargs["ExclusiveStartKey"] = last_key
        res = ddb_client.query(**kwargs)
        for raw_item in res.get("Items", []):
            item = from_ddb_item(raw_item)
            if (
                item.get("type") == "artifact"
                and item.get("app_slug") == slug
                and item.get("artifact_kind") == "pwa"
                and item.get("status") != "archived"
            ):
                matched.append(item)
        last_key = res.get("LastEvaluatedKey")
        if not last_key:
            return matched


def _count_app_subscriptions(
    ddb_client: Any, table_name: str, slug: str
) -> int:
    """指定アプリの購読件数を SK 射影のみで軽量カウントする。"""
    count = 0
    last_key: dict[str, Any] | None = None
    while True:
        kwargs: dict[str, Any] = {
            "TableName": table_name,
            "KeyConditionExpression": "PK = :pk AND begins_with(SK, :sk_prefix)",
            "ExpressionAttributeValues": {
                ":pk": {"S": f"{_PUSH_PK_PREFIX}{slug}"},
                ":sk_prefix": {"S": _SUB_SK_PREFIX},
            },
            "ProjectionExpression": "SK",
        }
        if last_key is not None:
            kwargs["ExclusiveStartKey"] = last_key
        res = ddb_client.query(**kwargs)
        count += len(res.get("Items", []))
        last_key = res.get("LastEvaluatedKey")
        if not last_key:
            return count


def _list_app_subscriptions(
    ddb_client: Any, table_name: str, slug: str
) -> list[dict[str, Any]]:
    """指定アプリの PushSubscription 一覧を全件取得する。"""
    items: list[dict[str, Any]] = []
    last_key: dict[str, Any] | None = None
    while True:
        kwargs: dict[str, Any] = {
            "TableName": table_name,
            "KeyConditionExpression": "PK = :pk AND begins_with(SK, :sk_prefix)",
            "ExpressionAttributeValues": {
                ":pk": {"S": f"{_PUSH_PK_PREFIX}{slug}"},
                ":sk_prefix": {"S": _SUB_SK_PREFIX},
            },
        }
        if last_key is not None:
            kwargs["ExclusiveStartKey"] = last_key
        res = ddb_client.query(**kwargs)
        for raw_item in res.get("Items", []):
            items.append(from_ddb_item(raw_item))
        last_key = res.get("LastEvaluatedKey")
        if not last_key:
            break
    return items


def _load_vapid_public_key(
    ssm_client: Any,
    param_name: str,
    now_fn: Callable[[], int] | None = None,
) -> str | None:
    """SSM（String 公開鍵専用パラメータ）から VAPID 公開鍵を読み込み、TTL 付きでキャッシュする。"""
    global _cached_vapid_param, _cached_vapid_public_key, _cached_vapid_expires_at
    now = (now_fn or now_epoch)()
    ttl = _resolve_vapid_cache_ttl_seconds()
    if (
        ttl > 0
        and _cached_vapid_public_key is not None
        and _cached_vapid_param == param_name
        and now < _cached_vapid_expires_at
    ):
        return _cached_vapid_public_key

    try:
        res = ssm_client.get_parameter(Name=param_name, WithDecryption=False)
    except Exception as exc:
        if get_error_code(exc) == "ParameterNotFound":
            return None
        raise

    raw_value = res.get("Parameter", {}).get("Value")
    if not isinstance(raw_value, str) or not raw_value.strip():
        return None

    try:
        pub_norm, pub_bytes = _decode_base64url(raw_value.strip(), "publicKey")
    except ValidationError:
        logger.error("VAPID 公開鍵パラメータの形式が不正です")
        return None
    if len(pub_bytes) != 65 or pub_bytes[0] != 0x04:
        logger.error("VAPID 公開鍵のバイト長または形式が不正です")
        return None

    if ttl > 0:
        _cached_vapid_param = param_name
        _cached_vapid_public_key = pub_norm
        _cached_vapid_expires_at = now + ttl
    else:
        clear_vapid_cache()
    return pub_norm


def get_vapid_public_key(
    ssm_client: Any,
    auth: AuthContext,
    vapid_public_key_param_name: str | None = None,
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """GET /web/push/vapid-public-key — VAPID 公開鍵のみを返す（web チャネル専用）。"""
    if auth.channel != "web":
        return error_response(
            403, "FORBIDDEN", "VAPID 公開鍵の取得はブラウザ認証（/web/*）専用です"
        )

    param_name = _resolve_vapid_public_key_param_name(vapid_public_key_param_name)
    public_key = _load_vapid_public_key(ssm_client, param_name, now_fn=now_fn)
    if not public_key:
        return error_response(
            503,
            "PUSH_NOT_CONFIGURED",
            "VAPID 公開鍵が未設定または不正のためプッシュ通知を利用できません",
        )

    return json_response(
        200,
        {"publicKey": public_key},
        extra_headers={"Cache-Control": "no-store"},
    )


def upsert_subscription(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    slug: str,
    event: dict[str, Any],
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """POST /web/apps/{slug}/push/subscriptions — 購読を upsert する（web チャネル専用）。"""
    if auth.channel != "web":
        return error_response(
            403, "FORBIDDEN", "プッシュ購読の登録はブラウザ認証（/web/*）専用です"
        )

    slug = validate_slug(slug)
    try:
        body = parse_json_body(event)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    endpoint = validate_push_endpoint(body.get("endpoint"))
    keys = validate_push_keys(body.get("keys"))

    if slug != "hub":
        artifacts = _find_pwa_artifacts_by_app_slug(ddb_client, table_name, slug)
        if not artifacts:
            return error_response(
                404,
                "NOT_FOUND",
                f"アプリ '{slug}' に対応する有効な PWA Artifact が見つかりません",
            )

    epoch = (now_fn or now_epoch)()
    timestamp = now_iso(epoch)
    ep_hash = _endpoint_hash(endpoint)
    sub_key = to_ddb_item(
        {"PK": f"{_PUSH_PK_PREFIX}{slug}", "SK": f"{_SUB_SK_PREFIX}{ep_hash}"}
    )

    existing = ddb_client.get_item(TableName=table_name, Key=sub_key).get("Item")
    if not existing:
        current_count = _count_app_subscriptions(ddb_client, table_name, slug)
        if current_count >= _MAX_SUBSCRIPTIONS_PER_APP:
            raise ValidationError(
                f"アプリ '{slug}' のプッシュ購読数が上限（{_MAX_SUBSCRIPTIONS_PER_APP} 件）に達しています"
            )

    res = ddb_client.update_item(
        TableName=table_name,
        Key=sub_key,
        UpdateExpression=(
            "SET app_slug = :app_slug, endpoint = :endpoint, #keys = :keys, "
            "principal = :principal, created_at = if_not_exists(created_at, :now), "
            "updated_at = :now"
        ),
        ExpressionAttributeNames={"#keys": "keys"},
        ExpressionAttributeValues={
            ":app_slug": to_ddb_value(slug),
            ":endpoint": to_ddb_value(endpoint),
            ":keys": to_ddb_value(keys),
            ":principal": to_ddb_value(auth.principal),
            ":now": to_ddb_value(timestamp),
        },
        ReturnValues="ALL_NEW",
    )
    attrs = from_ddb_item(res["Attributes"]) if res.get("Attributes") else {}
    return json_response(
        200,
        {
            "subscribed": True,
            "app_slug": slug,
            "created_at": attrs.get("created_at", timestamp),
            "updated_at": attrs.get("updated_at", timestamp),
        },
    )


def delete_subscription(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    slug: str,
    event: dict[str, Any],
) -> dict[str, Any]:
    """DELETE /web/apps/{slug}/push/subscriptions — 指定 endpoint の購読を削除する（web 専用）。"""
    if auth.channel != "web":
        return error_response(
            403, "FORBIDDEN", "プッシュ購読の削除はブラウザ認証（/web/*）専用です"
        )

    slug = validate_slug(slug)
    try:
        body = parse_json_body(event)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    raw_endpoint = body.get("endpoint")
    if not isinstance(raw_endpoint, str) or not raw_endpoint.strip():
        raise ValidationError("endpoint は空でない文字列で指定してください")
    endpoint = raw_endpoint.strip()
    if len(endpoint) > _MAX_ENDPOINT_LEN:
        raise ValidationError(
            f"endpoint は {_MAX_ENDPOINT_LEN} 文字以内で指定してください"
        )

    ep_hash = _endpoint_hash(endpoint)
    ddb_client.delete_item(
        TableName=table_name,
        Key=to_ddb_item(
            {"PK": f"{_PUSH_PK_PREFIX}{slug}", "SK": f"{_SUB_SK_PREFIX}{ep_hash}"}
        ),
    )
    return json_response(200, {"deleted": True, "app_slug": slug})


def _read_lambda_invoke_payload(invoke_response: dict[str, Any]) -> dict[str, Any] | None:
    """Lambda Invoke レスポンスの Payload を JSON 辞書として読み取る（不正時は None）。"""
    raw_payload = invoke_response.get("Payload")
    if hasattr(raw_payload, "read"):
        raw_bytes = raw_payload.read()
    elif isinstance(raw_payload, (bytes, bytearray)):
        raw_bytes = bytes(raw_payload)
    elif isinstance(raw_payload, str):
        raw_bytes = raw_payload.encode("utf-8")
    else:
        return None
    if not raw_bytes:
        return None
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def send_push_notification(
    ddb_client: Any,
    table_name: str,
    lambda_client: Any,
    auth: AuthContext,
    slug: str,
    event: dict[str, Any],
    push_sender_function_name: str | None = None,
) -> dict[str, Any]:
    """POST /agent/apps/{slug}/push/send — アプリ購読者へプッシュ通知を送信する（agent 専用）。"""
    if auth.channel != "agent":
        return error_response(
            403, "FORBIDDEN", "プッシュ通知の送信はエージェント認証（/agent/*）専用です"
        )

    slug = validate_slug(slug)
    if not auth.can_access_app(slug):
        return error_response(
            403,
            "FORBIDDEN",
            f"アプリ '{slug}' へ通知を送信する権限がありません（allowed_apps 外）",
        )

    if slug != "hub":
        artifacts = _find_pwa_artifacts_by_app_slug(ddb_client, table_name, slug)
        if not artifacts:
            return error_response(
                404,
                "NOT_FOUND",
                f"アプリ '{slug}' に対応する有効な PWA Artifact が見つかりません",
            )
        # 同一 app_slug の複数 Artifact による認可バイパスを防ぐため全件の role_scopes を満たすことを要求（フェイルクローズ）
        for artifact in artifacts:
            scopes = artifact.get("role_scopes")
            if (
                not isinstance(scopes, list)
                or not scopes
                or not auth.can_read_roles(scopes)
            ):
                return error_response(
                    403,
                    "FORBIDDEN",
                    f"アプリ '{slug}' のロール権限が不足しています",
                )

    try:
        body = parse_json_body(event)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    title = validate_non_empty_str(body.get("title"), "title", _MAX_TITLE_LEN)
    notif_body = validate_non_empty_str(body.get("body"), "body", _MAX_BODY_LEN)
    url = validate_notification_url(body.get("url"), slug)
    tag = validate_notification_tag(body.get("tag"))
    ttl = validate_notification_ttl(body.get("ttl"))
    urgency = validate_notification_urgency(body.get("urgency"))

    notif_payload: dict[str, Any] = {
        "title": title,
        "body": notif_body,
        "url": url,
        "icon": f"/apps/{slug}/icons/icon-192.png",
    }
    if tag is not None:
        notif_payload["tag"] = tag

    payload_bytes = len(
        json.dumps(notif_payload, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
    )
    if payload_bytes > _MAX_PAYLOAD_BYTES:
        raise ValidationError(
            f"通知ペイロードの UTF-8 バイト長が上限（{_MAX_PAYLOAD_BYTES} バイト）を超えています"
        )

    sender_fn = _resolve_push_sender_function_name(push_sender_function_name)
    if not sender_fn:
        return error_response(
            503,
            "PUSH_NOT_CONFIGURED",
            "プッシュ送信 Lambda が構成されていません",
        )

    subscriptions = _list_app_subscriptions(ddb_client, table_name, slug)
    if not subscriptions:
        return json_response(
            200,
            {"app_slug": slug, "sent": 0, "failed": 0, "removed": 0},
        )

    valid_hashes: set[str] = set()
    sender_subs: list[dict[str, Any]] = []
    for sub in subscriptions:
        ep = sub.get("endpoint")
        keys = sub.get("keys")
        if not isinstance(ep, str) or not isinstance(keys, dict):
            continue
        ep_hash = _endpoint_hash(ep)
        valid_hashes.add(ep_hash)
        sender_subs.append({"endpoint": ep, "keys": keys})

    if not sender_subs:
        return json_response(
            200,
            {"app_slug": slug, "sent": 0, "failed": 0, "removed": 0},
        )

    invoke_input = {
        "subscriptions": sender_subs,
        "payload": notif_payload,
        "ttl": ttl,
        "urgency": urgency,
    }

    invoke_res = lambda_client.invoke(
        FunctionName=sender_fn,
        InvocationType="RequestResponse",
        Payload=json.dumps(invoke_input, ensure_ascii=False).encode("utf-8"),
    )

    if invoke_res.get("FunctionError"):
        logger.error(
            "プッシュ送信 Lambda の実行に失敗しました: %s",
            invoke_res.get("FunctionError"),
        )
        return error_response(
            502,
            "PUSH_SEND_FAILED",
            "プッシュ通知の送信処理に失敗しました",
        )

    parsed_res = _read_lambda_invoke_payload(invoke_res)
    if parsed_res is None:
        logger.error("プッシュ送信 Lambda の応答 JSON を解析できませんでした")
        return error_response(
            502,
            "PUSH_SEND_FAILED",
            "プッシュ送信 Lambda から不正な応答が返されました",
        )

    error_code = parsed_res.get("errorCode")
    if error_code == "VAPID_NOT_CONFIGURED":
        return error_response(
            503,
            "PUSH_NOT_CONFIGURED",
            "VAPID 鍵が未設定または不正のためプッシュ通知を送信できません",
        )
    if error_code == "PAYLOAD_TOO_LARGE":
        raise ValidationError(
            f"通知ペイロードが上限（{_MAX_PAYLOAD_BYTES} バイト）を超えています"
        )

    results = parsed_res.get("results")
    if not isinstance(results, list):
        logger.error("プッシュ送信 Lambda の応答形式が不正です")
        return error_response(
            502,
            "PUSH_SEND_FAILED",
            "プッシュ送信 Lambda から不正な応答が返されました",
        )

    sent = 0
    failed = 0
    removed = 0
    removed_hashes: set[str] = set()

    for entry in results:
        if not isinstance(entry, dict):
            failed += 1
            continue
        status = entry.get("status")
        ep_hash = entry.get("endpointHash")
        if isinstance(status, int) and 200 <= status < 300:
            sent += 1
        elif status in (404, 410):
            if (
                isinstance(ep_hash, str)
                and ep_hash in valid_hashes
                and ep_hash not in removed_hashes
            ):
                removed_hashes.add(ep_hash)
                try:
                    ddb_client.delete_item(
                        TableName=table_name,
                        Key=to_ddb_item(
                            {
                                "PK": f"{_PUSH_PK_PREFIX}{slug}",
                                "SK": f"{_SUB_SK_PREFIX}{ep_hash}",
                            }
                        ),
                    )
                    removed += 1
                except Exception:
                    logger.warning(
                        "失効購読の削除に失敗しました: slug=%s", slug
                    )
                    failed += 1
            else:
                failed += 1
        else:
            failed += 1

    return json_response(
        200,
        {
            "app_slug": slug,
            "sent": sent,
            "failed": failed,
            "removed": removed,
        },
    )
