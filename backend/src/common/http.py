"""API Gateway HTTP API (v2.0) リクエスト/レスポンス処理ヘルパー。"""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any


def json_response(
    status_code: int,
    body: dict[str, Any],
    cookies: list[str] | None = None,
    extra_headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """JSON 形式の HTTP API v2.0 レスポンスを生成する。"""
    headers = {
        "Content-Type": "application/json; charset=utf-8",
    }
    if extra_headers:
        headers.update(extra_headers)

    response: dict[str, Any] = {
        "statusCode": status_code,
        "headers": headers,
        "body": json.dumps(body, ensure_ascii=False),
    }
    if cookies:
        response["cookies"] = cookies
    return response


def error_response(
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """統一フォーマットのエラーレスポンスを生成する。"""
    payload: dict[str, Any] = {
        "error": {
            "code": code,
            "message": message,
        }
    }
    if details:
        payload["error"]["details"] = details
    return json_response(status_code, payload)


def parse_json_body(event: dict[str, Any]) -> dict[str, Any]:
    """イベントから JSON オブジェクトボディを解析して返す。"""
    raw_body = event.get("body")
    if raw_body is None or raw_body == "":
        raise ValueError("リクエストボディが空です")

    if event.get("isBase64Encoded"):
        try:
            raw_body = base64.b64decode(raw_body).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError) as exc:
            raise ValueError("Base64 デコードに失敗しました") from exc

    if not isinstance(raw_body, str):
        raise ValueError("リクエストボディの形式が不正です")

    try:
        parsed = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        raise ValueError("JSON の構文が不正です") from exc

    if not isinstance(parsed, dict):
        raise ValueError("リクエストボディは JSON オブジェクトである必要があります")

    return parsed


def get_query_params(event: dict[str, Any]) -> dict[str, str]:
    """クエリパラメータ辞書を安全に取得する。"""
    params = event.get("queryStringParameters")
    if not isinstance(params, dict):
        return {}
    return {str(k): str(v) for k, v in params.items() if v is not None}
