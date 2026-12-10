"""API Gateway HTTP API (v2.0) 用ルーター Lambda エントリーポイント。"""

from __future__ import annotations

import logging
import os
from typing import Any, Callable
from urllib.parse import unquote

from common.auth_context import AuthContext, extract_auth_context
from common.ddb import get_dynamodb_client
from common.http import error_response
from common.validation import ValidationError
from handlers import app_records, artifacts, memories

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def _dispatch(
    method: str,
    channel: str,
    rest: list[str],
    ddb_client: Any,
    table_name: str,
    auth: AuthContext,
    event: dict[str, Any],
    now_fn: Callable[[], int] | None,
) -> dict[str, Any]:
    """パスセグメントと HTTP メソッドに応じて各ハンドラーへ振り分ける。"""
    if rest == ["memories"]:
        if method == "GET":
            return memories.list_memories(ddb_client, table_name, auth, event)
        if method == "POST":
            return memories.create_memory(ddb_client, table_name, auth, event, now_fn)

    if len(rest) == 2 and rest[0] == "memories":
        item_id = rest[1]
        if method == "GET":
            return memories.get_memory(ddb_client, table_name, auth, item_id)
        if method == "PUT":
            return memories.update_memory(
                ddb_client, table_name, auth, item_id, event, now_fn
            )

    if len(rest) == 3 and rest[0] == "memories" and channel == "web":
        item_id, action = rest[1], rest[2]
        if action == "versions" and method == "GET":
            return memories.list_memory_versions(ddb_client, table_name, auth, item_id)
        if action == "rollback" and method == "POST":
            return memories.rollback_memory(
                ddb_client, table_name, auth, item_id, event, now_fn
            )

    if rest == ["artifacts"]:
        if method == "GET":
            return artifacts.list_artifacts(ddb_client, table_name, auth, event)
        if method == "POST":
            return artifacts.create_artifact(ddb_client, table_name, auth, event, now_fn)

    if len(rest) == 2 and rest[0] == "artifacts":
        item_id = rest[1]
        if method == "GET":
            return artifacts.get_artifact(ddb_client, table_name, auth, item_id)
        if method == "PUT":
            return artifacts.update_artifact(
                ddb_client, table_name, auth, item_id, event, now_fn
            )

    if len(rest) == 3 and rest[0] == "apps" and rest[2] == "records":
        slug = rest[1]
        if method == "GET":
            return app_records.list_records(ddb_client, table_name, auth, slug)

    if len(rest) == 4 and rest[0] == "apps" and rest[2] == "records":
        slug, key = rest[1], rest[3]
        if method == "GET":
            return app_records.get_record(ddb_client, table_name, auth, slug, key)
        if method == "PUT":
            return app_records.put_record(
                ddb_client, table_name, auth, slug, key, event, now_fn
            )
        if method == "DELETE":
            return app_records.delete_record(ddb_client, table_name, auth, slug, key)

    return error_response(404, "NOT_FOUND", "指定されたエンドポイントは存在しません")


def lambda_handler(
    event: dict[str, Any],
    context: Any,
    ddb_client: Any = None,
    table_name: str | None = None,
    now_fn: Callable[[], int] | None = None,
) -> dict[str, Any]:
    """API Gateway HTTP API v2.0 イベントを処理するメインハンドラー。"""
    http_ctx = event.get("requestContext", {}).get("http", {})
    method = str(http_ctx.get("method", "")).upper()
    raw_path = str(event.get("rawPath", ""))
    parts = [unquote(p) for p in raw_path.strip("/").split("/") if p]

    if not parts or parts[0] not in {"web", "agent"}:
        return error_response(404, "NOT_FOUND", "指定されたエンドポイントは存在しません")

    channel = parts[0]
    auth = extract_auth_context(event, channel)
    if auth is None:
        return error_response(401, "UNAUTHORIZED", "認証情報が無効または不足しています")

    client = ddb_client or get_dynamodb_client()
    resolved_table = table_name or os.environ.get("TABLE_NAME", "agent-hub-items")

    try:
        return _dispatch(
            method=method,
            channel=channel,
            rest=parts[1:],
            ddb_client=client,
            table_name=resolved_table,
            auth=auth,
            event=event,
            now_fn=now_fn,
        )
    except ValidationError as exc:
        return error_response(400, "VALIDATION_ERROR", str(exc))
    except Exception:
        logger.exception("予期しないエラーが発生しました")
        return error_response(
            500, "INTERNAL_SERVER_ERROR", "サーバー内部エラーが発生しました"
        )
