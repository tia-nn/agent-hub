"""個別 Artifact PWA 汎用データ API ハンドラー（allowed_apps 制御）。"""

from __future__ import annotations

import json
from typing import Any, Callable

from common.auth_context import AuthContext
from common.ddb import (
    from_ddb_item,
    is_conditional_check_failed,
    now_epoch,
    now_iso,
    to_ddb_item,
    to_ddb_value,
)
from common.http import error_response, json_response, parse_json_body
from common.validation import (
    MAX_BODY_BYTES,
    ValidationError,
    reject_local_only_in_payload,
    validate_key,
    validate_slug,
)

_RESERVED_SYSTEM_KEYS = {"PK", "SK", "GSI1PK", "GSI1SK", "app_slug", "key", "created_at", "updated_at"}
_INTERNAL_KEYS = {"PK", "SK", "GSI1PK", "GSI1SK"}


def _clean_record(raw: dict[str, Any]) -> dict[str, Any]:
    """DynamoDB 内部キーを除いたアプリレコードを返す。"""
    return {k: v for k, v in raw.items() if k not in _INTERNAL_KEYS}


def list_records(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    slug: str,
) -> dict[str, Any]:
    """指定アプリのレコード一覧を返す（GSI1 は使わず PK=APP#<slug> を直接検索）。"""
    slug = validate_slug(slug)
    if not auth.can_access_app(slug):
        return error_response(403, "FORBIDDEN", f"アプリ '{slug}' へのアクセス権がありません")

    items: list[dict[str, Any]] = []
    last_key: dict[str, Any] | None = None

    while True:
        kwargs: dict[str, Any] = {
            "TableName": table_name,
            "KeyConditionExpression": "PK = :pk AND begins_with(SK, :sk_prefix)",
            "ExpressionAttributeValues": {
                ":pk": to_ddb_value(f"APP#{slug}"),
                ":sk_prefix": to_ddb_value("DATA#"),
            },
        }
        if last_key is not None:
            kwargs["ExclusiveStartKey"] = last_key

        res = ddb_client.query(**kwargs)
        for raw_ddb in res.get("Items", []):
            items.append(_clean_record(from_ddb_item(raw_ddb)))

        last_key = res.get("LastEvaluatedKey")
        if not last_key:
            break

    return json_response(200, {"app_slug": slug, "items": items})


def get_record(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    slug: str,
    key: str,
) -> dict[str, Any]:
    """指定アプリの単一レコードを取得する。"""
    slug = validate_slug(slug)
    key = validate_key(key)
    if not auth.can_access_app(slug):
        return error_response(403, "FORBIDDEN", f"アプリ '{slug}' へのアクセス権がありません")

    res = ddb_client.get_item(
        TableName=table_name,
        Key=to_ddb_item({"PK": f"APP#{slug}", "SK": f"DATA#{key}"}),
    )
    item = res.get("Item")
    if not item:
        return error_response(404, "NOT_FOUND", "指定されたレコードが見つかりません")

    return json_response(200, {"item": _clean_record(from_ddb_item(item))})


def put_record(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    slug: str,
    key: str,
    event: dict[str, Any],
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """指定アプリのレコードを作成または上書き保存する。"""
    slug = validate_slug(slug)
    key = validate_key(key)
    if not auth.can_access_app(slug):
        return error_response(403, "FORBIDDEN", f"アプリ '{slug}' へのアクセス権がありません")

    try:
        body = parse_json_body(event)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    reject_local_only_in_payload(body)

    serialized_bytes = len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
    if serialized_bytes > MAX_BODY_BYTES:
        raise ValidationError(
            f"ペイロードサイズが上限（{MAX_BODY_BYTES} bytes）を超えています"
        )

    existing_res = ddb_client.get_item(
        TableName=table_name,
        Key=to_ddb_item({"PK": f"APP#{slug}", "SK": f"DATA#{key}"}),
    )
    existing_item = (
        from_ddb_item(existing_res["Item"]) if existing_res.get("Item") else None
    )

    epoch = (now_fn or now_epoch)()
    timestamp = now_iso(epoch)

    record: dict[str, Any] = {
        k: v for k, v in body.items() if k not in _RESERVED_SYSTEM_KEYS
    }
    record["PK"] = f"APP#{slug}"
    record["SK"] = f"DATA#{key}"
    record["app_slug"] = slug
    record["key"] = key
    record["created_at"] = (
        existing_item["created_at"]
        if existing_item and "created_at" in existing_item
        else timestamp
    )
    record["updated_at"] = timestamp

    ddb_client.put_item(
        TableName=table_name,
        Item=to_ddb_item(record),
    )

    return json_response(200, {"item": _clean_record(record)})


def delete_record(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    slug: str,
    key: str,
) -> dict[str, Any]:
    """指定アプリのレコードを削除する。"""
    slug = validate_slug(slug)
    key = validate_key(key)
    if not auth.can_access_app(slug):
        return error_response(403, "FORBIDDEN", f"アプリ '{slug}' へのアクセス権がありません")

    try:
        ddb_client.delete_item(
            TableName=table_name,
            Key=to_ddb_item({"PK": f"APP#{slug}", "SK": f"DATA#{key}"}),
            ConditionExpression="attribute_exists(PK)",
        )
    except Exception as exc:
        if is_conditional_check_failed(exc):
            return error_response(404, "NOT_FOUND", "指定されたレコードが見つかりません")
        raise

    return json_response(200, {"deleted": True, "app_slug": slug, "key": key})
