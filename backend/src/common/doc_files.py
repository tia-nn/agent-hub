"""doc Artifact の複数ファイル（META の目次 files と子アイテム FILE#<path>）を組み立てるヘルパー。"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
from typing import Any

from common.validation import ValidationError

FILE_SK_PREFIX = "FILE#"

# 1 Artifact あたりの総ファイル数。セット全体を 1 回のトランザクションで作り直せる範囲に抑える
MAX_DOC_FILES = 99
# TransactWriteItems は 1 回 100 アクションまでで、うち 1 件を META の更新に使う
MAX_FILE_CHANGES_PER_REQUEST = 99
# TransactWriteItems の合計 4MB から、META（最大 400KB）と各ファイルの属性分を差し引いた余白
MAX_FILES_REQUEST_BYTES = 3 * 1024 * 1024
# META は概要 body_md（最大 300KB）と目次を 1 アイテムに持つため、400KB 上限の手前で止める
MAX_META_ITEM_BYTES = 390 * 1024
MAX_TITLE_LENGTH = 200

_HEADING_RE = re.compile(r"^ {0,3}#[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


@dataclass(frozen=True)
class FileChanges:
    """差分適用後の目次と、書き込み・削除が必要な子アイテム。"""

    manifest: list[dict[str, Any]]
    puts: list[dict[str, Any]]
    deletes: list[str]


def file_sk(path: str) -> str:
    """子アイテムのソートキーを返す。"""
    return f"{FILE_SK_PREFIX}{path}"


def extract_title(path: str, body_md: str) -> str:
    """最初のレベル 1 見出しをタイトルにし、無ければ拡張子を除いたファイル名を返す。"""
    lines = body_md.lstrip("﻿").splitlines()
    start = 0
    # YAML frontmatter 内のコメント行（# ...）を見出しと誤認しないよう読み飛ばす
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() in ("---", "..."):
                start = idx + 1
                break

    fence: str | None = None
    for line in lines[start:]:
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if fence is None:
                fence = marker
            elif marker[0] == fence[0] and len(marker) >= len(fence):
                fence = None
            continue
        if fence is not None:
            continue
        heading = _HEADING_RE.match(line)
        if heading and heading.group(1).strip():
            return heading.group(1).strip()[:MAX_TITLE_LENGTH]

    name = path.rsplit("/", 1)[-1]
    if name.endswith(".md"):
        name = name[: -len(".md")]
    return name[:MAX_TITLE_LENGTH]


def apply_file_changes(
    current_manifest: list[dict[str, Any]],
    upserts: list[tuple[str, str]],
    deletes: list[str],
    timestamp: str,
) -> FileChanges:
    """現在の目次に追加・上書き・削除の差分を適用し、上限を検証する。"""
    if len(upserts) + len(deletes) > MAX_FILE_CHANGES_PER_REQUEST:
        raise ValidationError(
            f"1 回の更新で変更できるファイルは {MAX_FILE_CHANGES_PER_REQUEST} 件までです"
        )
    total_bytes = sum(len(body.encode("utf-8")) for _, body in upserts)
    if total_bytes > MAX_FILES_REQUEST_BYTES:
        raise ValidationError(
            f"1 回の更新で送れる本文の合計は {MAX_FILES_REQUEST_BYTES} bytes までです"
        )

    overlap = sorted({path for path, _ in upserts} & set(deletes))
    if overlap:
        raise ValidationError(
            f"put_files と delete_files に同じ path が含まれています: {overlap[0]}"
        )

    entries = {entry["path"]: dict(entry) for entry in current_manifest}
    for path in deletes:
        if path not in entries:
            raise ValidationError(f"delete_files に存在しない path が含まれています: {path}")
        del entries[path]

    puts: list[dict[str, Any]] = []
    for path, body_md in upserts:
        encoded = body_md.encode("utf-8")
        sha256 = hashlib.sha256(encoded).hexdigest()
        existing = entries.get(path)
        # 内容が同じファイルは書き込まず、更新日時も変えない
        if existing is not None and existing.get("sha256") == sha256:
            continue
        entry = {
            "path": path,
            "title": extract_title(path, body_md),
            "bytes": len(encoded),
            "sha256": sha256,
            "created_at": existing.get("created_at", timestamp) if existing else timestamp,
            "updated_at": timestamp,
        }
        entries[path] = entry
        puts.append({**entry, "body_md": body_md})

    if len(entries) > MAX_DOC_FILES:
        raise ValidationError(
            f"1 つの Artifact に置けるファイルは {MAX_DOC_FILES} 件までです"
        )

    manifest = [entries[path] for path in sorted(entries)]
    return FileChanges(manifest=manifest, puts=puts, deletes=list(deletes))


def build_file_item(item_id: str, file_entry: dict[str, Any]) -> dict[str, Any]:
    """子アイテム（ITEM#<id> / FILE#<path>）を組み立てる。GSI1 キーは持たせず一覧に出さない。"""
    return {
        "PK": f"ITEM#{item_id}",
        "SK": file_sk(file_entry["path"]),
        "type": "artifact_file",
        "artifact_id": item_id,
        **file_entry,
    }
