"""共通バリデーションおよび機密境界ガードレール。"""

from __future__ import annotations

import re
from typing import Any
import unicodedata

VALID_ROLES = {"shared", "secretary", "coding", "uncensored"}
VALID_STATUSES = {"draft", "active", "archived"}
VALID_SENSITIVITIES = {"public", "private_cloud"}
VALID_TIERS = {"core", "on_demand"}
VALID_ARTIFACT_KINDS = {"pwa", "doc"}

# DynamoDB 単一アイテム上限 400KB に対してメタデータ分の余白を確保する
MAX_BODY_BYTES = 300 * 1024

MAX_FILE_PATH_LENGTH = 256

ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
KEY_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")


class ValidationError(Exception):
    """入力値の形式や業務制約違反を表す例外。"""


def validate_non_empty_str(value: Any, field_name: str, max_len: int = 512) -> str:
    """空でない文字列であることを検証する。"""
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field_name} は空でない文字列で指定してください")
    if len(value) > max_len:
        raise ValidationError(f"{field_name} は {max_len} 文字以内で指定してください")
    return value.strip()


def validate_positive_int(value: Any, field_name: str) -> int:
    """1 以上の整数であることを検証する。"""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValidationError(f"{field_name} は 1 以上の整数で指定してください")
    return value


def validate_sensitivity(value: Any, default: str | None = None) -> str:
    """sensitivity を検証する（public / private_cloud の 2 層のみ許可）。"""
    if value is None:
        if default is not None:
            return default
        raise ValidationError("sensitivity は必須です")
    if not isinstance(value, str) or value not in VALID_SENSITIVITIES:
        raise ValidationError(
            f"sensitivity は {sorted(VALID_SENSITIVITIES)} のいずれかを指定してください"
        )
    return value


def validate_role_scopes(
    value: Any,
    required: bool,
    default: list[str] | None = None,
) -> list[str]:
    """role_scopes を重複除去・順序維持で正規化して検証する。"""
    if value is None:
        if required:
            raise ValidationError("role_scopes は必須です")
        return list(default) if default is not None else ["shared"]

    if not isinstance(value, list) or len(value) == 0:
        raise ValidationError("role_scopes は 1 件以上の配列で指定してください")

    normalized: list[str] = []
    seen: set[str] = set()
    for role in value:
        if not isinstance(role, str) or role not in VALID_ROLES:
            raise ValidationError(
                f"role_scopes に不正なロールが含まれています: {role}"
            )
        if role not in seen:
            seen.add(role)
            normalized.append(role)
    return normalized


def validate_status(value: Any, default: str | None = "active") -> str:
    """status を検証する。"""
    if value is None:
        if default is not None:
            return default
        raise ValidationError("status は必須です")
    if not isinstance(value, str) or value not in VALID_STATUSES:
        raise ValidationError(
            f"status は {sorted(VALID_STATUSES)} のいずれかを指定してください"
        )
    return value


def validate_tier(value: Any, default: str | None = "on_demand") -> str:
    """Memory の tier を検証する。"""
    if value is None:
        if default is not None:
            return default
        raise ValidationError("tier は必須です")
    if not isinstance(value, str) or value not in VALID_TIERS:
        raise ValidationError(
            f"tier は {sorted(VALID_TIERS)} のいずれかを指定してください"
        )
    return value


def validate_artifact_kind(value: Any, default: str | None = "doc") -> str:
    """Artifact の artifact_kind を検証する。"""
    if value is None:
        if default is not None:
            return default
        raise ValidationError("artifact_kind は必須です")
    if not isinstance(value, str) or value not in VALID_ARTIFACT_KINDS:
        raise ValidationError(
            f"artifact_kind は {sorted(VALID_ARTIFACT_KINDS)} のいずれかを指定してください"
        )
    return value


def validate_id(value: Any, field_name: str = "id") -> str:
    """アイテム ID の形式を検証する。"""
    if not isinstance(value, str) or not ID_PATTERN.match(value):
        raise ValidationError(
            f"{field_name} は先頭英数字・以降英数字/._- の 1〜128 文字で指定してください"
        )
    return value


def validate_slug(value: Any) -> str:
    """アプリスラッグの形式を検証する。"""
    if not isinstance(value, str) or not SLUG_PATTERN.match(value):
        raise ValidationError(
            "app_slug は小文字英数字とハイフンの 1〜64 文字で指定してください"
        )
    return value


def validate_key(value: Any) -> str:
    """アプリレコードキーの形式を検証する。"""
    if not isinstance(value, str) or not KEY_PATTERN.match(value):
        raise ValidationError(
            "key は先頭英数字・以降英数字/._- の 1〜128 文字で指定してください"
        )
    return value


def validate_string_list(value: Any, field_name: str) -> list[str]:
    """文字列配列（重複除去・順序維持）を検証する。"""
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValidationError(f"{field_name} は文字列配列で指定してください")
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValidationError(f"{field_name} の各要素は空でない文字列にしてください")
        cleaned = item.strip()
        if cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def validate_body_md(value: Any, default: str = "") -> str:
    """Markdown 本文の型とサイズ上限（UTF-8 バイト数）を検証する。"""
    if value is None:
        return default
    if not isinstance(value, str):
        raise ValidationError("body_md は文字列で指定してください")
    if len(value.encode("utf-8")) > MAX_BODY_BYTES:
        raise ValidationError(
            f"body_md のサイズが上限（{MAX_BODY_BYTES} bytes）を超えています"
        )
    return value


def validate_file_path(value: Any) -> str:
    """doc Artifact のファイルパス（/ 区切りの相対パス・末尾 .md）を NFC 正規化して検証する。"""
    if not isinstance(value, str) or not value:
        raise ValidationError("path は空でない文字列で指定してください")
    # macOS 由来の NFD 表記と手入力の NFC 表記が別ファイル扱いにならないよう揃える
    path = unicodedata.normalize("NFC", value)
    if len(path) > MAX_FILE_PATH_LENGTH:
        raise ValidationError(
            f"path は {MAX_FILE_PATH_LENGTH} 文字以内で指定してください: {path}"
        )
    if not path.endswith(".md"):
        raise ValidationError(f"path は末尾を .md にしてください: {path}")
    if path.startswith("/") or "\\" in path:
        raise ValidationError(
            f"path は / 区切りの相対パスで指定してください（先頭の / と \\ は使えません）: {path}"
        )
    if any(unicodedata.category(ch) == "Cc" for ch in path):
        raise ValidationError("path に制御文字は使えません")
    if any(segment in ("", ".", "..") for segment in path.split("/")):
        raise ValidationError(
            f"path に空のセグメント・. ・.. は使えません: {path}"
        )
    return path


def validate_put_files(value: Any) -> list[tuple[str, str]]:
    """追加・上書きするファイル配列 put_files [{path, body_md}] を検証し (path, body_md) の一覧で返す。"""
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValidationError("put_files は配列で指定してください")
    result: list[tuple[str, str]] = []
    seen: set[str] = set()
    for entry in value:
        if not isinstance(entry, dict):
            raise ValidationError(
                "put_files の各要素は {path, body_md} のオブジェクトで指定してください"
            )
        path = validate_file_path(entry.get("path"))
        if path in seen:
            raise ValidationError(f"put_files に同じ path が重複しています: {path}")
        seen.add(path)
        body_md = entry.get("body_md")
        if not isinstance(body_md, str):
            raise ValidationError(f"put_files の body_md は文字列で指定してください: {path}")
        if len(body_md.encode("utf-8")) > MAX_BODY_BYTES:
            raise ValidationError(
                f"ファイルのサイズが上限（{MAX_BODY_BYTES} bytes）を超えています: {path}"
            )
        result.append((path, body_md))
    return result


def reject_files_with_body(value: Any) -> None:
    """読み取り専用の目次 files に本文が付いていたら、put_files の取り違えとして 400 にする。

    GET の結果をそのまま PUT に返す使い方は通したいので、目次の形（本文なし）の files は無視する。
    本文付きの files だけを弾き、ファイルが黙って更新されない事故を防ぐ。
    """
    if not isinstance(value, list):
        return
    if any(isinstance(entry, dict) and "body_md" in entry for entry in value):
        raise ValidationError(
            "ファイルの追加・上書きは put_files で指定してください"
            "（files は GET が返す目次で、書き込みには使えません）"
        )


def validate_delete_files(value: Any) -> list[str]:
    """削除するファイルパス配列を検証する。"""
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValidationError("delete_files は文字列配列で指定してください")
    result: list[str] = []
    seen: set[str] = set()
    for raw in value:
        path = validate_file_path(raw)
        if path in seen:
            raise ValidationError(f"delete_files に同じ path が重複しています: {path}")
        seen.add(path)
        result.append(path)
    return result
