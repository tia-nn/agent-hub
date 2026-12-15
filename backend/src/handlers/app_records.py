"""個別 Artifact PWA 汎用データ API ハンドラー（allowed_apps 制御）。"""

from __future__ import annotations

import base64
import binascii
import json
import re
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
from common.http import error_response, get_query_params, json_response, parse_json_body
from common.validation import (
    MAX_BODY_BYTES,
    ValidationError,
    validate_key,
    validate_slug,
)

DEFAULT_RECORD_LIMIT = 100
MAX_RECORD_LIMIT = 500
MAX_BATCH_ITEMS = 100
MAX_FIELDS = 30
_DDB_BATCH_WRITE_CHUNK = 25
_DDB_BATCH_GET_CHUNK = 100
_MAX_BATCH_RETRIES = 5

_RESERVED_SYSTEM_KEYS = {
    "PK",
    "SK",
    "GSI1PK",
    "GSI1SK",
    "app_slug",
    "key",
    "created_at",
    "updated_at",
}
_INTERNAL_KEYS = {"PK", "SK", "GSI1PK", "GSI1SK"}
_FIELD_PATTERN = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_-]{0,63}$")
# DATA#（0x23）の直後の文字 DATA$（0x24）を上限にすることで DATA# 配下のみに厳密限定する
_SK_DATA_PREFIX = "DATA#"
_SK_DATA_UPPER_BOUND = "DATA$"


def _clean_record(raw: dict[str, Any]) -> dict[str, Any]:
    """DynamoDB 内部キーを除いたアプリレコードを返す。"""
    return {k: v for k, v in raw.items() if k not in _INTERNAL_KEYS}


def _parse_limit(raw: str | None) -> int:
    """limit クエリを 1〜MAX_RECORD_LIMIT の整数として解釈する。"""
    if raw is None or raw == "":
        return DEFAULT_RECORD_LIMIT
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValidationError(
            f"limit は 1〜{MAX_RECORD_LIMIT} の整数で指定してください"
        ) from exc
    if value < 1 or value > MAX_RECORD_LIMIT:
        raise ValidationError(
            f"limit は 1〜{MAX_RECORD_LIMIT} の整数で指定してください"
        )
    return value


def _parse_order(raw: str | None) -> bool:
    """order クエリを ScanIndexForward（asc=True / desc=False）へ変換する。"""
    if raw is None or raw == "" or raw == "asc":
        return True
    if raw == "desc":
        return False
    raise ValidationError("order は 'asc' または 'desc' で指定してください")


def _parse_fields(raw: str | list[Any] | None) -> list[str] | None:
    """fields 指定を検証・重複除去して属性名リストを返す。"""
    if raw is None:
        return None
    if isinstance(raw, str):
        if not raw.strip():
            return None
        tokens = [part.strip() for part in raw.split(",") if part.strip()]
    elif isinstance(raw, list):
        if not raw:
            return None
        tokens = []
        for item in raw:
            if not isinstance(item, str) or not item.strip():
                raise ValidationError("fields の各要素は空でない文字列で指定してください")
            tokens.append(item.strip())
    else:
        raise ValidationError("fields は文字列配列またはカンマ区切り文字列で指定してください")

    if len(tokens) > MAX_FIELDS:
        raise ValidationError(f"fields は最大 {MAX_FIELDS} 件まで指定できます")

    normalized: list[str] = []
    seen: set[str] = set()
    for field in tokens:
        if field in _INTERNAL_KEYS or not _FIELD_PATTERN.match(field):
            raise ValidationError(f"fields に不正な属性名が含まれています: {field}")
        if field not in seen:
            seen.add(field)
            normalized.append(field)
    return normalized or None


def _build_projection(
    fields: list[str], include_internal_keys: bool = False
) -> tuple[str, dict[str, str]]:
    """DynamoDB の ProjectionExpression と ExpressionAttributeNames を組み立てる。"""
    required = ["app_slug", "key"]
    if include_internal_keys:
        required = ["PK", "SK"] + required

    ordered: list[str] = []
    seen: set[str] = set()
    for name in required + fields:
        if name not in seen:
            seen.add(name)
            ordered.append(name)

    expr_names = {f"#f{idx}": name for idx, name in enumerate(ordered)}
    projection = ", ".join(expr_names.keys())
    return projection, expr_names


def _encode_record_cursor(pk: str, sk: str) -> str:
    """アプリレコード一覧用の不透明カーソルを生成する。"""
    payload = {"PK": pk, "SK": sk}
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_record_cursor(cursor: str, expected_pk: str) -> dict[str, Any]:
    """アプリレコード一覧カーソルを検証して ExclusiveStartKey 形式へ復元する。"""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (binascii.Error, ValueError, UnicodeError) as exc:
        raise ValidationError("cursor の形式が不正です") from exc

    if (
        not isinstance(payload, dict)
        or set(payload.keys()) != {"PK", "SK"}
        or not isinstance(payload.get("PK"), str)
        or not isinstance(payload.get("SK"), str)
        or payload["PK"] != expected_pk
        or not payload["SK"].startswith(_SK_DATA_PREFIX)
    ):
        raise ValidationError("cursor の形式が不正です")
    return to_ddb_item(payload)


def _validate_record_payload_size(data: dict[str, Any]) -> None:
    """レコードデータの UTF-8 JSON サイズが上限以内であることを検証する。"""
    serialized_bytes = len(json.dumps(data, ensure_ascii=False).encode("utf-8"))
    if serialized_bytes > MAX_BODY_BYTES:
        raise ValidationError(
            f"ペイロードサイズが上限（{MAX_BODY_BYTES} bytes）を超えています"
        )


def list_records(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    slug: str,
    event: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """指定アプリのレコード一覧をページング・条件指定付きで返す。"""
    slug = validate_slug(slug)
    if not auth.can_access_app(slug):
        return error_response(403, "FORBIDDEN", f"アプリ '{slug}' へのアクセス権がありません")

    params = get_query_params(event or {})
    prefix = params.get("prefix")
    from_key = params.get("from")
    to_key = params.get("to")
    limit = _parse_limit(params.get("limit"))
    scan_forward = _parse_order(params.get("order"))
    fields = _parse_fields(params.get("fields"))

    if prefix and (from_key or to_key):
        raise ValidationError("prefix と from/to は同時に指定できません")

    pk = f"APP#{slug}"
    expr_values: dict[str, Any] = {":pk": to_ddb_value(pk)}

    if prefix:
        validated_prefix = validate_key(prefix)
        key_cond = "PK = :pk AND begins_with(SK, :sk_prefix)"
        expr_values[":sk_prefix"] = to_ddb_value(f"{_SK_DATA_PREFIX}{validated_prefix}")
    elif from_key or to_key:
        validated_from = validate_key(from_key) if from_key else None
        validated_to = validate_key(to_key) if to_key else None
        if validated_from and validated_to and validated_from > validated_to:
            raise ValidationError("from は to 以下で指定してください")
        key_cond = "PK = :pk AND SK BETWEEN :sk_from AND :sk_to"
        expr_values[":sk_from"] = to_ddb_value(
            f"{_SK_DATA_PREFIX}{validated_from}" if validated_from else _SK_DATA_PREFIX
        )
        expr_values[":sk_to"] = to_ddb_value(
            f"{_SK_DATA_PREFIX}{validated_to}" if validated_to else _SK_DATA_UPPER_BOUND
        )
    else:
        key_cond = "PK = :pk AND begins_with(SK, :sk_prefix)"
        expr_values[":sk_prefix"] = to_ddb_value(_SK_DATA_PREFIX)

    start_key = (
        _decode_record_cursor(params["cursor"], pk) if params.get("cursor") else None
    )

    projection_expr: str | None = None
    projection_names: dict[str, str] | None = None
    if fields:
        # カーソル生成に PK/SK が必要なため内部的に射影へ含め、返却時に除外する
        projection_expr, projection_names = _build_projection(
            fields, include_internal_keys=True
        )

    items: list[dict[str, Any]] = []
    last_included_pk_sk: tuple[str, str] | None = None
    next_cursor: str | None = None

    while True:
        remaining = limit - len(items)
        kwargs: dict[str, Any] = {
            "TableName": table_name,
            "KeyConditionExpression": key_cond,
            "ExpressionAttributeValues": expr_values,
            "ScanIndexForward": scan_forward,
            # 次ページの有無を正確に判定するため 1 件多く要求する
            "Limit": remaining + 1,
        }
        if start_key is not None:
            kwargs["ExclusiveStartKey"] = start_key
        if projection_expr and projection_names:
            kwargs["ProjectionExpression"] = projection_expr
            kwargs["ExpressionAttributeNames"] = projection_names

        res = ddb_client.query(**kwargs)
        for raw_ddb in res.get("Items", []):
            plain = from_ddb_item(raw_ddb)
            if len(items) >= limit:
                assert last_included_pk_sk is not None
                next_cursor = _encode_record_cursor(*last_included_pk_sk)
                return json_response(
                    200,
                    {"app_slug": slug, "items": items, "next_cursor": next_cursor},
                )
            items.append(_clean_record(plain))
            last_included_pk_sk = (plain["PK"], plain["SK"])

        start_key = res.get("LastEvaluatedKey")
        if not start_key:
            break
        if len(items) >= limit:
            assert last_included_pk_sk is not None
            next_cursor = _encode_record_cursor(*last_included_pk_sk)
            break

    return json_response(
        200, {"app_slug": slug, "items": items, "next_cursor": next_cursor}
    )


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
        Key=to_ddb_item({"PK": f"APP#{slug}", "SK": f"{_SK_DATA_PREFIX}{key}"}),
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

    _validate_record_payload_size(body)

    existing_res = ddb_client.get_item(
        TableName=table_name,
        Key=to_ddb_item({"PK": f"APP#{slug}", "SK": f"{_SK_DATA_PREFIX}{key}"}),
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
    record["SK"] = f"{_SK_DATA_PREFIX}{key}"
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


def patch_record(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    slug: str,
    key: str,
    event: dict[str, Any],
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """指定アプリの単一レコードを UpdateItem 1 往復で部分更新（upsert）する。"""
    slug = validate_slug(slug)
    key = validate_key(key)
    if not auth.can_access_app(slug):
        return error_response(403, "FORBIDDEN", f"アプリ '{slug}' へのアクセス権がありません")

    try:
        body = parse_json_body(event)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    _validate_record_payload_size(body)

    updates = {k: v for k, v in body.items() if k not in _RESERVED_SYSTEM_KEYS}
    if not updates:
        raise ValidationError("更新対象のフィールドを 1 つ以上指定してください")

    epoch = (now_fn or now_epoch)()
    timestamp = now_iso(epoch)

    expr_names: dict[str, str] = {
        "#app_slug": "app_slug",
        "#key": "key",
        "#created_at": "created_at",
        "#updated_at": "updated_at",
    }
    expr_values: dict[str, Any] = {
        ":app_slug": to_ddb_value(slug),
        ":key": to_ddb_value(key),
        ":now": to_ddb_value(timestamp),
    }
    set_clauses = [
        "#app_slug = :app_slug",
        "#key = :key",
        "#created_at = if_not_exists(#created_at, :now)",
        "#updated_at = :now",
    ]
    for idx, (attr, val) in enumerate(updates.items()):
        name_token = f"#u{idx}"
        val_token = f":u{idx}"
        expr_names[name_token] = attr
        expr_values[val_token] = to_ddb_value(val)
        set_clauses.append(f"{name_token} = {val_token}")

    res = ddb_client.update_item(
        TableName=table_name,
        Key=to_ddb_item({"PK": f"APP#{slug}", "SK": f"{_SK_DATA_PREFIX}{key}"}),
        UpdateExpression="SET " + ", ".join(set_clauses),
        ExpressionAttributeNames=expr_names,
        ExpressionAttributeValues=expr_values,
        ReturnValues="ALL_NEW",
    )
    updated = from_ddb_item(res["Attributes"])
    return json_response(200, {"item": _clean_record(updated)})


def batch_write_records(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    slug: str,
    event: dict[str, Any],
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """指定アプリの複数レコードを一括作成・上書き・削除する（最大 100 件）。"""
    slug = validate_slug(slug)
    if not auth.can_access_app(slug):
        return error_response(403, "FORBIDDEN", f"アプリ '{slug}' へのアクセス権がありません")

    try:
        body = parse_json_body(event)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    raw_puts = body.get("put", [])
    raw_deletes = body.get("delete", [])
    if not isinstance(raw_puts, list) or not isinstance(raw_deletes, list):
        raise ValidationError("put と delete は配列で指定してください")

    total = len(raw_puts) + len(raw_deletes)
    if total < 1 or total > MAX_BATCH_ITEMS:
        raise ValidationError(
            f"put と delete の合計件数は 1〜{MAX_BATCH_ITEMS} 件で指定してください"
        )

    epoch = (now_fn or now_epoch)()
    timestamp = now_iso(epoch)

    seen_keys: set[str] = set()
    write_requests: list[dict[str, Any]] = []

    for entry in raw_puts:
        if not isinstance(entry, dict):
            raise ValidationError("put の各要素は {key, data} オブジェクトで指定してください")
        rec_key = validate_key(entry.get("key"))
        rec_data = entry.get("data")
        if not isinstance(rec_data, dict):
            raise ValidationError("put の各要素の data は JSON オブジェクトで指定してください")
        if rec_key in seen_keys:
            raise ValidationError(f"同一リクエスト内で key が重複しています: {rec_key}")
        seen_keys.add(rec_key)
        _validate_record_payload_size(rec_data)

        record: dict[str, Any] = {
            k: v for k, v in rec_data.items() if k not in _RESERVED_SYSTEM_KEYS
        }
        record["PK"] = f"APP#{slug}"
        record["SK"] = f"{_SK_DATA_PREFIX}{rec_key}"
        record["app_slug"] = slug
        record["key"] = rec_key
        record["created_at"] = timestamp
        record["updated_at"] = timestamp
        write_requests.append({"PutRequest": {"Item": to_ddb_item(record)}})

    for raw_key in raw_deletes:
        rec_key = validate_key(raw_key)
        if rec_key in seen_keys:
            raise ValidationError(f"同一リクエスト内で key が重複しています: {rec_key}")
        seen_keys.add(rec_key)
        write_requests.append(
            {
                "DeleteRequest": {
                    "Key": to_ddb_item(
                        {"PK": f"APP#{slug}", "SK": f"{_SK_DATA_PREFIX}{rec_key}"}
                    )
                }
            }
        )

    for offset in range(0, len(write_requests), _DDB_BATCH_WRITE_CHUNK):
        pending = write_requests[offset : offset + _DDB_BATCH_WRITE_CHUNK]
        for _ in range(_MAX_BATCH_RETRIES):
            res = ddb_client.batch_write_item(RequestItems={table_name: pending})
            unprocessed = res.get("UnprocessedItems", {}).get(table_name, [])
            if not unprocessed:
                pending = []
                break
            pending = unprocessed
        if pending:
            raise RuntimeError("DynamoDB BatchWriteItem の未処理アイテムが解消できませんでした")

    return json_response(
        200,
        {
            "app_slug": slug,
            "put_count": len(raw_puts),
            "deleted_count": len(raw_deletes),
        },
    )


def batch_get_records(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    slug: str,
    event: dict[str, Any],
) -> dict[str, Any]:
    """指定アプリの複数レコードをキー指定で一括取得する（最大 100 件）。"""
    slug = validate_slug(slug)
    if not auth.can_access_app(slug):
        return error_response(403, "FORBIDDEN", f"アプリ '{slug}' へのアクセス権がありません")

    try:
        body = parse_json_body(event)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    raw_keys = body.get("keys")
    if not isinstance(raw_keys, list) or len(raw_keys) < 1 or len(raw_keys) > MAX_BATCH_ITEMS:
        raise ValidationError(
            f"keys は 1〜{MAX_BATCH_ITEMS} 件の配列で指定してください"
        )

    unique_keys: list[str] = []
    seen: set[str] = set()
    for raw_key in raw_keys:
        validated = validate_key(raw_key)
        if validated not in seen:
            seen.add(validated)
            unique_keys.append(validated)

    fields = _parse_fields(body.get("fields"))
    projection_expr: str | None = None
    projection_names: dict[str, str] | None = None
    if fields:
        projection_expr, projection_names = _build_projection(
            fields, include_internal_keys=False
        )

    found_by_key: dict[str, dict[str, Any]] = {}
    for offset in range(0, len(unique_keys), _DDB_BATCH_GET_CHUNK):
        chunk_keys = unique_keys[offset : offset + _DDB_BATCH_GET_CHUNK]
        spec: dict[str, Any] = {
            "Keys": [
                to_ddb_item({"PK": f"APP#{slug}", "SK": f"{_SK_DATA_PREFIX}{k}"})
                for k in chunk_keys
            ]
        }
        if projection_expr and projection_names:
            spec["ProjectionExpression"] = projection_expr
            spec["ExpressionAttributeNames"] = projection_names

        pending_spec: dict[str, Any] | None = spec
        for _ in range(_MAX_BATCH_RETRIES):
            assert pending_spec is not None
            res = ddb_client.batch_get_item(RequestItems={table_name: pending_spec})
            for raw_ddb in res.get("Responses", {}).get(table_name, []):
                cleaned = _clean_record(from_ddb_item(raw_ddb))
                found_by_key[cleaned["key"]] = cleaned
            unprocessed = res.get("UnprocessedKeys", {}).get(table_name)
            if not unprocessed or not unprocessed.get("Keys"):
                pending_spec = None
                break
            pending_spec = unprocessed
        if pending_spec is not None:
            raise RuntimeError("DynamoDB BatchGetItem の未処理キーが解消できませんでした")

    items = [found_by_key[k] for k in unique_keys if k in found_by_key]
    missing_keys = [k for k in unique_keys if k not in found_by_key]

    return json_response(
        200,
        {"app_slug": slug, "items": items, "missing_keys": missing_keys},
    )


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
            Key=to_ddb_item({"PK": f"APP#{slug}", "SK": f"{_SK_DATA_PREFIX}{key}"}),
            ConditionExpression="attribute_exists(PK)",
        )
    except Exception as exc:
        if is_conditional_check_failed(exc):
            return error_response(404, "NOT_FOUND", "指定されたレコードが見つかりません")
        raise

    return json_response(200, {"deleted": True, "app_slug": slug, "key": key})
