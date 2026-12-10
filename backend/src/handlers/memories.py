"""Memory CRUD・履歴取得・非破壊ロールバックハンドラー。"""

from __future__ import annotations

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
    ValidationError,
    validate_body_md,
    validate_id,
    validate_non_empty_str,
    validate_positive_int,
    validate_role_scopes,
    validate_sensitivity,
    validate_status,
    validate_string_list,
    validate_tier,
)

# 旧バージョンの退避レコードに付与する TTL（約 3 ヶ月 = 90 日）
HISTORY_TTL_SECONDS = 90 * 24 * 60 * 60
_INTERNAL_KEYS = {"PK", "SK", "GSI1PK", "GSI1SK"}


def _clean_item(raw: dict[str, Any]) -> dict[str, Any]:
    """DynamoDB 内部キーを除いた公開用アイテム辞書を返す。"""
    return {k: v for k, v in raw.items() if k not in _INTERNAL_KEYS}


def _get_meta_item(
    ddb_client: Any, table_name: str, item_id: str
) -> dict[str, Any] | None:
    """ITEM#<id> / META を取得する。存在しない場合は None を返す。"""
    res = ddb_client.get_item(
        TableName=table_name,
        Key=to_ddb_item({"PK": f"ITEM#{item_id}", "SK": "META"}),
    )
    item = res.get("Item")
    if not item:
        return None
    return from_ddb_item(item)


def list_memories(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    event: dict[str, Any],
) -> dict[str, Any]:
    """許可されたロール範囲内の Memory 一覧を新しい順で返す。"""
    params = get_query_params(event)
    role_filter = params.get("role")
    status_filter = params.get("status")
    tier_filter = params.get("tier")
    tag_filter = params.get("tag")

    items: list[dict[str, Any]] = []
    last_key: dict[str, Any] | None = None

    while True:
        kwargs: dict[str, Any] = {
            "TableName": table_name,
            "IndexName": "GSI1",
            "KeyConditionExpression": "GSI1PK = :pk",
            "ExpressionAttributeValues": {":pk": to_ddb_value("TYPE#memory")},
            "ScanIndexForward": False,
        }
        if last_key is not None:
            kwargs["ExclusiveStartKey"] = last_key

        res = ddb_client.query(**kwargs)
        for raw_ddb in res.get("Items", []):
            item = from_ddb_item(raw_ddb)
            scopes = item.get("role_scopes", [])
            if not auth.can_read_roles(scopes):
                continue
            if role_filter and role_filter not in scopes:
                continue
            if status_filter and item.get("status") != status_filter:
                continue
            if tier_filter and item.get("tier") != tier_filter:
                continue
            if tag_filter and tag_filter not in item.get("tags", []):
                continue
            items.append(_clean_item(item))

        last_key = res.get("LastEvaluatedKey")
        if not last_key:
            break

    return json_response(200, {"items": items})


def get_memory(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    item_id: str,
) -> dict[str, Any]:
    """指定 ID の Memory を取得する（権限外ロールは 403 遮断）。"""
    item_id = validate_id(item_id)
    item = _get_meta_item(ddb_client, table_name, item_id)
    if item is None or item.get("type") != "memory":
        return error_response(404, "NOT_FOUND", "指定された Memory が見つかりません")

    if not auth.can_read_roles(item.get("role_scopes", [])):
        return error_response(403, "FORBIDDEN", "この Memory を参照する権限がありません")

    return json_response(200, {"item": _clean_item(item)})


def create_memory(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    event: dict[str, Any],
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """Memory を新規作成する（version = 1 固定、重複 ID は 409）。"""
    try:
        body = parse_json_body(event)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    item_id = validate_id(body.get("id"))
    title = validate_non_empty_str(body.get("title"), "title")
    author_agent = validate_non_empty_str(body.get("author_agent"), "author_agent", 128)
    status = validate_status(body.get("status"), default="active")
    sensitivity = validate_sensitivity(body.get("sensitivity"), default="private_cloud")
    role_scopes = validate_role_scopes(body.get("role_scopes"), required=True)
    tier = validate_tier(body.get("tier"), default="on_demand")
    tags = validate_string_list(body.get("tags"), "tags")
    body_md = validate_body_md(body.get("body_md"), default="")

    if not auth.can_write_roles(role_scopes):
        return error_response(
            403, "FORBIDDEN", "指定された role_scopes へ書き込む権限がありません"
        )

    epoch = (now_fn or now_epoch)()
    timestamp = now_iso(epoch)

    record: dict[str, Any] = {
        "PK": f"ITEM#{item_id}",
        "SK": "META",
        "GSI1PK": "TYPE#memory",
        "GSI1SK": f"{timestamp}#{item_id}",
        "id": item_id,
        "type": "memory",
        "title": title,
        "author_agent": author_agent,
        "status": status,
        "sensitivity": sensitivity,
        "role_scopes": role_scopes,
        "tier": tier,
        "version": 1,
        "tags": tags,
        "body_md": body_md,
        "created_at": timestamp,
        "updated_at": timestamp,
    }

    try:
        ddb_client.put_item(
            TableName=table_name,
            Item=to_ddb_item(record),
            ConditionExpression="attribute_not_exists(PK)",
        )
    except Exception as exc:
        if is_conditional_check_failed(exc):
            return error_response(
                409, "CONFLICT", f"Memory '{item_id}' は既に存在します"
            )
        raise

    return json_response(201, {"item": _clean_item(record)})


def update_memory(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    item_id: str,
    event: dict[str, Any],
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """楽観ロック付きで Memory を更新し、旧版を VER#（TTL 90 日）へ退避する。"""
    item_id = validate_id(item_id)
    try:
        body = parse_json_body(event)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    expected_version = validate_positive_int(
        body.get("expected_version"), "expected_version"
    )

    current = _get_meta_item(ddb_client, table_name, item_id)
    if current is None or current.get("type") != "memory":
        return error_response(404, "NOT_FOUND", "指定された Memory が見つかりません")

    current_roles = current.get("role_scopes", [])
    if not auth.can_write_roles(current_roles):
        return error_response(403, "FORBIDDEN", "この Memory を更新する権限がありません")

    new_roles = (
        validate_role_scopes(body["role_scopes"], required=True)
        if "role_scopes" in body
        else list(current_roles)
    )
    if not auth.can_write_roles(new_roles):
        return error_response(
            403, "FORBIDDEN", "変更後の role_scopes へ書き込む権限がありません"
        )

    if current.get("version") != expected_version:
        return error_response(
            409,
            "CONFLICT",
            "version が競合しています。最新を取得して再試行してください",
            {"current_version": current.get("version")},
        )

    title = (
        validate_non_empty_str(body["title"], "title")
        if "title" in body
        else current["title"]
    )
    author_agent = (
        validate_non_empty_str(body["author_agent"], "author_agent", 128)
        if "author_agent" in body
        else current["author_agent"]
    )
    status = (
        validate_status(body["status"], default=None)
        if "status" in body
        else current["status"]
    )
    sensitivity = (
        validate_sensitivity(body["sensitivity"], default=None)
        if "sensitivity" in body
        else current["sensitivity"]
    )
    tier = (
        validate_tier(body["tier"], default=None)
        if "tier" in body
        else current.get("tier", "on_demand")
    )
    tags = (
        validate_string_list(body["tags"], "tags")
        if "tags" in body
        else list(current.get("tags", []))
    )
    body_md = (
        validate_body_md(body["body_md"], default="")
        if "body_md" in body
        else current.get("body_md", "")
    )

    epoch = (now_fn or now_epoch)()
    timestamp = now_iso(epoch)
    new_version = expected_version + 1

    new_meta: dict[str, Any] = {
        "PK": f"ITEM#{item_id}",
        "SK": "META",
        "GSI1PK": "TYPE#memory",
        "GSI1SK": f"{timestamp}#{item_id}",
        "id": item_id,
        "type": "memory",
        "title": title,
        "author_agent": author_agent,
        "status": status,
        "sensitivity": sensitivity,
        "role_scopes": new_roles,
        "tier": tier,
        "version": new_version,
        "tags": tags,
        "body_md": body_md,
        "created_at": current["created_at"],
        "updated_at": timestamp,
    }

    # 旧版スナップショットには GSI1 属性を付けず、一覧クエリへ混入させない
    archive_item = _clean_item(current)
    archive_item["PK"] = f"ITEM#{item_id}"
    archive_item["SK"] = f"VER#{expected_version:06d}"
    archive_item["ttl"] = epoch + HISTORY_TTL_SECONDS
    archive_item["archived_at"] = timestamp

    try:
        ddb_client.transact_write_items(
            TransactItems=[
                {
                    "Put": {
                        "TableName": table_name,
                        "Item": to_ddb_item(new_meta),
                        "ConditionExpression": (
                            "attribute_exists(PK) AND version = :expected_version"
                        ),
                        "ExpressionAttributeValues": {
                            ":expected_version": to_ddb_value(expected_version)
                        },
                    }
                },
                {
                    "Put": {
                        "TableName": table_name,
                        "Item": to_ddb_item(archive_item),
                        "ConditionExpression": "attribute_not_exists(SK)",
                    }
                },
            ]
        )
    except Exception as exc:
        if is_conditional_check_failed(exc):
            return error_response(
                409, "CONFLICT", "更新中に競合が発生しました。最新を取得してください"
            )
        raise

    return json_response(200, {"item": _clean_item(new_meta)})


def list_memory_versions(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    item_id: str,
) -> dict[str, Any]:
    """指定 Memory の退避済み更新履歴（VER#）を降順で返す。"""
    item_id = validate_id(item_id)
    current = _get_meta_item(ddb_client, table_name, item_id)
    if current is None or current.get("type") != "memory":
        return error_response(404, "NOT_FOUND", "指定された Memory が見つかりません")

    if not auth.can_read_roles(current.get("role_scopes", [])):
        return error_response(403, "FORBIDDEN", "履歴を参照する権限がありません")

    versions: list[dict[str, Any]] = []
    last_key: dict[str, Any] | None = None
    while True:
        kwargs: dict[str, Any] = {
            "TableName": table_name,
            "KeyConditionExpression": "PK = :pk AND begins_with(SK, :sk_prefix)",
            "ExpressionAttributeValues": {
                ":pk": to_ddb_value(f"ITEM#{item_id}"),
                ":sk_prefix": to_ddb_value("VER#"),
            },
            "ScanIndexForward": False,
        }
        if last_key is not None:
            kwargs["ExclusiveStartKey"] = last_key
        res = ddb_client.query(**kwargs)
        for raw_ddb in res.get("Items", []):
            versions.append(_clean_item(from_ddb_item(raw_ddb)))
        last_key = res.get("LastEvaluatedKey")
        if not last_key:
            break

    return json_response(200, {"memory_id": item_id, "items": versions})


def rollback_memory(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    item_id: str,
    event: dict[str, Any],
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """指定バージョンの内容を version + 1 の新版として非破壊ロールバックする。"""
    item_id = validate_id(item_id)
    try:
        body = parse_json_body(event)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    target_version = validate_positive_int(
        body.get("target_version"), "target_version"
    )
    expected_version = (
        validate_positive_int(body["expected_version"], "expected_version")
        if "expected_version" in body and body["expected_version"] is not None
        else None
    )

    current = _get_meta_item(ddb_client, table_name, item_id)
    if current is None or current.get("type") != "memory":
        return error_response(404, "NOT_FOUND", "指定された Memory が見つかりません")

    if not auth.can_write_roles(current.get("role_scopes", [])):
        return error_response(403, "FORBIDDEN", "この Memory をロールバックする権限がありません")

    current_version = int(current["version"])
    if expected_version is not None and current_version != expected_version:
        return error_response(
            409,
            "CONFLICT",
            "version が競合しています。最新を取得して再試行してください",
            {"current_version": current_version},
        )

    ver_res = ddb_client.get_item(
        TableName=table_name,
        Key=to_ddb_item(
            {"PK": f"ITEM#{item_id}", "SK": f"VER#{target_version:06d}"}
        ),
    )
    ver_raw = ver_res.get("Item")
    if not ver_raw:
        return error_response(
            404,
            "NOT_FOUND",
            f"指定されたバージョン {target_version} が見つかりません",
        )
    target_item = from_ddb_item(ver_raw)

    target_roles = target_item.get("role_scopes", [])
    if not auth.can_write_roles(target_roles):
        return error_response(
            403, "FORBIDDEN", "復元対象バージョンの role_scopes に対する権限がありません"
        )

    epoch = (now_fn or now_epoch)()
    timestamp = now_iso(epoch)
    new_version = current_version + 1

    restored_meta: dict[str, Any] = {
        "PK": f"ITEM#{item_id}",
        "SK": "META",
        "GSI1PK": "TYPE#memory",
        "GSI1SK": f"{timestamp}#{item_id}",
        "id": item_id,
        "type": "memory",
        "title": target_item["title"],
        "author_agent": target_item["author_agent"],
        "status": target_item["status"],
        "sensitivity": target_item["sensitivity"],
        "role_scopes": list(target_roles),
        "tier": target_item.get("tier", "on_demand"),
        "version": new_version,
        "restored_from_version": target_version,
        "tags": list(target_item.get("tags", [])),
        "body_md": target_item.get("body_md", ""),
        "created_at": current["created_at"],
        "updated_at": timestamp,
    }

    archive_item = _clean_item(current)
    archive_item["PK"] = f"ITEM#{item_id}"
    archive_item["SK"] = f"VER#{current_version:06d}"
    archive_item["ttl"] = epoch + HISTORY_TTL_SECONDS
    archive_item["archived_at"] = timestamp

    try:
        ddb_client.transact_write_items(
            TransactItems=[
                {
                    "Put": {
                        "TableName": table_name,
                        "Item": to_ddb_item(restored_meta),
                        "ConditionExpression": (
                            "attribute_exists(PK) AND version = :current_version"
                        ),
                        "ExpressionAttributeValues": {
                            ":current_version": to_ddb_value(current_version)
                        },
                    }
                },
                {
                    "Put": {
                        "TableName": table_name,
                        "Item": to_ddb_item(archive_item),
                        "ConditionExpression": "attribute_not_exists(SK)",
                    }
                },
            ]
        )
    except Exception as exc:
        if is_conditional_check_failed(exc):
            return error_response(
                409, "CONFLICT", "ロールバック中に競合が発生しました"
            )
        raise

    return json_response(200, {"item": _clean_item(restored_meta)})
