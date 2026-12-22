"""API Gateway HTTP API (v2.0) 用ルーター Lambda エントリーポイント。"""

from __future__ import annotations

import logging
import os
from typing import Any, Callable
from urllib.parse import unquote

from common.auth_context import AuthContext, extract_auth_context
from common.ddb import get_dynamodb_client
from common.http import error_response, maybe_compress_response
from common.validation import ValidationError
from handlers import (
    app_bundles,
    app_records,
    artifacts,
    auth_session,
    doc_bundles,
    memories,
    permission_requests,
    push,
)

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
    s3_client: Any = None,
    cf_client: Any = None,
    web_bucket: str | None = None,
    distribution_id: str | None = None,
    ssm_client: Any = None,
    agent_tokens_param_name: str | None = None,
    lambda_client: Any = None,
    vapid_public_key_param_name: str | None = None,
    push_sender_function_name: str | None = None,
) -> dict[str, Any]:
    """パスセグメントと HTTP メソッドに応じて各ハンドラーへ振り分ける。"""
    def _ddb() -> Any:
        return ddb_client or get_dynamodb_client()

    def _ssm() -> Any:
        return ssm_client or permission_requests.get_ssm_client()

    def _lambda() -> Any:
        return lambda_client or push.get_lambda_client()

    if rest == ["auth", "session"] and channel == "web":
        if method == "POST":
            return auth_session.create_session(_ssm(), auth, now_fn)
        if method == "DELETE":
            return auth_session.delete_session(auth)

    if rest == ["push", "vapid-public-key"]:
        if method == "GET":
            return push.get_vapid_public_key(
                _ssm(), auth, vapid_public_key_param_name, now_fn
            )

    if rest == ["memories"]:
        if method == "GET":
            return memories.list_memories(_ddb(), table_name, auth, event)
        if method == "POST":
            return memories.create_memory(_ddb(), table_name, auth, event, now_fn)

    if len(rest) == 2 and rest[0] == "memories":
        item_id = rest[1]
        if method == "GET":
            return memories.get_memory(_ddb(), table_name, auth, item_id)
        if method == "PUT":
            return memories.update_memory(
                _ddb(), table_name, auth, item_id, event, now_fn
            )

    if len(rest) == 3 and rest[0] == "memories" and channel == "web":
        item_id, action = rest[1], rest[2]
        if action == "versions" and method == "GET":
            return memories.list_memory_versions(_ddb(), table_name, auth, item_id)
        if action == "rollback" and method == "POST":
            return memories.rollback_memory(
                _ddb(), table_name, auth, item_id, event, now_fn
            )

    if rest == ["artifacts"]:
        if method == "GET":
            return artifacts.list_artifacts(_ddb(), table_name, auth, event)
        if method == "POST":
            return artifacts.create_artifact(_ddb(), table_name, auth, event, now_fn)

    if len(rest) == 2 and rest[0] == "artifacts":
        item_id = rest[1]
        if method == "GET":
            return artifacts.get_artifact(_ddb(), table_name, auth, item_id)
        if method == "PUT":
            return artifacts.update_artifact(
                _ddb(), table_name, auth, item_id, event, now_fn
            )

    if len(rest) == 3 and rest[0] == "artifacts" and rest[2] == "bundle":
        item_id = rest[1]
        resolved_s3 = s3_client or app_bundles.get_s3_client()
        if method == "GET":
            return doc_bundles.get_doc_bundle(
                _ddb(), table_name, resolved_s3, web_bucket, auth, item_id, event
            )
        if method in ("PUT", "POST"):
            resolved_cf = cf_client or app_bundles.get_cloudfront_client()
            return doc_bundles.deploy_doc_bundle(
                _ddb(),
                table_name,
                resolved_s3,
                resolved_cf,
                web_bucket,
                distribution_id,
                auth,
                item_id,
                event,
                now_fn,
            )
        if method == "DELETE":
            resolved_cf = cf_client or app_bundles.get_cloudfront_client()
            return doc_bundles.delete_doc_bundle(
                _ddb(),
                table_name,
                resolved_s3,
                resolved_cf,
                web_bucket,
                distribution_id,
                auth,
                item_id,
                now_fn,
            )

    if len(rest) >= 4 and rest[0] == "artifacts" and rest[2] == "bundle":
        item_id = rest[1]
        file_path = "/".join(rest[3:])
        if method == "GET":
            resolved_s3 = s3_client or app_bundles.get_s3_client()
            return doc_bundles.get_doc_bundle_file(
                _ddb(), table_name, resolved_s3, web_bucket, auth, item_id, file_path
            )

    if len(rest) == 3 and rest[0] == "apps" and rest[2] == "records":
        slug = rest[1]
        if method == "GET":
            return app_records.list_records(_ddb(), table_name, auth, slug, event)

    if len(rest) == 4 and rest[0] == "apps" and rest[2] == "records":
        slug, key = rest[1], rest[3]
        if method == "POST" and key == "batch":
            return app_records.batch_write_records(
                _ddb(), table_name, auth, slug, event, now_fn
            )
        if method == "POST" and key == "batch-get":
            return app_records.batch_get_records(_ddb(), table_name, auth, slug, event)
        if method == "GET":
            return app_records.get_record(_ddb(), table_name, auth, slug, key)
        if method == "PUT":
            return app_records.put_record(
                _ddb(), table_name, auth, slug, key, event, now_fn
            )
        if method == "PATCH":
            return app_records.patch_record(
                _ddb(), table_name, auth, slug, key, event, now_fn
            )
        if method == "DELETE":
            return app_records.delete_record(_ddb(), table_name, auth, slug, key)

    if len(rest) == 3 and rest[0] == "apps" and rest[2] == "bundle":
        slug = rest[1]
        resolved_s3 = s3_client or app_bundles.get_s3_client()
        if method == "GET":
            return app_bundles.get_bundle(resolved_s3, web_bucket, auth, slug, event)
        if method in ("PUT", "POST"):
            resolved_cf = cf_client or app_bundles.get_cloudfront_client()
            return app_bundles.deploy_bundle(
                resolved_s3,
                resolved_cf,
                web_bucket,
                distribution_id,
                auth,
                slug,
                event,
                now_fn,
            )
        if method == "DELETE":
            resolved_cf = cf_client or app_bundles.get_cloudfront_client()
            return app_bundles.delete_bundle(
                resolved_s3,
                resolved_cf,
                web_bucket,
                distribution_id,
                auth,
                slug,
                now_fn,
            )

    if len(rest) >= 4 and rest[0] == "apps" and rest[2] == "bundle":
        slug = rest[1]
        file_path = "/".join(rest[3:])
        if method == "GET":
            resolved_s3 = s3_client or app_bundles.get_s3_client()
            return app_bundles.get_bundle_file(
                resolved_s3, web_bucket, auth, slug, file_path
            )

    if len(rest) == 4 and rest[0] == "apps" and rest[2] == "push":
        slug, action = rest[1], rest[3]
        if action == "subscriptions":
            if method == "POST":
                return push.upsert_subscription(
                    _ddb(), table_name, auth, slug, event, now_fn
                )
            if method == "DELETE":
                return push.delete_subscription(
                    _ddb(), table_name, auth, slug, event
                )
        if action == "send" and method == "POST":
            return push.send_push_notification(
                _ddb(),
                table_name,
                _lambda(),
                auth,
                slug,
                event,
                push_sender_function_name,
            )

    if rest == ["permission-requests"]:
        if method == "GET":
            return permission_requests.list_permission_requests(
                _ddb(), table_name, auth, event
            )
        if method == "POST":
            return permission_requests.create_permission_request(
                _ddb(),
                table_name,
                _ssm(),
                agent_tokens_param_name,
                auth,
                event,
                now_fn,
            )

    if len(rest) == 2 and rest[0] == "permission-requests":
        request_id = rest[1]
        if method == "GET":
            return permission_requests.get_permission_request(
                _ddb(), table_name, auth, request_id
            )

    if len(rest) == 3 and rest[0] == "permission-requests" and channel == "web":
        request_id, action = rest[1], rest[2]
        if action == "approve" and method == "POST":
            return permission_requests.approve_permission_request(
                _ddb(),
                table_name,
                _ssm(),
                agent_tokens_param_name,
                auth,
                request_id,
                event,
                now_fn,
            )
        if action == "reject" and method == "POST":
            return permission_requests.reject_permission_request(
                _ddb(), table_name, auth, request_id, event, now_fn
            )

    if rest == ["agents"] and channel == "web":
        if method == "GET":
            return permission_requests.list_agents(
                _ssm(), agent_tokens_param_name, auth
            )

    if len(rest) == 3 and rest[0] == "agents" and rest[2] == "apps" and channel == "web":
        agent_name = rest[1]
        if method == "PUT":
            return permission_requests.update_agent_apps(
                _ssm(), agent_tokens_param_name, auth, agent_name, event
            )

    return error_response(404, "NOT_FOUND", "指定されたエンドポイントは存在しません")


def lambda_handler(
    event: dict[str, Any],
    context: Any,
    ddb_client: Any = None,
    table_name: str | None = None,
    now_fn: Callable[[], int] | None = None,
    s3_client: Any = None,
    cf_client: Any = None,
    web_bucket: str | None = None,
    distribution_id: str | None = None,
    ssm_client: Any = None,
    agent_tokens_param_name: str | None = None,
    lambda_client: Any = None,
    vapid_public_key_param_name: str | None = None,
    push_sender_function_name: str | None = None,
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

    resolved_table = table_name or os.environ.get("TABLE_NAME", "agent-hub-items")

    try:
        response = _dispatch(
            method=method,
            channel=channel,
            rest=parts[1:],
            ddb_client=ddb_client,
            table_name=resolved_table,
            auth=auth,
            event=event,
            now_fn=now_fn,
            s3_client=s3_client,
            cf_client=cf_client,
            web_bucket=web_bucket,
            distribution_id=distribution_id,
            ssm_client=ssm_client,
            agent_tokens_param_name=agent_tokens_param_name,
            lambda_client=lambda_client,
            vapid_public_key_param_name=vapid_public_key_param_name,
            push_sender_function_name=push_sender_function_name,
        )
    except ValidationError as exc:
        response = error_response(400, "VALIDATION_ERROR", str(exc))
    except Exception:
        logger.exception("予期しないエラーが発生しました")
        response = error_response(
            500, "INTERNAL_SERVER_ERROR", "サーバー内部エラーが発生しました"
        )
    return maybe_compress_response(event, response)
