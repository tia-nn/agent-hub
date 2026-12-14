"""GSI1 一覧取得のページング（limit / 不透明カーソル）ヘルパー。"""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any, Callable

from common.ddb import from_ddb_item, to_ddb_item, to_ddb_value
from common.validation import ValidationError

DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 100

# 一覧は Lambda の 6MB レスポンス上限を超えないよう本文やファイル一覧詳細を返さず、単体 GET で取得させる
LIST_OMITTED_KEYS = frozenset({"body_md", "bundle_files"})

_CURSOR_KEYS = ("PK", "SK", "GSI1PK", "GSI1SK")


def parse_limit(raw: str | None) -> int:
    """limit クエリを 1〜MAX_LIST_LIMIT の整数として解釈する。"""
    if raw is None or raw == "":
        return DEFAULT_LIST_LIMIT
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValidationError(
            f"limit は 1〜{MAX_LIST_LIMIT} の整数で指定してください"
        ) from exc
    if value < 1 or value > MAX_LIST_LIMIT:
        raise ValidationError(f"limit は 1〜{MAX_LIST_LIMIT} の整数で指定してください")
    return value


def encode_cursor(item: dict[str, Any]) -> str:
    """一覧で最後に返したアイテムのキーを不透明なカーソル文字列にする。"""
    payload = {k: item[k] for k in _CURSOR_KEYS}
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(
    cursor: str, gsi1pk: str, pk_prefix: str = "ITEM#"
) -> dict[str, Any]:
    """カーソルを検証し、DynamoDB の ExclusiveStartKey 形式へ戻す。"""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (binascii.Error, ValueError, UnicodeError) as exc:
        raise ValidationError("cursor の形式が不正です") from exc

    if (
        not isinstance(payload, dict)
        or set(payload.keys()) != set(_CURSOR_KEYS)
        or not all(isinstance(payload[k], str) for k in _CURSOR_KEYS)
        # 別種別のパーティションや履歴レコードを起点にした読み出しを防ぐ
        or payload["GSI1PK"] != gsi1pk
        or payload["SK"] != "META"
        or not payload["PK"].startswith(pk_prefix)
    ):
        raise ValidationError("cursor の形式が不正です")
    return to_ddb_item(payload)


def query_type_index_page(
    ddb_client: Any,
    table_name: str,
    type_name: str,
    predicate: Callable[[dict[str, Any]], bool],
    limit: int,
    cursor: str | None,
    pk_prefix: str = "ITEM#",
) -> tuple[list[dict[str, Any]], str | None]:
    """GSI1 の TYPE#<type_name> を新しい順に走査し、条件に合う最大 limit 件と次カーソルを返す。

    ロール等の絞り込みはアプリ側で行うため、DynamoDB の LastEvaluatedKey ではなく
    「最後に返したアイテムのキー」をカーソルにして、取りこぼしなく続きから読めるようにする。
    """
    gsi1pk = f"TYPE#{type_name}"
    start_key = decode_cursor(cursor, gsi1pk, pk_prefix=pk_prefix) if cursor else None

    items: list[dict[str, Any]] = []
    last_included: dict[str, Any] | None = None

    while True:
        kwargs: dict[str, Any] = {
            "TableName": table_name,
            "IndexName": "GSI1",
            "KeyConditionExpression": "GSI1PK = :pk",
            "ExpressionAttributeValues": {":pk": to_ddb_value(gsi1pk)},
            "ScanIndexForward": False,
            # 次ページの有無を判定するため 1 件多く読む
            "Limit": limit + 1,
        }
        if start_key is not None:
            kwargs["ExclusiveStartKey"] = start_key

        res = ddb_client.query(**kwargs)
        for raw_ddb in res.get("Items", []):
            item = from_ddb_item(raw_ddb)
            if not predicate(item):
                continue
            if len(items) >= limit:
                # 条件に合う続きが確認できたので、最後に返したアイテムから再開させる
                assert last_included is not None
                return items, encode_cursor(last_included)
            items.append(item)
            last_included = item

        start_key = res.get("LastEvaluatedKey")
        if not start_key:
            return items, None
        if len(items) >= limit:
            # 続きに条件一致があるかは未確認だが、余分な走査を避けて次ページへ委ねる
            assert last_included is not None
            return items, encode_cursor(last_included)


def to_list_entry(item: dict[str, Any], internal_keys: frozenset[str] | set[str]) -> dict[str, Any]:
    """一覧用に内部キーと本文を除いたアイテム辞書を返す。"""
    return {
        k: v
        for k, v in item.items()
        if k not in internal_keys and k not in LIST_OMITTED_KEYS
    }
