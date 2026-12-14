"""CloudFront Signed Cookies の発行・削除を行うセッション API ハンドラー。"""

from __future__ import annotations

import logging
import os
from typing import Any, Callable

from common.auth_context import AuthContext
from common.cloudfront_signer import SigningKeyError, build_signed_cookies
from common.ddb import now_epoch, now_iso
from common.http import error_response, json_response

logger = logging.getLogger(__name__)

_DEFAULT_COOKIE_TTL_SECONDS = 30 * 24 * 60 * 60  # 30日
_DEFAULT_SIGNING_KEY_PARAM = "/agent-hub/cloudfront-signing-key"
_COOKIE_PATH = "/apps/"
_COOKIE_NAMES = (
    "CloudFront-Policy",
    "CloudFront-Signature",
    "CloudFront-Key-Pair-Id",
)

# Lambda コンテナ再利用時の SSM 呼び出しを抑えるため秘密鍵をメモリキャッシュする
_cached_private_key_param: str | None = None
_cached_private_key_pem: str | None = None


def clear_signing_key_cache() -> None:
    """テストや鍵ローテーション検証用に秘密鍵キャッシュを初期化する。"""
    global _cached_private_key_param, _cached_private_key_pem
    _cached_private_key_param = None
    _cached_private_key_pem = None


def _resolve_cookie_ttl(override: int | None = None) -> int:
    if override is not None:
        return max(int(override), 60)
    raw = os.environ.get("CLOUDFRONT_COOKIE_TTL_SECONDS", str(_DEFAULT_COOKIE_TTL_SECONDS))
    try:
        return max(int(raw), 60)
    except ValueError:
        return _DEFAULT_COOKIE_TTL_SECONDS


def _load_private_key_pem(ssm_client: Any, param_name: str) -> str:
    global _cached_private_key_param, _cached_private_key_pem
    if _cached_private_key_pem is not None and _cached_private_key_param == param_name:
        return _cached_private_key_pem

    res = ssm_client.get_parameter(Name=param_name, WithDecryption=True)
    pem = str(res["Parameter"]["Value"])
    _cached_private_key_param = param_name
    _cached_private_key_pem = pem
    return pem


def _format_cookie(name: str, value: str, max_age: int) -> str:
    return (
        f"{name}={value}; Path={_COOKIE_PATH}; "
        f"Secure; HttpOnly; SameSite=Lax; Max-Age={max_age}"
    )


def create_session(
    ssm_client: Any,
    auth: AuthContext,
    now_fn: Callable[[], int] | None = None,
    cloudfront_domain: str | None = None,
    key_pair_id: str | None = None,
    signing_key_param_name: str | None = None,
    cookie_ttl_seconds: int | None = None,
) -> dict[str, Any]:
    """Cognito 認証済みブラウザ向けに /apps/* 用の CloudFront Signed Cookies を発行する。"""
    if auth.channel != "web":
        return error_response(
            403, "FORBIDDEN", "Signed Cookie の発行はブラウザ認証（/web/*）専用です"
        )

    domain = (cloudfront_domain or os.environ.get("CLOUDFRONT_DOMAIN", "")).strip()
    resolved_key_pair_id = (
        key_pair_id or os.environ.get("CLOUDFRONT_KEY_PAIR_ID", "")
    ).strip()
    if not domain or not resolved_key_pair_id:
        return error_response(
            503,
            "CLOUDFRONT_AUTH_DISABLED",
            "CloudFront Signed Cookies 認証が構成されていません",
        )

    param_name = (
        signing_key_param_name
        or os.environ.get("CLOUDFRONT_SIGNING_KEY_PARAM_NAME")
        or _DEFAULT_SIGNING_KEY_PARAM
    )
    ttl_seconds = _resolve_cookie_ttl(cookie_ttl_seconds)
    epoch = (now_fn or now_epoch)()
    expires_epoch = epoch + ttl_seconds

    try:
        pem = _load_private_key_pem(ssm_client, param_name)
        signed = build_signed_cookies(
            resource_url=f"https://{domain}/apps/*",
            expires_epoch=expires_epoch,
            key_pair_id=resolved_key_pair_id,
            private_key_pem=pem,
        )
    except SigningKeyError as exc:
        logger.error("CloudFront 署名鍵の形式が不正です: %s", exc)
        return error_response(
            500, "INTERNAL_SERVER_ERROR", "署名鍵の構成に問題があります"
        )

    cookies = [
        _format_cookie(name, signed[name], ttl_seconds)
        for name in _COOKIE_NAMES
    ]
    return json_response(
        200,
        {
            "authenticated": True,
            "expires_at": now_iso(expires_epoch),
            "max_age_seconds": ttl_seconds,
        },
        cookies=cookies,
        extra_headers={"Cache-Control": "no-store"},
    )


def delete_session(auth: AuthContext) -> dict[str, Any]:
    """ブラウザ上の CloudFront Signed Cookies を即時無効化する。"""
    if auth.channel != "web":
        return error_response(
            403, "FORBIDDEN", "Signed Cookie の削除はブラウザ認証（/web/*）専用です"
        )

    cookies = [_format_cookie(name, "", 0) for name in _COOKIE_NAMES]
    return json_response(
        200,
        {"authenticated": False},
        cookies=cookies,
        extra_headers={"Cache-Control": "no-store"},
    )
