"""Artifact CRUD ハンドラー（role_scopes による可視性制御付き）。"""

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
from common.pagination import parse_limit, query_type_index_page, to_list_entry
from common.validation import (
    ValidationError,
    validate_artifact_kind,
    validate_body_md,
    validate_id,
    validate_non_empty_str,
    validate_positive_int,
    validate_role_scopes,
    validate_sensitivity,
    validate_slug,
    validate_status,
    validate_string_list,
)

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


def list_artifacts(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    event: dict[str, Any],
) -> dict[str, Any]:
    """許可されたロール範囲内の Artifact 一覧を新しい順にページングして返す（本文は省略）。"""
    params = get_query_params(event)
    role_filter = params.get("role")
    status_filter = params.get("status")
    kind_filter = params.get("artifact_kind")
    limit = parse_limit(params.get("limit"))

    def _matches(item: dict[str, Any]) -> bool:
        scopes = item.get("role_scopes") or ["shared"]
        if not auth.can_read_roles(scopes):
            return False
        if role_filter and role_filter not in scopes:
            return False
        if status_filter and item.get("status") != status_filter:
            return False
        if kind_filter and item.get("artifact_kind") != kind_filter:
            return False
        return True

    items, next_cursor = query_type_index_page(
        ddb_client, table_name, "artifact", _matches, limit, params.get("cursor")
    )
    return json_response(
        200,
        {
            "items": [to_list_entry(item, _INTERNAL_KEYS) for item in items],
            "next_cursor": next_cursor,
        },
    )


def get_artifact(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    item_id: str,
) -> dict[str, Any]:
    """指定 ID の Artifact を取得する（権限外ロールは 403 遮断）。"""
    item_id = validate_id(item_id)
    item = _get_meta_item(ddb_client, table_name, item_id)
    if item is None or item.get("type") != "artifact":
        return error_response(404, "NOT_FOUND", "指定された Artifact が見つかりません")

    scopes = item.get("role_scopes") or ["shared"]
    if not auth.can_read_roles(scopes):
        return error_response(403, "FORBIDDEN", "この Artifact を参照する権限がありません")

    return json_response(200, {"item": _clean_item(item)})


def create_artifact(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    event: dict[str, Any],
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """Artifact を新規登録する（うっかり全ロール共有を防ぐため role_scopes は必須）。"""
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
    artifact_kind = validate_artifact_kind(body.get("artifact_kind"), default="doc")

    app_slug: str | None = None
    if artifact_kind == "pwa":
        app_slug = validate_slug(body.get("app_slug"))
    elif body.get("app_slug") is not None:
        app_slug = validate_slug(body.get("app_slug"))

    related_ids = validate_string_list(body.get("related_ids"), "related_ids")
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
        "GSI1PK": "TYPE#artifact",
        "GSI1SK": f"{timestamp}#{item_id}",
        "id": item_id,
        "type": "artifact",
        "title": title,
        "author_agent": author_agent,
        "status": status,
        "sensitivity": sensitivity,
        "role_scopes": role_scopes,
        "artifact_kind": artifact_kind,
        "version": 1,
        "related_ids": related_ids,
        "tags": tags,
        "body_md": body_md,
        "created_at": timestamp,
        "updated_at": timestamp,
    }
    if app_slug is not None:
        record["app_slug"] = app_slug

    try:
        ddb_client.put_item(
            TableName=table_name,
            Item=to_ddb_item(record),
            ConditionExpression="attribute_not_exists(PK)",
        )
    except Exception as exc:
        if is_conditional_check_failed(exc):
            return error_response(
                409, "CONFLICT", f"Artifact '{item_id}' は既に存在します"
            )
        raise

    return json_response(201, {"item": _clean_item(record)})


def update_artifact(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    item_id: str,
    event: dict[str, Any],
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """楽観ロック付きで Artifact を更新する（created_at は保持し、両ロールスコープを検証）。"""
    item_id = validate_id(item_id)
    try:
        body = parse_json_body(event)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    expected_version = validate_positive_int(
        body.get("expected_version"), "expected_version"
    )

    current = _get_meta_item(ddb_client, table_name, item_id)
    if current is None or current.get("type") != "artifact":
        return error_response(404, "NOT_FOUND", "指定された Artifact が見つかりません")

    current_roles = current.get("role_scopes") or ["shared"]
    if not auth.can_write_roles(current_roles):
        return error_response(403, "FORBIDDEN", "この Artifact を更新する権限がありません")

    new_roles = (
        validate_role_scopes(body["role_scopes"], required=True)
        if "role_scopes" in body
        else list(current_roles)
    )
    if not auth.can_write_roles(new_roles):
        return error_response(
            403, "FORBIDDEN", "変更後の role_scopes へ書き込む権限がありません"
        )

    # version 導入前に作成された Artifact は属性を持たないため version 1 とみなす
    has_version_attr = "version" in current
    current_version = current["version"] if has_version_attr else 1
    if current_version != expected_version:
        return error_response(
            409,
            "CONFLICT",
            "version が競合しています。最新を取得して再試行してください",
            {"current_version": current_version},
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
    artifact_kind = (
        validate_artifact_kind(body["artifact_kind"], default=None)
        if "artifact_kind" in body
        else current.get("artifact_kind", "doc")
    )

    if "app_slug" in body:
        raw_slug = body["app_slug"]
        app_slug = validate_slug(raw_slug) if raw_slug is not None else None
    else:
        app_slug = current.get("app_slug")

    if artifact_kind == "pwa" and not app_slug:
        raise ValidationError("artifact_kind が 'pwa' の場合は app_slug が必須です")
    if artifact_kind != "doc" and (
        current.get("bundle_file_count", 0) > 0 or current.get("bundle_files")
    ):
        raise ValidationError(
            "doc バンドルが存在する Artifact は artifact_kind を変更できません。先にバンドルを削除してください"
        )

    related_ids = (
        validate_string_list(body["related_ids"], "related_ids")
        if "related_ids" in body
        else list(current.get("related_ids", []))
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
    next_version = expected_version + 1

    # bundle_files / bundle_file_count に触らない update_item で部分更新し、
    # バンドル同期（doc_bundles.py）との同時更新によるロストアップデートを防ぐ
    set_clauses = [
        "GSI1SK = :gsi1sk",
        "title = :title",
        "author_agent = :author_agent",
        "#status = :status",
        "sensitivity = :sensitivity",
        "role_scopes = :role_scopes",
        "artifact_kind = :artifact_kind",
        "version = :next_version",
        "related_ids = :related_ids",
        "tags = :tags",
        "body_md = :body_md",
        "updated_at = :updated_at",
    ]
    expr_names: dict[str, str] = {"#status": "status"}
    expr_values: dict[str, Any] = {
        ":gsi1sk": to_ddb_value(f"{timestamp}#{item_id}"),
        ":title": to_ddb_value(title),
        ":author_agent": to_ddb_value(author_agent),
        ":status": to_ddb_value(status),
        ":sensitivity": to_ddb_value(sensitivity),
        ":role_scopes": to_ddb_value(new_roles),
        ":artifact_kind": to_ddb_value(artifact_kind),
        ":next_version": to_ddb_value(next_version),
        ":related_ids": to_ddb_value(related_ids),
        ":tags": to_ddb_value(tags),
        ":body_md": to_ddb_value(body_md),
        ":updated_at": to_ddb_value(timestamp),
    }

    remove_clauses: list[str] = []
    if app_slug is not None:
        set_clauses.append("app_slug = :app_slug")
        expr_values[":app_slug"] = to_ddb_value(app_slug)
    else:
        remove_clauses.append("app_slug")

    update_expr = "SET " + ", ".join(set_clauses)
    if remove_clauses:
        update_expr += " REMOVE " + ", ".join(remove_clauses)

    # 読み取り後に他の更新（role_scopes 変更を含む）が割り込んだ場合は書き込まず 409 にする
    if has_version_attr:
        condition = "attribute_exists(PK) AND version = :expected_version"
        expr_values[":expected_version"] = to_ddb_value(expected_version)
    else:
        condition = "attribute_exists(PK) AND attribute_not_exists(version)"

    try:
        ddb_client.update_item(
            TableName=table_name,
            Key=to_ddb_item({"PK": f"ITEM#{item_id}", "SK": "META"}),
            UpdateExpression=update_expr,
            ConditionExpression=condition,
            ExpressionAttributeNames=expr_names,
            ExpressionAttributeValues=expr_values,
        )
    except Exception as exc:
        if is_conditional_check_failed(exc):
            return error_response(
                409, "CONFLICT", "更新中に競合が発生しました。最新を取得してください"
            )
        raise

    record: dict[str, Any] = {
        "id": item_id,
        "type": "artifact",
        "title": title,
        "author_agent": author_agent,
        "status": status,
        "sensitivity": sensitivity,
        "role_scopes": new_roles,
        "artifact_kind": artifact_kind,
        "version": next_version,
        "related_ids": related_ids,
        "tags": tags,
        "body_md": body_md,
        "created_at": current["created_at"],
        "updated_at": timestamp,
    }
    if app_slug is not None:
        record["app_slug"] = app_slug
    if "bundle_files" in current:
        record["bundle_files"] = current["bundle_files"]
    if "bundle_file_count" in current:
        record["bundle_file_count"] = current["bundle_file_count"]

    return json_response(200, {"item": record})
