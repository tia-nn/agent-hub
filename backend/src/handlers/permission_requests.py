"""アプリ権限リクエストおよびエージェント権限（SSM）管理ハンドラー。"""

from __future__ import annotations

import json
import logging
import os
import secrets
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
from common.pagination import parse_limit, query_type_index_page
from common.validation import (
    RESERVED_APP_SLUGS,
    VALID_PERMISSION_REQUEST_STATUSES,
    ValidationError,
    validate_app_permissions,
    validate_app_slug_list,
    validate_id,
    validate_non_empty_str,
    validate_optional_str,
    validate_slug,
)

_INTERNAL_KEYS = {"PK", "SK", "GSI1PK", "GSI1SK"}
_PERM_REQ_PK_PREFIX = "PERM_REQ#"
_PERM_REQ_TYPE = "permission_request"

logger = logging.getLogger(__name__)
_ssm_client: Any = None


def get_ssm_client() -> Any:
    """SSM クライアントを遅延初期化して返す。"""
    global _ssm_client
    if _ssm_client is None:
        import boto3

        _ssm_client = boto3.client("ssm")
    return _ssm_client


def _resolve_param_name(param_name: str | None) -> str:
    return param_name or os.environ.get("AGENT_TOKENS_PARAM_NAME", "/agent-hub/agent-tokens")


def _resolve_cache_ttl() -> int:
    """API Gateway + Authorizer Lambda の合計キャッシュ TTL 目安（秒）を返す。"""
    try:
        return max(int(os.environ.get("PERMISSION_CACHE_TTL_SECONDS", "360")), 0)
    except ValueError:
        return 360


def _clean_item(raw: dict[str, Any]) -> dict[str, Any]:
    """DynamoDB 内部キーを除いた公開用アイテム辞書を返す。"""
    return {k: v for k, v in raw.items() if k not in _INTERNAL_KEYS}


def _sanitize_agent(entry: dict[str, Any]) -> dict[str, Any]:
    """SSM トークン定義から sha256 等の機密項目を除いた公開用エージェント情報を返す。"""
    return {
        "name": str(entry.get("name", "")).strip(),
        "allowed_roles": list(entry.get("allowed_roles") or []),
        "allowed_apps": list(entry.get("allowed_apps") or []),
        "deployable_apps": list(entry.get("deployable_apps") or []),
    }


def _parse_optional_json_body(event: dict[str, Any]) -> dict[str, Any]:
    """空ボディを許容しつつ JSON オブジェクトボディを解析する。"""
    raw_body = event.get("body")
    if raw_body is None or raw_body == "":
        return {}
    try:
        return parse_json_body(event)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


def _load_agent_tokens(ssm_client: Any, param_name: str) -> dict[str, Any]:
    """SSM Parameter Store からトークン定義全体を読み込む。"""
    res = ssm_client.get_parameter(Name=param_name, WithDecryption=True)
    raw_value = res["Parameter"]["Value"]
    parsed = json.loads(raw_value)
    if not isinstance(parsed, dict) or not isinstance(parsed.get("tokens"), list):
        raise ValueError("SSM パラメータ内の tokens が配列ではありません")
    return parsed


def _save_agent_tokens(
    ssm_client: Any, param_name: str, payload: dict[str, Any]
) -> None:
    """SSM Parameter Store へ SecureString としてトークン定義を書き戻す。"""
    ssm_client.put_parameter(
        Name=param_name,
        Value=json.dumps(payload, ensure_ascii=False),
        Type="SecureString",
        Overwrite=True,
    )


def _get_request_item(
    ddb_client: Any, table_name: str, request_id: str
) -> dict[str, Any] | None:
    """PERM_REQ#<id> / META を取得する。存在しない場合は None を返す。"""
    res = ddb_client.get_item(
        TableName=table_name,
        Key=to_ddb_item({"PK": f"{_PERM_REQ_PK_PREFIX}{request_id}", "SK": "META"}),
    )
    item = res.get("Item")
    if not item:
        return None
    return from_ddb_item(item)


def _find_overlapping_pending(
    ddb_client: Any,
    table_name: str,
    agent_name: str,
    app_slug: str,
    permissions: list[str],
) -> dict[str, Any] | None:
    """同一エージェント・アプリに対する既存の承認待ちリクエストを検索する。

    個人利用規模のため GSI1（TYPE#permission_request）の走査で十分だが、
    将来履歴が肥大化した場合は FilterExpression や状態別キー設計へ拡張できる。
    """
    requested_set = set(permissions)
    cursor: str | None = None
    while True:
        items, cursor = query_type_index_page(
            ddb_client,
            table_name,
            _PERM_REQ_TYPE,
            lambda item: (
                item.get("status") == "pending"
                and item.get("agent_name") == agent_name
                and item.get("app_slug") == app_slug
            ),
            100,
            cursor,
            pk_prefix=_PERM_REQ_PK_PREFIX,
        )
        for item in items:
            existing_perms = set(item.get("permissions") or [])
            if requested_set.issubset(existing_perms):
                return item
        if not cursor:
            return None


def _agent_already_has_all(
    auth: AuthContext, app_slug: str, permissions: list[str]
) -> bool:
    """要求された全権限をエージェントがすでに保持しているか判定する。"""
    for perm in permissions:
        if perm == "allowed_apps" and not auth.can_access_app(app_slug):
            return False
        if perm == "deployable_apps" and not auth.can_deploy_app(app_slug):
            return False
    return True


def _ssm_agent_already_has_all(
    ssm_client: Any,
    param_name: str | None,
    agent_name: str,
    app_slug: str,
    permissions: list[str],
) -> bool:
    """キャッシュ反映待ち中の重複申請を防ぐため、SSM の最新権限も照合する。"""
    token_doc = _load_agent_tokens(ssm_client, _resolve_param_name(param_name))
    matched_entries = [
        entry
        for entry in token_doc["tokens"]
        if isinstance(entry, dict) and str(entry.get("name", "")).strip() == agent_name
    ]
    if not matched_entries:
        return False
    for perm in permissions:
        # 同一エージェント名に複数トークンがある場合、全エントリが保持していれば既付与とみなす
        if not all(
            "*" in (entry.get(perm) or []) or app_slug in (entry.get(perm) or [])
            for entry in matched_entries
        ):
            return False
    return True


def create_permission_request(
    ddb_client: Any,
    table_name: str,
    ssm_client: Any,
    param_name: str | None,
    auth: AuthContext,
    event: dict[str, Any],
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """エージェントから新規アプリ権限リクエストを作成する（/agent/* 専用）。"""
    if auth.channel != "agent":
        return error_response(
            403, "FORBIDDEN", "権限リクエストの作成はエージェントチャネル専用です"
        )

    try:
        body = parse_json_body(event)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    app_slug = validate_slug(body.get("app_slug"))
    if app_slug in RESERVED_APP_SLUGS:
        return error_response(
            403,
            "FORBIDDEN",
            f"予約スラッグ '{app_slug}' に対する権限は要求できません",
        )

    permissions = validate_app_permissions(
        body.get("permissions"), default=["allowed_apps"]
    )
    reason = validate_optional_str(body.get("reason"), "reason", max_len=1000)

    if _agent_already_has_all(auth, app_slug, permissions):
        return error_response(
            409,
            "CONFLICT",
            f"アプリ '{app_slug}' の指定権限はすでに付与されています",
        )

    if _ssm_agent_already_has_all(
        ssm_client, param_name, auth.principal, app_slug, permissions
    ):
        return error_response(
            409,
            "CONFLICT",
            f"アプリ '{app_slug}' の指定権限はすでに承認・付与済みです（キャッシュ反映まで最大約 6 分かかる場合があります）",
        )

    existing = _find_overlapping_pending(
        ddb_client, table_name, auth.principal, app_slug, permissions
    )
    if existing is not None:
        return error_response(
            409,
            "CONFLICT",
            f"アプリ '{app_slug}' に対する承認待ちリクエストがすでに存在します",
            details={"existing_request_id": existing["id"]},
        )

    epoch = (now_fn or now_epoch)()
    timestamp = now_iso(epoch)
    request_id = f"preq-{epoch}-{secrets.token_hex(4)}"

    item: dict[str, Any] = {
        "PK": f"{_PERM_REQ_PK_PREFIX}{request_id}",
        "SK": "META",
        "GSI1PK": f"TYPE#{_PERM_REQ_TYPE}",
        "GSI1SK": f"{timestamp}#{request_id}",
        "id": request_id,
        "type": _PERM_REQ_TYPE,
        "agent_name": auth.principal,
        "app_slug": app_slug,
        "permissions": permissions,
        "reason": reason,
        "status": "pending",
        "created_at": timestamp,
        "updated_at": timestamp,
    }

    ddb_client.put_item(
        TableName=table_name,
        Item=to_ddb_item(item),
        ConditionExpression="attribute_not_exists(PK)",
    )
    return json_response(201, {"item": _clean_item(item)})


def list_permission_requests(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    event: dict[str, Any],
) -> dict[str, Any]:
    """権限リクエスト一覧を新しい順に返す（agent は自リクエストのみ、web は全件）。"""
    params = get_query_params(event)
    status_filter = params.get("status")
    if status_filter and status_filter not in VALID_PERMISSION_REQUEST_STATUSES:
        raise ValidationError(
            f"status は {sorted(VALID_PERMISSION_REQUEST_STATUSES)} のいずれかを指定してください"
        )
    agent_filter = params.get("agent_name")
    limit = parse_limit(params.get("limit"))

    def _matches(item: dict[str, Any]) -> bool:
        if auth.channel == "agent" and item.get("agent_name") != auth.principal:
            return False
        if status_filter and item.get("status") != status_filter:
            return False
        if auth.channel == "web" and agent_filter and item.get("agent_name") != agent_filter:
            return False
        return True

    items, next_cursor = query_type_index_page(
        ddb_client,
        table_name,
        _PERM_REQ_TYPE,
        _matches,
        limit,
        params.get("cursor"),
        pk_prefix=_PERM_REQ_PK_PREFIX,
    )
    return json_response(
        200,
        {
            "items": [_clean_item(item) for item in items],
            "next_cursor": next_cursor,
        },
    )


def get_permission_request(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    request_id: str,
) -> dict[str, Any]:
    """指定 ID の権限リクエストを取得する（agent は自リクエストのみ参照可）。"""
    request_id = validate_id(request_id)
    item = _get_request_item(ddb_client, table_name, request_id)
    if item is None or item.get("type") != _PERM_REQ_TYPE:
        return error_response(
            404, "NOT_FOUND", "指定された権限リクエストが見つかりません"
        )

    if auth.channel == "agent" and item.get("agent_name") != auth.principal:
        return error_response(
            403, "FORBIDDEN", "他エージェントの権限リクエストは参照できません"
        )

    return json_response(200, {"item": _clean_item(item)})


def approve_permission_request(
    ddb_client: Any,
    table_name: str,
    ssm_client: Any,
    param_name: str | None,
    auth: AuthContext,
    request_id: str,
    event: dict[str, Any],
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """権限リクエストを承認し、SSM Parameter Store の対象エージェントへ権限を追加する。"""
    if auth.channel != "web":
        return error_response(403, "FORBIDDEN", "権限の承認は管理画面（/web/*）専用です")

    request_id = validate_id(request_id)
    body = _parse_optional_json_body(event)
    review_note = validate_optional_str(body.get("review_note"), "review_note", max_len=500)

    item = _get_request_item(ddb_client, table_name, request_id)
    if item is None or item.get("type") != _PERM_REQ_TYPE:
        return error_response(
            404, "NOT_FOUND", "指定された権限リクエストが見つかりません"
        )

    if item.get("status") != "pending":
        return error_response(
            409,
            "CONFLICT",
            f"このリクエストはすでに処理済みです（status={item.get('status')}）",
        )

    app_slug = validate_slug(item.get("app_slug"))
    if app_slug in RESERVED_APP_SLUGS:
        return error_response(
            403,
            "FORBIDDEN",
            f"予約スラッグ '{app_slug}' に対する権限は承認できません",
        )

    approved_permissions = validate_app_permissions(
        body.get("permissions"), default=list(item.get("permissions") or ["allowed_apps"])
    )

    resolved_param = _resolve_param_name(param_name)
    token_doc = _load_agent_tokens(ssm_client, resolved_param)
    agent_name = str(item.get("agent_name", "")).strip()

    matched_entries = [
        entry
        for entry in token_doc["tokens"]
        if isinstance(entry, dict) and str(entry.get("name", "")).strip() == agent_name
    ]
    if not matched_entries:
        return error_response(
            404,
            "NOT_FOUND",
            f"SSM トークン定義にエージェント '{agent_name}' が見つかりません",
        )

    for entry in matched_entries:
        for perm in approved_permissions:
            current = list(entry.get(perm) or [])
            if "*" not in current and app_slug not in current:
                current.append(app_slug)
            entry[perm] = current

    epoch = (now_fn or now_epoch)()
    timestamp = now_iso(epoch)
    updated_item = dict(item)
    updated_item["status"] = "approved"
    updated_item["approved_permissions"] = approved_permissions
    updated_item["review_note"] = review_note
    updated_item["reviewed_by"] = auth.principal
    updated_item["reviewed_at"] = timestamp
    updated_item["updated_at"] = timestamp
    updated_item["GSI1SK"] = f"{timestamp}#{request_id}"

    # 却下済み・処理済みリクエストへ誤って SSM 権限を付与しないよう、先に DDB を条件付き遷移させる。
    # なお SSM PutParameter には楽観ロックがないため、個人管理画面での低頻度操作を前提とする。
    try:
        ddb_client.put_item(
            TableName=table_name,
            Item=to_ddb_item(updated_item),
            ConditionExpression="attribute_exists(PK) AND #status = :pending",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":pending": to_ddb_value("pending")},
        )
    except Exception as exc:
        if is_conditional_check_failed(exc):
            return error_response(
                409, "CONFLICT", "他の操作によりすでに処理済みです"
            )
        raise

    try:
        _save_agent_tokens(ssm_client, resolved_param, token_doc)
    except Exception:
        # SSM 更新に失敗した場合は、ベストエフォートで DDB を pending へ戻して再試行可能にする
        try:
            ddb_client.put_item(
                TableName=table_name,
                Item=to_ddb_item(item),
                ConditionExpression="attribute_exists(PK) AND #status = :approved",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={":approved": to_ddb_value("approved")},
            )
        except Exception:
            logger.exception(
                "SSM 更新失敗後の DynamoDB ロールバックに失敗しました (request_id=%s)",
                request_id,
            )
        raise

    return json_response(
        200,
        {
            "item": _clean_item(updated_item),
            "agent": _sanitize_agent(matched_entries[0]),
            "cache_ttl_seconds": _resolve_cache_ttl(),
        },
    )


def reject_permission_request(
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    request_id: str,
    event: dict[str, Any],
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """権限リクエストを却下する（SSM は変更しない）。"""
    if auth.channel != "web":
        return error_response(403, "FORBIDDEN", "権限の却下は管理画面（/web/*）専用です")

    request_id = validate_id(request_id)
    body = _parse_optional_json_body(event)
    review_note = validate_optional_str(body.get("review_note"), "review_note", max_len=500)

    item = _get_request_item(ddb_client, table_name, request_id)
    if item is None or item.get("type") != _PERM_REQ_TYPE:
        return error_response(
            404, "NOT_FOUND", "指定された権限リクエストが見つかりません"
        )

    if item.get("status") != "pending":
        return error_response(
            409,
            "CONFLICT",
            f"このリクエストはすでに処理済みです（status={item.get('status')}）",
        )

    epoch = (now_fn or now_epoch)()
    timestamp = now_iso(epoch)
    updated_item = dict(item)
    updated_item["status"] = "rejected"
    updated_item["review_note"] = review_note
    updated_item["reviewed_by"] = auth.principal
    updated_item["reviewed_at"] = timestamp
    updated_item["updated_at"] = timestamp
    updated_item["GSI1SK"] = f"{timestamp}#{request_id}"

    try:
        ddb_client.put_item(
            TableName=table_name,
            Item=to_ddb_item(updated_item),
            ConditionExpression="attribute_exists(PK) AND #status = :pending",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":pending": to_ddb_value("pending")},
        )
    except Exception as exc:
        if is_conditional_check_failed(exc):
            return error_response(
                409, "CONFLICT", "他の操作によりすでに処理済みです"
            )
        raise

    return json_response(200, {"item": _clean_item(updated_item)})


def _merge_unique(dst: list[str], src: list[Any]) -> None:
    """重複を除きつつ順序維持で文字列要素を dst へ追記する。"""
    seen = set(dst)
    for item in src:
        if isinstance(item, str) and item and item not in seen:
            seen.add(item)
            dst.append(item)


def list_agents(
    ssm_client: Any,
    param_name: str | None,
    auth: AuthContext,
) -> dict[str, Any]:
    """SSM トークン定義から各エージェントの現在の権限一覧を返す（sha256 は除外）。"""
    if auth.channel != "web":
        return error_response(403, "FORBIDDEN", "エージェント一覧の参照は管理画面（/web/*）専用です")

    resolved_param = _resolve_param_name(param_name)
    token_doc = _load_agent_tokens(ssm_client, resolved_param)
    # ローテーション等で同一 name のトークンが複数存在する場合も、管理画面で重複表示しないよう集約する
    aggregated: dict[str, dict[str, Any]] = {}
    for entry in token_doc["tokens"]:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name", "")).strip()
        if not name:
            continue
        if name not in aggregated:
            aggregated[name] = _sanitize_agent(entry)
        else:
            _merge_unique(aggregated[name]["allowed_roles"], entry.get("allowed_roles") or [])
            _merge_unique(aggregated[name]["allowed_apps"], entry.get("allowed_apps") or [])
            _merge_unique(
                aggregated[name]["deployable_apps"], entry.get("deployable_apps") or []
            )

    return json_response(
        200,
        {
            "agents": list(aggregated.values()),
            "cache_ttl_seconds": _resolve_cache_ttl(),
        },
    )


def update_agent_apps(
    ssm_client: Any,
    param_name: str | None,
    auth: AuthContext,
    agent_name: str,
    event: dict[str, Any],
) -> dict[str, Any]:
    """指定エージェントの allowed_apps / deployable_apps を SSM 上で直接更新する。"""
    if auth.channel != "web":
        return error_response(403, "FORBIDDEN", "エージェント権限の更新は管理画面（/web/*）専用です")

    agent_name = validate_non_empty_str(agent_name, "agent_name", max_len=128)
    try:
        body = parse_json_body(event)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    has_allowed = "allowed_apps" in body
    has_deployable = "deployable_apps" in body
    if not has_allowed and not has_deployable:
        raise ValidationError(
            "allowed_apps または deployable_apps のいずれかを指定してください"
        )

    new_allowed = (
        validate_app_slug_list(body["allowed_apps"], "allowed_apps")
        if has_allowed
        else None
    )
    new_deployable = (
        validate_app_slug_list(body["deployable_apps"], "deployable_apps")
        if has_deployable
        else None
    )

    resolved_param = _resolve_param_name(param_name)
    token_doc = _load_agent_tokens(ssm_client, resolved_param)
    matched_entries = [
        entry
        for entry in token_doc["tokens"]
        if isinstance(entry, dict) and str(entry.get("name", "")).strip() == agent_name
    ]
    if not matched_entries:
        return error_response(
            404,
            "NOT_FOUND",
            f"SSM トークン定義にエージェント '{agent_name}' が見つかりません",
        )

    for entry in matched_entries:
        if new_allowed is not None:
            entry["allowed_apps"] = new_allowed
        if new_deployable is not None:
            entry["deployable_apps"] = new_deployable

    _save_agent_tokens(ssm_client, resolved_param, token_doc)
    return json_response(
        200,
        {
            "agent": _sanitize_agent(matched_entries[0]),
            "cache_ttl_seconds": _resolve_cache_ttl(),
        },
    )
