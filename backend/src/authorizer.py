"""/agent/* エンドポイント用の API Gateway Lambda Authorizer。"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from typing import Any, Callable

_ssm_client: Any = None
_cached_tokens: list[dict[str, Any]] | None = None
_cache_expires_at: float = 0.0


def _get_ssm_client() -> Any:
    """SSM クライアントを遅延初期化して返す。"""
    global _ssm_client
    if _ssm_client is None:
        import boto3

        _ssm_client = boto3.client("ssm")
    return _ssm_client


def clear_cache() -> None:
    """テストおよび再読込用にトークンキャッシュを初期化する。"""
    global _cached_tokens, _cache_expires_at
    _cached_tokens = None
    _cache_expires_at = 0.0


def _load_tokens(ssm_client: Any, now: float) -> list[dict[str, Any]]:
    """SSM Parameter Store からトークン定義を読み込み、TTL 内はキャッシュを返す。"""
    global _cached_tokens, _cache_expires_at

    if _cached_tokens is not None and now < _cache_expires_at:
        return _cached_tokens

    param_name = os.environ.get("AGENT_TOKENS_PARAM_NAME", "/agent-hub/agent-tokens")
    ttl_seconds = int(os.environ.get("TOKEN_CACHE_TTL_SECONDS", "300"))

    res = ssm_client.get_parameter(Name=param_name, WithDecryption=True)
    raw_value = res["Parameter"]["Value"]
    parsed = json.loads(raw_value)
    tokens = parsed.get("tokens")
    if not isinstance(tokens, list):
        raise ValueError("SSM パラメータ内の tokens が配列ではありません")

    _cached_tokens = tokens
    _cache_expires_at = now + max(ttl_seconds, 0)
    return tokens


def _extract_bearer_token(headers: Any) -> str | None:
    """HTTP ヘッダーから Bearer トークンを大文字小文字非依存で抽出する。"""
    if not isinstance(headers, dict):
        return None
    normalized = {str(k).lower(): v for k, v in headers.items()}
    auth_header = normalized.get("authorization")
    if not isinstance(auth_header, str):
        return None
    parts = auth_header.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def lambda_handler(
    event: dict[str, Any],
    context: Any,
    ssm_client: Any = None,
    now_fn: Callable[[], float] | None = None,
) -> dict[str, Any]:
    """Bearer トークンの SHA-256 ハッシュを検証し、ロール・アプリ権限コンテキストを返す。"""
    token = _extract_bearer_token(event.get("headers"))
    if not token:
        return {"isAuthorized": False}

    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    client = ssm_client or _get_ssm_client()
    current_time = (now_fn or time.time)()

    try:
        tokens = _load_tokens(client, current_time)
    except Exception:
        # トークン平文や内部設定を外部へ漏らさず、安全側に倒して拒否する
        return {"isAuthorized": False}

    matched: dict[str, Any] | None = None
    for entry in tokens:
        if not isinstance(entry, dict):
            continue
        expected_hash = entry.get("sha256")
        if not isinstance(expected_hash, str) or not expected_hash:
            continue
        if hmac.compare_digest(expected_hash.lower(), token_hash):
            matched = entry

    if matched is None:
        return {"isAuthorized": False}

    agent_name = matched.get("name")
    allowed_roles = matched.get("allowed_roles")
    allowed_apps = matched.get("allowed_apps", [])
    deployable_apps = matched.get("deployable_apps", [])
    if (
        not isinstance(agent_name, str)
        or not agent_name.strip()
        or not isinstance(allowed_roles, list)
        or not isinstance(allowed_apps, list)
        or not isinstance(deployable_apps, list)
    ):
        return {"isAuthorized": False}

    return {
        "isAuthorized": True,
        "context": {
            "agent_name": agent_name.strip(),
            "allowed_roles": json.dumps(allowed_roles, ensure_ascii=False),
            "allowed_apps": json.dumps(allowed_apps, ensure_ascii=False),
            "deployable_apps": json.dumps(deployable_apps, ensure_ascii=False),
        },
    }
