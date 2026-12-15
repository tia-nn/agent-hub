"""DynamoDB 低レベルクライアントおよび型変換ユーティリティ。"""

from __future__ import annotations

from datetime import datetime, timezone
import math
import os
import time
from typing import Any

_ddb_client: Any = None


def get_dynamodb_client() -> Any:
    """DynamoDB 低レベルクライアントを遅延初期化して返す。"""
    global _ddb_client
    if _ddb_client is None:
        # テスト環境やローカル実行時に boto3 なしでも読み込めるよう遅延インポートする
        import boto3

        _ddb_client = boto3.client("dynamodb")
    return _ddb_client


# Lambda Init フェーズの CPU バーストを活かしてコールドスタート時の遅延を抑える
if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
    get_dynamodb_client()


def now_epoch() -> int:
    """現在の UNIX エポック秒（整数）を返す。"""
    return int(time.time())


def now_iso(epoch: int | None = None) -> str:
    """UTC の ISO 8601 形式（YYYY-MM-DDTHH:MM:SSZ）の時刻文字列を返す。"""
    ts = now_epoch() if epoch is None else epoch
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_ddb_value(val: Any) -> dict[str, Any]:
    """Python の値を DynamoDB 属性形式へ変換する。"""
    if val is None:
        return {"NULL": True}
    # bool は int のサブクラスであるため、必ず int より先に判定する
    if isinstance(val, bool):
        return {"BOOL": val}
    if isinstance(val, int):
        return {"N": str(val)}
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            raise ValueError("NaN または Inf は DynamoDB に保存できません")
        return {"N": str(val)}
    if isinstance(val, str):
        return {"S": val}
    if isinstance(val, list):
        return {"L": [to_ddb_value(item) for item in val]}
    if isinstance(val, dict):
        return {"M": {str(k): to_ddb_value(v) for k, v in val.items()}}
    raise TypeError(f"DynamoDB で未対応の型です: {type(val).__name__}")


def from_ddb_value(attr: dict[str, Any]) -> Any:
    """DynamoDB 属性形式を Python の値へ復元する。"""
    if "NULL" in attr:
        return None
    if "BOOL" in attr:
        return bool(attr["BOOL"])
    if "S" in attr:
        return attr["S"]
    if "N" in attr:
        raw = attr["N"]
        if "." in raw or "e" in raw or "E" in raw:
            return float(raw)
        return int(raw)
    if "L" in attr:
        return [from_ddb_value(item) for item in attr["L"]]
    if "M" in attr:
        return {k: from_ddb_value(v) for k, v in attr["M"].items()}
    if "SS" in attr:
        return list(attr["SS"])
    if "NS" in attr:
        return [
            float(x) if ("." in x or "e" in x or "E" in x) else int(x)
            for x in attr["NS"]
        ]
    raise ValueError(f"未知の DynamoDB 属性形式です: {list(attr.keys())}")


def to_ddb_item(mapping: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """辞書を DynamoDB アイテム形式へ変換する。"""
    return {str(k): to_ddb_value(v) for k, v in mapping.items()}


def from_ddb_item(item: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """DynamoDB アイテム形式を Python の辞書へ復元する。"""
    return {k: from_ddb_value(v) for k, v in item.items()}


def get_error_code(exc: Exception) -> str:
    """AWS クライアント例外からエラーコード文字列を抽出する。"""
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return ""
    error = response.get("Error")
    if not isinstance(error, dict):
        return ""
    return str(error.get("Code", ""))


def is_conditional_check_failed(exc: Exception) -> bool:
    """単一操作またはトランザクションにおける条件付き書込失敗かを判定する。"""
    code = get_error_code(exc)
    if code == "ConditionalCheckFailedException":
        return True
    if code == "TransactionCanceledException":
        response = getattr(exc, "response", {})
        reasons = response.get("CancellationReasons", [])
        return any(
            isinstance(r, dict) and r.get("Code") == "ConditionalCheckFailed"
            for r in reasons
        )
    return False
