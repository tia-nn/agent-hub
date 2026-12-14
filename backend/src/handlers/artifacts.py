"""Artifact CRUD ハンドラー（role_scopes による可視性制御付き）。

doc Artifact は複数の Markdown ファイルを持てる。目次は META の files 属性に、
本文は子アイテム（PK=ITEM#<id>, SK=FILE#<path>）に置き、権限は META の role_scopes で判定する。

Artifact は update_guide_id で別の doc Artifact を「更新手順書」として紐づけられる。
手順書は他のエージェントが実行する指示になるため、手順書の role_scopes が対象の role_scopes を
すべて含むことを紐づけ時と取得時に検査し、対象を更新できないロールが手順書経由で
対象の更新作業へ指示を混ぜられないようにする。
"""

from __future__ import annotations

from typing import Any, Callable

from common.auth_context import AuthContext
from common.ddb import (
    estimate_item_size,
    from_ddb_item,
    is_conditional_check_failed,
    is_transaction_conflict,
    now_epoch,
    now_iso,
    to_ddb_item,
    to_ddb_value,
)
from common.doc_files import (
    MAX_META_ITEM_BYTES,
    FileChanges,
    apply_file_changes,
    build_file_item,
    file_sk,
)
from common.http import error_response, get_query_params, json_response, parse_json_body
from common.pagination import parse_limit, query_type_index_page, to_list_entry
from common.validation import (
    ValidationError,
    reject_files_with_body,
    validate_artifact_kind,
    validate_body_md,
    validate_delete_files,
    validate_file_path,
    validate_id,
    validate_non_empty_str,
    validate_positive_int,
    validate_put_files,
    validate_role_scopes,
    validate_sensitivity,
    validate_slug,
    validate_status,
    validate_string_list,
)

_INTERNAL_KEYS = {"PK", "SK", "GSI1PK", "GSI1SK"}

_FILES_DOC_ONLY_MESSAGE = (
    "put_files / delete_files は artifact_kind が 'doc' の Artifact にだけ指定できます"
)


def _clean_item(raw: dict[str, Any]) -> dict[str, Any]:
    """DynamoDB 内部キーを除いた公開用アイテム辞書を返す。"""
    return {k: v for k, v in raw.items() if k not in _INTERNAL_KEYS}


def _public_item(raw: dict[str, Any]) -> dict[str, Any]:
    """単体取得・作成・更新の応答用に、目次 files を常に含めたアイテムを返す。"""
    item = _clean_item(raw)
    # 複数ファイル対応前に作成された Artifact は files 属性を持たない
    item.setdefault("files", [])
    return item


def _to_list_item(raw: dict[str, Any]) -> dict[str, Any]:
    """一覧用に本文と目次を除き、ファイル数だけを返す。"""
    entry = to_list_entry(raw, _INTERNAL_KEYS)
    entry["file_count"] = len(entry.pop("files", None) or [])
    return entry


def _ensure_meta_size(record: dict[str, Any]) -> None:
    """META が DynamoDB の 1 アイテム上限に収まることを検証する。"""
    if estimate_item_size(record) > MAX_META_ITEM_BYTES:
        raise ValidationError(
            "概要（body_md）と目次（files）を合わせたサイズが上限を超えています。"
            "概要を短くするか、ファイル数やパスの長さを減らしてください"
        )


def _write_meta_and_files(
    ddb_client: Any,
    table_name: str,
    item_id: str,
    meta_record: dict[str, Any],
    condition: str,
    condition_values: dict[str, Any] | None,
    changes: FileChanges | None,
) -> None:
    """META を条件付きで書き込み、ファイルの変更があれば同じトランザクションで反映する。"""
    meta_put: dict[str, Any] = {
        "TableName": table_name,
        "Item": to_ddb_item(meta_record),
        "ConditionExpression": condition,
    }
    if condition_values is not None:
        meta_put["ExpressionAttributeValues"] = condition_values

    if changes is None or (not changes.puts and not changes.deletes):
        ddb_client.put_item(**meta_put)
        return

    # 目次と子アイテムがずれないよう、META の version 条件と一緒に 1 回で書き込む
    transact_items: list[dict[str, Any]] = [{"Put": meta_put}]
    for entry in changes.puts:
        transact_items.append(
            {
                "Put": {
                    "TableName": table_name,
                    "Item": to_ddb_item(build_file_item(item_id, entry)),
                }
            }
        )
    for path in changes.deletes:
        transact_items.append(
            {
                "Delete": {
                    "TableName": table_name,
                    "Key": to_ddb_item({"PK": f"ITEM#{item_id}", "SK": file_sk(path)}),
                }
            }
        )
    ddb_client.transact_write_items(TransactItems=transact_items)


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


def _missing_guide_roles(guide: dict[str, Any], target_roles: list[str]) -> list[str]:
    """対象の role_scopes のうち、手順書の role_scopes に含まれないものを返す。"""
    guide_roles = set(guide.get("role_scopes") or ["shared"])
    return [role for role in target_roles if role not in guide_roles]


def _check_update_guide_link(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    item_id: str,
    guide_id: str,
    target_roles: list[str],
) -> dict[str, Any] | None:
    """update_guide_id に紐づける手順書を検証し、使えない場合はエラー応答を返す。"""
    # 更新作業が自分の手順を書き換えてしまわないよう、手順書は対象と別の Artifact にする
    if guide_id == item_id:
        raise ValidationError("update_guide_id に自分自身の ID は指定できません")

    guide = _get_meta_item(ddb_client, table_name, guide_id)
    if guide is None or guide.get("type") != "artifact":
        raise ValidationError(f"update_guide_id の Artifact '{guide_id}' が見つかりません")
    if not auth.can_read_roles(guide.get("role_scopes") or ["shared"]):
        return error_response(
            403, "FORBIDDEN", "update_guide_id の Artifact を参照する権限がありません"
        )
    if guide.get("artifact_kind", "doc") != "doc":
        raise ValidationError(
            "update_guide_id には artifact_kind が 'doc' の Artifact を指定してください"
        )

    missing = _missing_guide_roles(guide, target_roles)
    if missing:
        raise ValidationError(
            "更新手順書の role_scopes は、この Artifact の role_scopes をすべて含む必要があります"
            f"（手順書に足りないロール: {', '.join(missing)}）"
        )
    return None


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
            "items": [_to_list_item(item) for item in items],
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

    return json_response(200, {"item": _public_item(item)})


def get_artifact_file(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    item_id: str,
    raw_path: str,
) -> dict[str, Any]:
    """doc Artifact の 1 ファイルを取得する（権限は親 Artifact の role_scopes で判定）。"""
    item_id = validate_id(item_id)
    path = validate_file_path(raw_path)

    meta = _get_meta_item(ddb_client, table_name, item_id)
    if meta is None or meta.get("type") != "artifact":
        return error_response(404, "NOT_FOUND", "指定された Artifact が見つかりません")

    scopes = meta.get("role_scopes") or ["shared"]
    if not auth.can_read_roles(scopes):
        return error_response(403, "FORBIDDEN", "この Artifact を参照する権限がありません")

    res = ddb_client.get_item(
        TableName=table_name,
        Key=to_ddb_item({"PK": f"ITEM#{item_id}", "SK": file_sk(path)}),
    )
    raw = res.get("Item")
    if not raw:
        return error_response(404, "NOT_FOUND", "指定されたファイルが見つかりません")

    return json_response(200, {"item": _clean_item(from_ddb_item(raw))})


def get_update_guide(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    item_id: str,
) -> dict[str, Any]:
    """更新を任されたエージェント向けに、対象 Artifact と紐づく更新手順書を検査して返す。"""
    item_id = validate_id(item_id)
    target = _get_meta_item(ddb_client, table_name, item_id)
    if target is None or target.get("type") != "artifact":
        return error_response(404, "NOT_FOUND", "指定された Artifact が見つかりません")

    target_roles = target.get("role_scopes") or ["shared"]
    if not auth.can_read_roles(target_roles):
        return error_response(403, "FORBIDDEN", "この Artifact を参照する権限がありません")

    guide_id = target.get("update_guide_id")
    if not guide_id:
        return error_response(
            404, "NOT_FOUND", "この Artifact には更新手順書が設定されていません"
        )

    guide = _get_meta_item(ddb_client, table_name, guide_id)
    if guide is None or guide.get("type") != "artifact":
        return error_response(
            404, "NOT_FOUND", f"更新手順書の Artifact '{guide_id}' が見つかりません"
        )
    if not auth.can_read_roles(guide.get("role_scopes") or ["shared"]):
        return error_response(403, "FORBIDDEN", "更新手順書を参照する権限がありません")

    # 紐づけた後に手順書側の role_scopes や種類が変わっている場合があるため、渡す直前にも検査する
    missing = _missing_guide_roles(guide, target_roles)
    if guide.get("artifact_kind", "doc") != "doc" or missing:
        return error_response(
            422,
            "UPDATE_GUIDE_UNSAFE",
            "更新手順書の role_scopes がこの Artifact の role_scopes をすべて含んでいないか、"
            "手順書が doc ではありません。手順書に従わず、所有者に確認してください",
            {"missing_roles": missing} if missing else None,
        )

    return json_response(
        200, {"target": _public_item(target), "guide": _public_item(guide)}
    )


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
    reject_files_with_body(body.get("files"))
    upserts = validate_put_files(body.get("put_files"))
    if body.get("delete_files") is not None:
        raise ValidationError("delete_files は更新（PUT）でのみ指定できます")
    if upserts and artifact_kind != "doc":
        raise ValidationError(_FILES_DOC_ONLY_MESSAGE)
    raw_guide_id = body.get("update_guide_id")
    update_guide_id = (
        validate_id(raw_guide_id, "update_guide_id") if raw_guide_id is not None else None
    )

    if not auth.can_write_roles(role_scopes):
        return error_response(
            403, "FORBIDDEN", "指定された role_scopes へ書き込む権限がありません"
        )

    if update_guide_id is not None:
        guide_error = _check_update_guide_link(
            ddb_client, table_name, auth, item_id, update_guide_id, role_scopes
        )
        if guide_error is not None:
            return guide_error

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
    if update_guide_id is not None:
        record["update_guide_id"] = update_guide_id

    changes: FileChanges | None = None
    if artifact_kind == "doc":
        changes = apply_file_changes([], upserts, [], timestamp)
        record["files"] = changes.manifest
    _ensure_meta_size(record)

    try:
        _write_meta_and_files(
            ddb_client,
            table_name,
            item_id,
            record,
            "attribute_not_exists(PK)",
            None,
            changes,
        )
    except Exception as exc:
        if is_conditional_check_failed(exc):
            return error_response(
                409, "CONFLICT", f"Artifact '{item_id}' は既に存在します"
            )
        if is_transaction_conflict(exc):
            return error_response(
                409, "CONFLICT", "同時に別の書き込みがありました。最新を取得してください"
            )
        raise

    return json_response(201, {"item": _public_item(record)})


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

    # put_files / delete_files は差分。どちらも省略した更新ではファイルに触らない。
    # files は GET が返す目次（読み取り専用）なので、created_at などと同じく送られても使わない
    reject_files_with_body(body.get("files"))
    upserts = validate_put_files(body.get("put_files"))
    deletes = validate_delete_files(body.get("delete_files"))
    current_manifest = list(current.get("files") or [])
    if artifact_kind != "doc":
        if upserts or deletes:
            raise ValidationError(_FILES_DOC_ONLY_MESSAGE)
        if current_manifest:
            raise ValidationError(
                "ファイルを持つ doc Artifact は artifact_kind を変更できません。"
                "先に delete_files で全ファイルを削除してください"
            )

    # update_guide_id は省略すると現状維持、null で紐づけを外す
    current_guide_id = current.get("update_guide_id")
    if "update_guide_id" in body:
        raw_guide_id = body["update_guide_id"]
        update_guide_id = (
            validate_id(raw_guide_id, "update_guide_id") if raw_guide_id is not None else None
        )
    else:
        update_guide_id = current_guide_id

    # 紐づけ先かロールが変わるときだけ検査する。手順書側が後から変わった場合は、
    # 関係のない更新を止めないよう、ここではなく取得 API（get_update_guide）で検出する
    roles_changed = set(new_roles) != set(current_roles)
    if update_guide_id is not None and (update_guide_id != current_guide_id or roles_changed):
        guide_error = _check_update_guide_link(
            ddb_client, table_name, auth, item_id, update_guide_id, new_roles
        )
        if guide_error is not None:
            return guide_error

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
        "role_scopes": new_roles,
        "artifact_kind": artifact_kind,
        "version": expected_version + 1,
        "related_ids": related_ids,
        "tags": tags,
        "body_md": body_md,
        "created_at": current["created_at"],
        "updated_at": timestamp,
    }
    if app_slug is not None:
        record["app_slug"] = app_slug
    if update_guide_id is not None:
        record["update_guide_id"] = update_guide_id

    changes: FileChanges | None = None
    if artifact_kind == "doc":
        changes = apply_file_changes(current_manifest, upserts, deletes, timestamp)
        record["files"] = changes.manifest
    _ensure_meta_size(record)

    # 読み取り後に他の更新（role_scopes 変更を含む）が割り込んだ場合は書き込まず 409 にする
    if has_version_attr:
        condition = "attribute_exists(PK) AND version = :expected_version"
        condition_values: dict[str, Any] | None = {
            ":expected_version": to_ddb_value(expected_version)
        }
    else:
        condition = "attribute_exists(PK) AND attribute_not_exists(version)"
        condition_values = None

    try:
        _write_meta_and_files(
            ddb_client,
            table_name,
            item_id,
            record,
            condition,
            condition_values,
            changes,
        )
    except Exception as exc:
        if is_conditional_check_failed(exc) or is_transaction_conflict(exc):
            return error_response(
                409, "CONFLICT", "更新中に競合が発生しました。最新を取得してください"
            )
        raise

    return json_response(200, {"item": _public_item(record)})
