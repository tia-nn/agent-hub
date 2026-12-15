"""共通バリデーションおよび機密境界ガードレール。"""

from __future__ import annotations

import re
from typing import Any

VALID_ROLES = {"shared", "secretary", "uncensored"}
VALID_STATUSES = {"draft", "active", "archived"}
VALID_SENSITIVITIES = {"public", "private_cloud"}
VALID_TIERS = {"core", "on_demand"}
VALID_ARTIFACT_KINDS = {"pwa", "doc"}
VALID_APP_PERMISSIONS = {"allowed_apps", "deployable_apps"}
VALID_PERMISSION_REQUEST_STATUSES = {"pending", "approved", "rejected"}
RESERVED_APP_SLUGS = frozenset({"hub"})

# DynamoDB 単一アイテム上限 400KB に対してメタデータ分の余白を確保する
MAX_BODY_BYTES = 300 * 1024

ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
KEY_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}$")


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


def validate_id(value: Any) -> str:
    """アイテム ID の形式を検証する。"""
    if not isinstance(value, str) or not ID_PATTERN.match(value):
        raise ValidationError(
            "id は先頭英数字・以降英数字/._- の 1〜128 文字で指定してください"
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
            "key は先頭英数字・以降英数字/._:- の 1〜128 文字で指定してください"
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


def validate_optional_str(
    value: Any, field_name: str, max_len: int = 1000, default: str = ""
) -> str:
    """任意文字列の型と最大文字数を検証する。"""
    if value is None:
        return default
    if not isinstance(value, str):
        raise ValidationError(f"{field_name} は文字列で指定してください")
    cleaned = value.strip()
    if len(cleaned) > max_len:
        raise ValidationError(f"{field_name} は {max_len} 文字以内で指定してください")
    return cleaned


def validate_app_permissions(
    value: Any, default: list[str] | None = None
) -> list[str]:
    """要求・承認するアプリ権限種別配列（重複除去・順序維持）を検証する。"""
    if value is None:
        if default is not None:
            return list(default)
        raise ValidationError("permissions は必須です")
    if not isinstance(value, list) or len(value) == 0:
        raise ValidationError("permissions は 1 件以上の配列で指定してください")
    normalized: list[str] = []
    seen: set[str] = set()
    for perm in value:
        if not isinstance(perm, str) or perm not in VALID_APP_PERMISSIONS:
            raise ValidationError(
                f"permissions に不正な権限が含まれています: {perm}"
                f"（有効値: {sorted(VALID_APP_PERMISSIONS)}）"
            )
        if perm not in seen:
            seen.add(perm)
            normalized.append(perm)
    return normalized


def validate_app_slug_list(
    value: Any, field_name: str, allow_wildcard: bool = True
) -> list[str]:
    """エージェント権限用のアプリスラッグ配列（'*' または有効な slug）を検証する。"""
    if not isinstance(value, list):
        raise ValidationError(f"{field_name} は配列で指定してください")
    normalized: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValidationError(f"{field_name} の各要素は空でない文字列にしてください")
        cleaned = item.strip()
        if cleaned == "*":
            if not allow_wildcard:
                raise ValidationError(f"{field_name} に '*' は指定できません")
        else:
            cleaned = validate_slug(cleaned)
            if cleaned in RESERVED_APP_SLUGS:
                raise ValidationError(
                    f"予約スラッグ '{cleaned}' は {field_name} に指定できません"
                )
        if cleaned not in seen:
            seen.add(cleaned)
            normalized.append(cleaned)
    return normalized
