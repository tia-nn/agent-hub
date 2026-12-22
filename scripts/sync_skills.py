#!/usr/bin/env python3
"""agent-hub の Git 正本スキルをランタイム向けディレクトリ（Meta Muse 等）へ同期・検証する CLI。

標準ライブラリのみで動作する。
使い方:
  python3 scripts/sync_skills.py import --source .agents/skills --target ~/workspace/custom-skills --skill <name> [--dry-run] [--force]
  python3 scripts/sync_skills.py check  --source .agents/skills --target ~/workspace/custom-skills --skill <name>
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys
import tempfile
from typing import Any

OPTIONAL_SUBDIRS = ("scripts", "references", "assets")
KNOWN_SKILL_YAML_KEYS = ("name", "title", "description", "category", "include_in_prompt")
DEFAULT_CATEGORY = "Productivity"
DEFAULT_INCLUDE_IN_PROMPT = True

SKILL_NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
YAML_KEY_RE = re.compile(r"^([A-Za-z0-9_-]+)[ \t]*:(?:[ \t]+(.*)|[ \t]*)$")
BLOCK_HEADER_RE = re.compile(r"^([>|])(?:([1-9])([-+]?)|([-+]?)([1-9]?))(?:[ \t]+#.*)?[ \t]*$")
DOC_START_RE = re.compile(r"^---(?:[ \t]+#.*|[ \t]*)$")
DOC_END_RE = re.compile(r"^\.\.\.(?:[ \t]+#.*|[ \t]*)$")
ATX_HEADING_RE = re.compile(r"^#{1,6}[ \t]+(.+?)(?:[ \t]+#+[ \t]*)?$")
FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_YAML_EXTRA_ESCAPE_RE = re.compile(r"[\x7f-\x9f\u2028\u2029]")
_YAML_UNSUPPORTED_PLAIN_LEADING = set("[]{}&*!@`%?,")
_YAML_NULL_LITERALS = frozenset({"null", "Null", "NULL", "~"})
_YAML_SIMPLE_ESCAPES = {
    '"': '"', "\\": "\\", "/": "/", "n": "\n", "r": "\r", "t": "\t", "b": "\b",
    "f": "\f", "0": "\0", "a": "\a", "v": "\v", "e": "\x1b", " ": " ",
    "N": "\u0085", "_": "\u00a0", "L": "\u2028", "P": "\u2029",
}


class SkillSyncError(Exception):
    """スキル同期・検証時のエラー。"""


@dataclass(frozen=True)
class YamlScalar:
    value: str | None
    quoted: bool = False
    is_nested: bool = False


@dataclass(frozen=True)
class SkillFrontmatter:
    name: str
    description: str
    default_title: str


@dataclass(frozen=True)
class ParsedSkillYaml:
    values: dict[str, Any]
    unknown_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class SourceSkill:
    name: str
    source_root: Path
    source_dir: Path
    source_md: Path
    frontmatter: SkillFrontmatter
    subdirs: dict[str, Path]
    target_dir: Path


@dataclass(frozen=True)
class SymlinkAction:
    label: str
    dst: Path
    expected_target: Path | None
    action: str  # create | relink | force_relink | replace_matching_file | force_replace_file | force_replace_dir | remove_stale | unchanged
    detail: str
    warning: str | None = None


@dataclass(frozen=True)
class SkillPlan:
    name: str
    target_dir: Path
    create_target_dir: bool
    symlink_actions: tuple[SymlinkAction, ...]
    skill_yaml_path: Path
    skill_yaml_content: bytes
    skill_yaml_action: str  # create | update | unchanged
    skill_yaml_detail: str
    warnings: tuple[str, ...] = ()


@dataclass
class CheckResult:
    name: str
    drifts: list[str] = field(default_factory=list)


def validate_skill_name(name: str) -> str | None:
    if not name:
        return "スキル名が空です。"
    if not SKILL_NAME_RE.match(name):
        return f"スキル名 '{name}' が不正です。小文字英数字とハイフンのみ使用でき、先頭・末尾のハイフンは不可です。"
    return None


def _split_plain_inline_comment(text: str) -> tuple[str, bool]:
    for idx, ch in enumerate(text):
        if ch == "#" and idx > 0 and text[idx - 1] in (" ", "\t"):
            return text[:idx].rstrip(" \t"), True
    return text.rstrip(" \t"), False


def _parse_double_quoted(raw: str, source_label: str, line_no: int) -> str:
    out: list[str] = []
    i, n = 1, len(raw)
    while i < n:
        ch = raw[i]
        if ch == '"':
            if (rest := raw[i + 1 :].strip(" \t")) and not rest.startswith("#"):
                raise SkillSyncError(f"{source_label} の {line_no} 行目: 閉じダブルクォートの後ろに余分な文字があります。")
            return "".join(out)
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= n:
            raise SkillSyncError(f"{source_label} の {line_no} 行目: ダブルクォート文字列の末尾に未完のエスケープがあります。")
        esc = raw[i]
        if esc in _YAML_SIMPLE_ESCAPES:
            out.append(_YAML_SIMPLE_ESCAPES[esc])
            i += 1
        elif esc in ("x", "u", "U"):
            hex_len = {"x": 2, "u": 4, "U": 8}[esc]
            hex_part = raw[i + 1 : i + 1 + hex_len]
            if len(hex_part) != hex_len or not all(c in "0123456789abcdefABCDEF" for c in hex_part):
                raise SkillSyncError(f"{source_label} の {line_no} 行目: 不正なエスケープ '\\{esc}{hex_part}' です。")
            codepoint = int(hex_part, 16)
            if codepoint > 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF:
                raise SkillSyncError(
                    f"{source_label} の {line_no} 行目: 不正な Unicode コードポイント '\\{esc}{hex_part}' です。"
                )
            out.append(chr(codepoint))
            i += 1 + hex_len
        else:
            raise SkillSyncError(f"{source_label} の {line_no} 行目: 未対応のエスケープ '\\{esc}' です。")
    raise SkillSyncError(f"{source_label} の {line_no} 行目: ダブルクォート文字列が閉じられていません。")


def _parse_single_quoted(raw: str, source_label: str, line_no: int) -> str:
    out: list[str] = []
    i, n = 1, len(raw)
    while i < n:
        if raw[i] == "'":
            if i + 1 < n and raw[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            if (rest := raw[i + 1 :].strip(" \t")) and not rest.startswith("#"):
                raise SkillSyncError(f"{source_label} の {line_no} 行目: 閉じシングルクォートの後ろに余分な文字があります。")
            return "".join(out)
        out.append(raw[i])
        i += 1
    raise SkillSyncError(f"{source_label} の {line_no} 行目: シングルクォート文字列が閉じられていません。")


def _parse_block_scalar(
    lines: list[str],
    start_idx: int,
    style: str,
    chomp: str,
    indent: int | None,
    *,
    had_eof_nl: bool = True,
) -> tuple[str, int]:
    collected: list[str] = []
    idx, total = start_idx, len(lines)
    while idx < total:
        line = lines[idx]
        if line.strip(" \t") == "":
            collected.append(line)
            idx += 1
            continue
        leading = len(line) - len(line.lstrip(" "))
        if leading == 0 or (indent is not None and leading < indent):
            break
        indent = leading if indent is None else indent
        collected.append(line)
        idx += 1

    trailing_empty = 0
    while collected and collected[-1].strip(" \t") == "":
        trailing_empty += 1
        collected.pop()
    eof_no_nl = idx == total and not had_eof_nl
    if indent is None or not collected:
        empty_nls = trailing_empty - (1 if eof_no_nl and trailing_empty > 0 else 0)
        return ("\n" * empty_nls if chomp == "+" else "", idx)

    normalized = ["" if l.strip(" \t") == "" else l[indent:] for l in collected]
    if style == "|":
        body = "\n".join(normalized)
    else:
        parts: list[str] = []
        p, m = 0, len(normalized)
        while p < m:
            if normalized[p] == "":
                cnt = 0
                while p < m and normalized[p] == "":
                    cnt, p = cnt + 1, p + 1
                more = bool(parts) and (parts[-1].startswith((" ", "\t")) or (p < m and normalized[p].startswith((" ", "\t"))))
                parts.append("\n" * (cnt + (1 if more else 0)))
                continue
            if parts and not parts[-1].endswith("\n"):
                parts.append("\n" if parts[-1].startswith((" ", "\t")) or normalized[p].startswith((" ", "\t")) else " ")
            parts.append(normalized[p])
            p += 1
        body = "".join(parts)

    total_trailing_nls = (1 + trailing_empty) - (1 if eof_no_nl else 0)
    if chomp == "-":
        suffix = ""
    elif chomp == "+":
        suffix = "\n" * total_trailing_nls
    else:
        suffix = "\n" if total_trailing_nls > 0 else ""
    return (body + suffix, idx)


def _check_plain_colons(val: str, raw: str, source_label: str, line_no: int) -> None:
    if ": " in val or ":\t" in val or val.endswith(":"):
        raise SkillSyncError(f"{source_label} の {line_no} 行目: プレーン値に未クォートの ':' が含まれています: {raw}")


def parse_yaml_mapping(text: str, source_label: str, line_offset: int = 0) -> dict[str, YamlScalar]:
    """トップレベルの簡易 YAML マッピングを標準ライブラリのみでパースする。"""
    if text.startswith("\ufeff"):
        text = text[1:]
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    had_eof_nl = normalized.endswith("\n")
    if not normalized:
        lines: list[str] = []
    elif had_eof_nl:
        lines = normalized[:-1].split("\n")
    else:
        lines = normalized.split("\n")
    result: dict[str, YamlScalar] = {}
    i, total, doc_started = 0, len(lines), False

    while i < total:
        line, line_no = lines[i], line_offset + i + 1
        stripped = line.strip(" \t")
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if DOC_START_RE.match(line):
            if doc_started or result:
                raise SkillSyncError(f"{source_label} の {line_no} 行目: 複数ドキュメント（---）には対応していません。")
            doc_started = True
            i += 1
            continue
        if DOC_END_RE.match(line):
            for k in range(i + 1, total):
                if (tail := lines[k].strip(" \t")) and not tail.startswith("#"):
                    raise SkillSyncError(f"{source_label} の {line_offset + k + 1} 行目: ドキュメント終了（...）の後に内容があります。")
            break
        if line[0] in (" ", "\t"):
            raise SkillSyncError(f"{source_label} の {line_no} 行目: 予期しないインデント行があります。")
        match = YAML_KEY_RE.match(line)
        if not match:
            raise SkillSyncError(f"{source_label} の {line_no} 行目: YAML の 'key: value' 形式として解釈できません。")
        key = match.group(1)
        if key in result:
            raise SkillSyncError(f"{source_label} の {line_no} 行目: キー '{key}' が重複しています。")
        rest = (match.group(2) or "").strip(" \t")

        if rest == "" or rest.startswith("#"):
            j, has_nested = i + 1, False
            while j < total:
                ns = lines[j].strip(" \t")
                if not ns or ns.startswith("#"):
                    j += 1
                elif lines[j][0] in (" ", "\t"):
                    has_nested, j = True, j + 1
                else:
                    break
            result[key] = YamlScalar(value=None, is_nested=has_nested)
            i = j
            continue

        if rest[0] in (">", "|"):
            bm = BLOCK_HEADER_RE.match(rest)
            if not bm:
                raise SkillSyncError(f"{source_label} の {line_no} 行目: 不正または未対応のブロックスカラーヘッダ '{rest}' です。")
            indent_str = bm.group(2) or bm.group(5) or ""
            chomp = bm.group(3) or bm.group(4) or ""
            val, i = _parse_block_scalar(
                lines,
                i + 1,
                bm.group(1),
                chomp,
                int(indent_str) if indent_str else None,
                had_eof_nl=had_eof_nl,
            )
            result[key] = YamlScalar(value=val)
            continue

        if rest[0] in ('"', "'"):
            parser_fn = _parse_double_quoted if rest[0] == '"' else _parse_single_quoted
            result[key] = YamlScalar(value=parser_fn(rest, source_label, line_no), quoted=True)
            i += 1
            continue

        if rest[0] in _YAML_UNSUPPORTED_PLAIN_LEADING or rest in ("-", ":") or rest.startswith(("- ", "-\t", ": ", ":\t")):
            raise SkillSyncError(f"{source_label} の {line_no} 行目: 未対応の YAML 構文（フローコレクション・シーケンス・タグ等）です: {rest}")

        first_val, had_comment = _split_plain_inline_comment(rest)
        _check_plain_colons(first_val, rest, source_label, line_no)
        parts, j = [first_val], i + 1
        while not had_comment and j < total:
            ns = lines[j].strip(" \t")
            if not ns:
                k = j + 1
                while k < total and not lines[k].strip(" \t"):
                    k += 1
                if k < total and lines[k][0] in (" ", "\t") and not lines[k].lstrip(" \t").startswith("#"):
                    parts.append("\n" * (k - j))
                    j = k
                    continue
                break
            if lines[j][0] in (" ", "\t") and not ns.startswith("#"):
                cont_val, had_comment = _split_plain_inline_comment(ns)
                _check_plain_colons(cont_val, ns, source_label, line_offset + j + 1)
                parts.append(cont_val)
                j += 1
                continue
            break

        assembled: list[str] = []
        for part in parts:
            if not part.startswith("\n") and assembled and not assembled[-1].endswith("\n"):
                assembled.append(" ")
            assembled.append(part)
        plain_value = "".join(assembled)
        result[key] = YamlScalar(value=None if plain_value in _YAML_NULL_LITERALS else plain_value)
        i = j

    return result


def extract_frontmatter_and_body(content: str, source_label: str) -> tuple[str, str, int]:
    if content.startswith("\ufeff"):
        content = content[1:]
    lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if not lines or lines[0].rstrip(" \t") != "---":
        raise SkillSyncError(f"{source_label}: 先頭に YAML frontmatter の開始区切り '---' がありません。")
    for idx in range(1, len(lines)):
        if lines[idx].rstrip(" \t") == "---":
            fm = ("\n".join(lines[1:idx]) + "\n") if idx > 1 else ""
            return fm, "\n".join(lines[idx + 1 :]), 1
    raise SkillSyncError(f"{source_label}: YAML frontmatter の終了区切り '---' が見つかりません。")


def extract_first_heading(body: str) -> str | None:
    in_fence, fence_char, fence_len = False, "", 0
    for line in body.split("\n"):
        fm = FENCE_RE.match(line)
        if fm:
            marker = fm.group(1)
            if not in_fence:
                in_fence, fence_char, fence_len = True, marker[0], len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
            continue
        if not in_fence:
            hm = ATX_HEADING_RE.match(line)
            if hm and hm.group(1).strip(" \t"):
                return hm.group(1).strip(" \t")
    return None


def _read_utf8(path: Path, label: str) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SkillSyncError(f"{label} を UTF-8 として読み込めません ({path}): {exc}") from exc


def parse_skill_md(skill_md_path: Path, expected_skill_name: str) -> SkillFrontmatter:
    fm_text, body_text, line_offset = extract_frontmatter_and_body(_read_utf8(skill_md_path, "正本 SKILL.md"), str(skill_md_path))
    mapping = parse_yaml_mapping(fm_text, str(skill_md_path), line_offset=line_offset)
    name_entry = mapping.get("name")
    if name_entry is None or name_entry.is_nested or not (name_entry.value or "").strip():
        raise SkillSyncError(f"{skill_md_path}: frontmatter に必須フィールド 'name' がありません。")
    name = name_entry.value.strip(" \t")
    if (name_err := validate_skill_name(name)):
        raise SkillSyncError(f"{skill_md_path}: frontmatter の {name_err}")
    if name != expected_skill_name:
        raise SkillSyncError(f"{skill_md_path}: ディレクトリ名 '{expected_skill_name}' と frontmatter の name '{name}' が一致しません。")
    desc_entry = mapping.get("description")
    if desc_entry is None or desc_entry.is_nested or not (desc_entry.value or "").strip():
        raise SkillSyncError(f"{skill_md_path}: frontmatter に必須フィールド 'description' がありません。")
    return SkillFrontmatter(name, desc_entry.value, extract_first_heading(body_text) or name)


def format_yaml_string(value: str) -> str:
    """YAML 文字列値を常にダブルクォートで安全・決定的にシリアライズする。"""
    return _YAML_EXTRA_ESCAPE_RE.sub(lambda m: f"\\u{ord(m.group(0)):04x}", json.dumps(value, ensure_ascii=False))


def render_skill_yaml(*, name: str, title: str, description: str, category: str, include_in_prompt: bool) -> bytes:
    body = (
        f"name: {format_yaml_string(name)}\n"
        f"title: {format_yaml_string(title)}\n"
        f"description: {format_yaml_string(description)}\n"
        f"category: {format_yaml_string(category)}\n"
        f"include_in_prompt: {'true' if include_in_prompt else 'false'}\n"
    )
    return body.encode("utf-8")


def parse_existing_skill_yaml(skill_yaml_path: Path) -> ParsedSkillYaml:
    mapping = parse_yaml_mapping(_read_utf8(skill_yaml_path, "既存 skill.yaml"), str(skill_yaml_path))
    parsed: dict[str, Any] = {}
    unknown_keys = tuple(k for k in mapping if k not in KNOWN_SKILL_YAML_KEYS)
    for key in ("name", "title", "description", "category"):
        if (entry := mapping.get(key)) is None:
            continue
        if entry.is_nested or entry.value is None:
            raise SkillSyncError(f"{skill_yaml_path}: '{key}' の値が文字列ではありません。")
        parsed[key] = entry.value
    if (inc := mapping.get("include_in_prompt")) is not None:
        if inc.is_nested or inc.value is None or inc.quoted:
            raise SkillSyncError(f"{skill_yaml_path}: 'include_in_prompt' は true または false である必要があります。")
        if (low := inc.value.lower()) not in ("true", "false"):
            raise SkillSyncError(f"{skill_yaml_path}: 'include_in_prompt' の値 '{inc.value}' が不正です（true/false のみ可）。")
        parsed["include_in_prompt"] = low == "true"
    return ParsedSkillYaml(parsed, unknown_keys)


def _paths_overlap(a: Path, b: Path) -> bool:
    return a == b or a.is_relative_to(b) or b.is_relative_to(a)


def _safe_resolve(path: Path, label: str) -> Path:
    try:
        return path.resolve()
    except (OSError, RuntimeError) as exc:
        raise SkillSyncError(f"{label}のパス解決に失敗しました ({path}): {exc}") from exc


def _resolve_link_target(link_path: Path, raw_link: str) -> Path:
    raw = Path(raw_link)
    target = raw if raw.is_absolute() else (link_path.parent / raw)
    return _safe_resolve(target, f"symlink リンク先 ({link_path} -> {raw_link})")


def _resolve_source_entry(path: Path, source_root_resolved: Path, label: str, *, expect_dir: bool) -> Path:
    if not os.path.lexists(path):
        raise SkillSyncError(f"{label}が見つかりません: {path}")
    resolved = _safe_resolve(path, label.strip())
    if not resolved.is_relative_to(source_root_resolved):
        raise SkillSyncError(f"{label}が正本ルート外を指しています: {path} -> {resolved}")
    if expect_dir and (not path.exists() or not path.is_dir()):
        raise SkillSyncError(f"{label}がディレクトリではありません: {path}")
    if not expect_dir and (not path.exists() or not path.is_file()):
        raise SkillSyncError(f"{label}が見つかりません: {path}")
    return resolved


def _load_source_skills(source_root: Path, target_root: Path, skills: list[str]) -> tuple[list[SourceSkill], list[str]]:
    """--source / --target と指定全スキルの正本側を共通検証する。"""
    errors: list[str] = []
    if not source_root.exists():
        if os.path.lexists(source_root) and source_root.is_symlink():
            errors.append(f"正本パス (--source) が壊れた symlink または循環 symlink です: {source_root}")
        else:
            errors.append(f"正本ディレクトリ (--source) が存在しません: {source_root}")
    elif not source_root.is_dir():
        errors.append(f"正本パス (--source) がディレクトリではありません: {source_root}")

    if os.path.lexists(target_root):
        if target_root.is_symlink() and not target_root.exists():
            errors.append(f"取り込み先パス (--target) が壊れた symlink または循環 symlink です: {target_root}")
        elif not target_root.is_dir():
            errors.append(f"取り込み先パス (--target) がディレクトリではありません: {target_root}")
    else:
        for ancestor in target_root.parents:
            if os.path.lexists(ancestor):
                if ancestor.is_symlink() and not ancestor.exists():
                    errors.append(f"取り込み先パス (--target) の親パスが壊れた symlink または循環 symlink です: {ancestor}")
                elif not ancestor.is_dir():
                    errors.append(f"取り込み先パス (--target) の親パスがディレクトリではありません: {ancestor}")
                break

    if errors:
        return [], errors

    try:
        resolved_src_root = _safe_resolve(source_root, "正本ディレクトリ (--source)")
        resolved_tgt_root = _safe_resolve(target_root, "取り込み先ディレクトリ (--target)")
    except SkillSyncError as exc:
        return [], [str(exc)]

    if _paths_overlap(resolved_src_root, resolved_tgt_root):
        return [], [f"--source ({resolved_src_root}) と --target ({resolved_tgt_root}) が同一または包含関係にあるため実行できません。"]

    loaded: list[SourceSkill] = []
    for skill in skills:
        if (name_err := validate_skill_name(skill)):
            errors.append(f"[{skill}] {name_err}")
            continue
        source_skill_dir, target_skill_dir = source_root / skill, target_root / skill
        try:
            resolved_skill_dir = _resolve_source_entry(source_skill_dir, resolved_src_root, "正本スキルディレクトリ", expect_dir=True)
            resolved_tgt_skill_dir = _safe_resolve(target_skill_dir, "取り込み先スキルディレクトリ")
            if _paths_overlap(resolved_skill_dir, resolved_tgt_skill_dir):
                raise SkillSyncError(f"正本スキル ({resolved_skill_dir}) と取り込み先 ({resolved_tgt_skill_dir}) が同一または包含関係にあります。")
            resolved_md = _resolve_source_entry(source_skill_dir / "SKILL.md", resolved_src_root, "正本 SKILL.md ", expect_dir=False)
            fm = parse_skill_md(resolved_md, expected_skill_name=skill)
        except SkillSyncError as exc:
            errors.append(f"[{skill}] {exc}")
            continue

        subdirs: dict[str, Path] = {}
        sub_err = False
        for subdir in OPTIONAL_SUBDIRS:
            source_sub = source_skill_dir / subdir
            if not os.path.lexists(source_sub):
                continue
            try:
                subdirs[subdir] = _resolve_source_entry(source_sub, resolved_src_root, f"正本 {subdir}/ ", expect_dir=True)
            except SkillSyncError as exc:
                errors.append(f"[{skill}] {exc}")
                sub_err = True
        if not sub_err:
            loaded.append(SourceSkill(skill, resolved_src_root, resolved_skill_dir, resolved_md, fm, subdirs, target_skill_dir))

    return loaded, errors


def _plan_symlink(
    label: str, expected: Path, dst: Path, *, allow_matching_file: bool, force: bool
) -> SymlinkAction:
    """SKILL.md および付随ディレクトリの symlink 操作を統一ルールで計画・検証する。"""
    dst_parent_resolved = _safe_resolve(dst.parent, f"{label} の親ディレクトリ")
    if dst_parent_resolved / dst.name == expected:
        raise SkillSyncError(f"取り込み先 {dst} が正本 {expected} と同一パスのため symlink を作成できません。")
    if not os.path.lexists(dst):
        return SymlinkAction(label, dst, expected, "create", f"symlink 作成 -> {expected}")

    if dst.is_symlink():
        raw_link = os.readlink(dst)
        if raw_link == str(expected):
            return SymlinkAction(label, dst, expected, "unchanged", f"変更なし (-> {expected})")
        resolved_link: Path | None = None
        resolve_err: SkillSyncError | None = None
        try:
            resolved_link = _resolve_link_target(dst, raw_link)
        except SkillSyncError as exc:
            resolve_err = exc
        if resolved_link == expected and dst.exists():
            return SymlinkAction(label, dst, expected, "relink", f"絶対パス symlink へ正規化 ({raw_link} -> {expected})")
        if force:
            if resolve_err is not None:
                msg = f"解決できない既存 symlink を --force で張り替えます ({raw_link} -> {expected})"
            else:
                msg = f"異なるリンク先の既存 symlink を --force で張り替えます ({raw_link} -> {expected})"
            return SymlinkAction(label, dst, expected, "force_relink", msg, warning=f"{label}: {msg}")
        if resolve_err is not None:
            raise SkillSyncError(
                f"既存 symlink {dst} のリンク先 ({raw_link}) を解決できません: {resolve_err}。張り替えるには --force を指定してください。"
            ) from resolve_err
        raise SkillSyncError(f"既存 symlink {dst} のリンク先 ({raw_link}) が正本 ({expected}) と異なります。張り替えるには --force を指定してください。")

    try:
        if os.path.samefile(expected, dst):
            raise SkillSyncError(f"取り込み先 {dst} は正本 {expected} と同一の実体（ハードリンク等）のため置換できません。")
    except OSError as exc:
        raise SkillSyncError(f"取り込み先 {dst} の実体確認に失敗しました: {exc}") from exc

    if dst.is_dir():
        if force:
            msg = f"既存の実ディレクトリ {dst} を --force で削除して symlink へ置換します -> {expected}"
            return SymlinkAction(label, dst, expected, "force_replace_dir", msg, warning=f"{label}: {msg}")
        raise SkillSyncError(f"既存の実ディレクトリ {dst} が存在します。symlink へ置換するには --force を指定してください。")

    if dst.is_file() and allow_matching_file:
        try:
            same = dst.read_bytes() == expected.read_bytes()
        except OSError as exc:
            raise SkillSyncError(f"既存 {label} の内容比較に失敗しました ({dst}): {exc}") from exc
        if same:
            return SymlinkAction(label, dst, expected, "replace_matching_file", f"内容一致の通常ファイルを symlink へ置換 -> {expected}")

    if force:
        msg = f"既存ファイル {dst} を --force で symlink へ置換します -> {expected}"
        return SymlinkAction(label, dst, expected, "force_replace_file", msg, warning=f"{label}: {msg}")
    if dst.is_file() and allow_matching_file:
        raise SkillSyncError(f"既存の通常ファイル {dst} は正本 {expected} と内容が異なります。上書き置換するには --force を指定してください。")
    raise SkillSyncError(f"既存ファイル {dst} が存在するため {label} の symlink を作成できません。置換するには --force を指定してください。")


def _collect_link_entries(
    src: SourceSkill,
) -> tuple[list[tuple[str, Path, Path, bool]], list[tuple[str, Path, str]]]:
    """対象スキルの (期待リンク一覧, 正本から消えた古い symlink 一覧) を返す。"""
    targets: list[tuple[str, Path, Path, bool]] = [("SKILL.md", src.source_md, src.target_dir / "SKILL.md", True)]
    stale: list[tuple[str, Path, str]] = []
    for subdir in OPTIONAL_SUBDIRS:
        target_sub = src.target_dir / subdir
        if subdir in src.subdirs:
            targets.append((f"{subdir}/", src.subdirs[subdir], target_sub, False))
        elif target_sub.is_symlink():
            raw_link = os.readlink(target_sub)
            try:
                resolved_target = _resolve_link_target(target_sub, raw_link)
            except SkillSyncError:
                raw_path = Path(raw_link)
                norm_path = Path(os.path.normpath(str(raw_path if raw_path.is_absolute() else (target_sub.parent / raw_path))))
                if norm_path.is_relative_to(src.source_root):
                    stale.append((f"{subdir}/", target_sub, raw_link))
                continue
            if resolved_target.is_relative_to(src.source_root):
                stale.append((f"{subdir}/", target_sub, raw_link))
    return targets, stale


def build_import_plans(
    source_root: Path, target_root: Path, skills: list[str], *, force: bool
) -> tuple[list[SkillPlan], list[str]]:
    """全スキルの事前検証と import 計画作成を行う（書き込みなし）。"""
    source_skills, errors = _load_source_skills(source_root, target_root, skills)
    plans: list[SkillPlan] = []
    if errors:
        return plans, errors

    for src in source_skills:
        target_dir = src.target_dir
        if os.path.lexists(target_dir):
            if target_dir.is_symlink() or not target_dir.is_dir():
                errors.append(f"[{src.name}] 取り込み先 {target_dir} は実ディレクトリである必要があります。")
                continue
            create_target_dir = False
        else:
            create_target_dir = True

        symlink_actions: list[SymlinkAction] = []
        warnings: list[str] = []
        skill_has_error = False

        targets, stale = _collect_link_entries(src)
        for label, dst, raw_link in stale:
            symlink_actions.append(SymlinkAction(label, dst, None, "remove_stale", f"正本から削除された古い symlink を削除 ({raw_link})"))
        for label, expected, dst, allow_match in targets:
            try:
                act = _plan_symlink(label, expected, dst, allow_matching_file=allow_match, force=force)
                symlink_actions.append(act)
                if act.warning:
                    warnings.append(act.warning)
            except SkillSyncError as exc:
                errors.append(f"[{src.name}] {exc}")
                skill_has_error = True

        skill_yaml_path = target_dir / "skill.yaml"
        existing_meta: dict[str, Any] = {}
        existing_yaml_bytes: bytes | None = None

        def _force_warn_or_err(warn_msg: str, err_msg: str) -> None:
            nonlocal skill_has_error
            if force:
                warnings.append(warn_msg)
            else:
                errors.append(f"[{src.name}] {err_msg}")
                skill_has_error = True

        if os.path.lexists(skill_yaml_path):
            if skill_yaml_path.is_symlink():
                _force_warn_or_err(
                    f"skill.yaml: 既存 symlink ({skill_yaml_path}) を --force で通常ファイルとして初期化します。",
                    f"既存の {skill_yaml_path} は symlink です。通常ファイルとして再生成するには --force を指定してください。",
                )
            elif not skill_yaml_path.is_file():
                errors.append(f"[{src.name}] 既存の {skill_yaml_path} が通常ファイルではないため skill.yaml を生成できません。")
                skill_has_error = True
            else:
                try:
                    if os.path.samefile(src.source_md, skill_yaml_path):
                        errors.append(f"[{src.name}] {skill_yaml_path} が正本 SKILL.md と同一ファイルのため書き込みできません。")
                        skill_has_error = True
                    else:
                        existing_yaml_bytes = skill_yaml_path.read_bytes()
                        parsed_yaml = parse_existing_skill_yaml(skill_yaml_path)
                        existing_meta = parsed_yaml.values
                        if parsed_yaml.unknown_keys:
                            keys_str = ", ".join(parsed_yaml.unknown_keys)
                            _force_warn_or_err(
                                f"skill.yaml: 未知キーを --force で削除します: {keys_str}",
                                f"既存 skill.yaml に未知キーが含まれています: {keys_str}（削除して再生成するには --force を指定してください）",
                            )
                except (OSError, SkillSyncError) as exc:
                    _force_warn_or_err(
                        f"skill.yaml: 既存 skill.yaml の読み込み/検証に失敗したため --force で初期化します ({exc})",
                        f"{exc}（初期化するには --force を指定してください）",
                    )

        if skill_has_error:
            continue

        raw_title, raw_cat = existing_meta.get("title"), existing_meta.get("category")
        new_yaml_bytes = render_skill_yaml(
            name=src.frontmatter.name,
            title=raw_title if isinstance(raw_title, str) and raw_title.strip() else src.frontmatter.default_title,
            description=src.frontmatter.description,
            category=raw_cat if isinstance(raw_cat, str) and raw_cat.strip() else DEFAULT_CATEGORY,
            include_in_prompt=existing_meta.get("include_in_prompt", DEFAULT_INCLUDE_IN_PROMPT),
        )
        if existing_yaml_bytes is None and not os.path.lexists(skill_yaml_path):
            yaml_action, yaml_detail = "create", "skill.yaml 新規生成"
        elif existing_yaml_bytes == new_yaml_bytes and not skill_yaml_path.is_symlink():
            yaml_action, yaml_detail = "unchanged", "skill.yaml 変更なし"
        else:
            yaml_action, yaml_detail = "update", "skill.yaml 更新"

        plans.append(SkillPlan(
            src.name, target_dir, create_target_dir, tuple(symlink_actions),
            skill_yaml_path, new_yaml_bytes, yaml_action, yaml_detail, tuple(warnings),
        ))

    return plans, errors


def _atomic_symlink(dst: Path, target: Path) -> None:
    """ランダム接尾辞とリトライで一時 symlink を作成し、os.replace で配置する。"""
    tmp_path: Path | None = None
    for _ in range(16):
        candidate = dst.parent / f".{dst.name}.tmp.{os.getpid()}.{secrets.token_hex(6)}"
        try:
            os.symlink(str(target), candidate)
            tmp_path = candidate
            break
        except FileExistsError:
            continue
    if tmp_path is None:
        raise OSError(f"一時 symlink 名の確保に失敗しました: {dst}")
    try:
        os.replace(tmp_path, dst)
    except BaseException:
        if os.path.lexists(tmp_path):
            os.unlink(tmp_path)
        raise


def _replace_dir_with_symlink(dst: Path, target: Path) -> None:
    """実ディレクトリを一時退避→symlink作成（失敗時復元）→退避削除の二段階で置換する。"""
    backup_container = Path(tempfile.mkdtemp(prefix=f".{dst.name}.bak.", dir=str(dst.parent)))
    backup_dst = backup_container / dst.name
    try:
        os.rename(dst, backup_dst)
    except BaseException:
        backup_container.rmdir()
        raise
    try:
        os.symlink(str(target), dst)
    except BaseException:
        os.rename(backup_dst, dst)
        backup_container.rmdir()
        raise
    shutil.rmtree(backup_container)


def _atomic_write_bytes(dst: Path, data: bytes) -> None:
    """既存モード継承・新規 umask 反映で一時ファイル経由の原子的書き込みを行う。"""
    if os.path.lexists(dst) and not dst.is_symlink():
        mode = stat.S_IMODE(os.lstat(dst).st_mode)
    else:
        mask = os.umask(0o022)
        os.umask(mask)
        mode = 0o666 & ~mask

    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.tmp.", dir=str(dst.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(data)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, dst)
    except BaseException:
        if os.path.lexists(tmp_path):
            os.unlink(tmp_path)
        raise


def apply_import_plans(
    plans: list[SkillPlan], *, dry_run: bool, applied_log: list[str] | None = None, current_op: list[str] | None = None
) -> None:
    """検証済みの import 計画を表示（dry-run）または適用する。"""
    prefix = "[dry-run] " if dry_run else ""

    def _run_step(op: str, fn: Any) -> None:
        if current_op is not None:
            current_op[:] = [op]
        fn()
        if applied_log is not None:
            applied_log.append(op)

    for plan in plans:
        print(f"{prefix}スキル '{plan.name}' ({plan.target_dir}):")
        for warn in plan.warnings:
            print(f"  - [警告] {warn}")
        print(f"  - ディレクトリ{'作成' if plan.create_target_dir else '再利用'}: {plan.target_dir}")
        if not dry_run and plan.create_target_dir:
            _run_step(f"[{plan.name}] ディレクトリ作成: {plan.target_dir}", lambda p=plan.target_dir: p.mkdir(parents=True, exist_ok=True))

        for sym in plan.symlink_actions:
            print(f"  - {sym.label}: {sym.detail}")
            if dry_run or sym.action == "unchanged":
                continue
            if sym.action == "remove_stale":
                _run_step(f"[{plan.name}] {sym.label}: {sym.action}", lambda d=sym.dst: os.unlink(d))
            elif sym.action == "force_replace_dir":
                _run_step(f"[{plan.name}] {sym.label}: {sym.action}", lambda d=sym.dst, t=sym.expected_target: _replace_dir_with_symlink(d, t))
            else:
                _run_step(f"[{plan.name}] {sym.label}: {sym.action}", lambda d=sym.dst, t=sym.expected_target: _atomic_symlink(d, t))

        print(f"  - skill.yaml: {plan.skill_yaml_detail}")
        if not dry_run and plan.skill_yaml_action != "unchanged":
            _run_step(
                f"[{plan.name}] skill.yaml: {plan.skill_yaml_action}",
                lambda p=plan.skill_yaml_path, c=plan.skill_yaml_content: _atomic_write_bytes(p, c),
            )


def run_check(
    source_root: Path, target_root: Path, skills: list[str]
) -> tuple[list[CheckResult], list[str]]:
    """書き込みなしで対象スキルの整合性・ドリフトを検証する。"""
    source_skills, errors = _load_source_skills(source_root, target_root, skills)
    results: list[CheckResult] = []
    if errors:
        return results, errors

    for src in source_skills:
        res = CheckResult(name=src.name)
        target_dir = src.target_dir
        if not os.path.lexists(target_dir):
            res.drifts.append(f"取り込み先ディレクトリが存在しません: {target_dir}")
            results.append(res)
            continue
        if target_dir.is_symlink() or not target_dir.is_dir():
            res.drifts.append(f"取り込み先が実ディレクトリではありません: {target_dir}")
            results.append(res)
            continue

        targets, stale = _collect_link_entries(src)
        for label, dst, raw_link in stale:
            res.drifts.append(f"正本から削除された {label} への古い symlink が残っています: {dst} -> {raw_link}")
        for label, expected, dst, _ in targets:
            if not os.path.lexists(dst):
                res.drifts.append(f"{label} の symlink が存在しません: {dst}")
            elif not dst.is_symlink():
                res.drifts.append(f"{label} が symlink ではありません: {dst}")
            else:
                raw_link = os.readlink(dst)
                if raw_link != str(expected):
                    res.drifts.append(f"{label} のリンク先が一致しません（期待: {expected}, 実際: {raw_link}）")
                elif not dst.exists():
                    res.drifts.append(f"{label} の symlink 先が存在しません: {raw_link}")

        skill_yaml_path = target_dir / "skill.yaml"
        if not os.path.lexists(skill_yaml_path):
            res.drifts.append(f"必須ファイル skill.yaml が存在しません: {skill_yaml_path}")
        elif skill_yaml_path.is_symlink() or not skill_yaml_path.is_file():
            res.drifts.append(f"skill.yaml が通常ファイルではありません（symlink 等）: {skill_yaml_path}")
        else:
            try:
                parsed_yaml = parse_existing_skill_yaml(skill_yaml_path)
            except SkillSyncError as exc:
                res.drifts.append(f"skill.yaml のパースに失敗しました: {exc}")
            else:
                yaml_meta = parsed_yaml.values
                if parsed_yaml.unknown_keys:
                    res.drifts.append("skill.yaml に管理外の未知キーがあります: " + ", ".join(parsed_yaml.unknown_keys))
                for key in KNOWN_SKILL_YAML_KEYS:
                    if key not in yaml_meta:
                        res.drifts.append(f"skill.yaml に必須フィールド '{key}' がありません。")
                    elif key != "include_in_prompt" and not str(yaml_meta[key]).strip():
                        res.drifts.append(f"skill.yaml の '{key}' が空です。")
                if "name" in yaml_meta and yaml_meta["name"] != src.frontmatter.name:
                    res.drifts.append(f"skill.yaml の name が frontmatter と一致しません（期待: '{src.frontmatter.name}', 実際: '{yaml_meta['name']}'）")
                if "description" in yaml_meta and yaml_meta["description"] != src.frontmatter.description:
                    res.drifts.append("skill.yaml の description が frontmatter と一致しません。")

        results.append(res)

    return results, errors


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sync_skills.py", description="Git 正本スキルをランタイム向けディレクトリへ symlink 同期・検証するツール。")
    subparsers = parser.add_subparsers(dest="command", required=True)
    imp = subparsers.add_parser("import", help="指定したスキルを取り込み、symlink と skill.yaml を生成・更新する。")
    chk = subparsers.add_parser("check", help="書き込みなしで symlink・skill.yaml の整合性とドリフトを検証する。")
    for sub, tgt_help, sk_help in (
        (imp, "取り込み先ディレクトリ（例: ~/workspace/custom-skills）", "取り込むスキル名（複数回指定可）"),
        (chk, "検証対象ディレクトリ（例: ~/workspace/custom-skills）", "検証するスキル名（複数回指定可）"),
    ):
        sub.add_argument("--source", required=True, help="正本スキルルートディレクトリ（例: .agents/skills）")
        sub.add_argument("--target", required=True, help=tgt_help)
        sub.add_argument("--skill", action="append", required=True, dest="skills", help=sk_help)
    imp.add_argument("--dry-run", action="store_true", help="書き込まずに実行予定と --force 影響箇所の警告のみ表示する")
    imp.add_argument(
        "--force", action="store_true",
        help="競合・破壊的変更を強制実行する（対象: 内容が異なる既存 SKILL.md の置換、既存実ディレクトリの削除、異なるリンク先 symlink の張り替え、壊れた/symlink の skill.yaml の初期化、既存 skill.yaml 未知キーの削除）",
    )
    return parser


def _print_errors(header: str, errors: list[str]) -> None:
    print(header, file=sys.stderr)
    for err in errors:
        print(f"  - {err}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    source_root = Path(os.path.abspath(os.path.expanduser(args.source)))
    target_root = Path(os.path.abspath(os.path.expanduser(args.target)))
    skills = list(dict.fromkeys(args.skills))

    if args.command == "import":
        plans, errors = build_import_plans(source_root, target_root, skills, force=args.force)
        if errors:
            _print_errors("エラー: 事前検証で問題が見つかったため、変更を適用せず中止しました:", errors)
            return 1
        applied_log: list[str] = []
        current_op: list[str] = []
        try:
            apply_import_plans(plans, dry_run=args.dry_run, applied_log=applied_log, current_op=current_op)
        except OSError as exc:
            print(f"エラー: 適用処理の途中で失敗しました（一部変更が適用済みの可能性があります）: {exc}", file=sys.stderr)
            if current_op:
                print(f"  失敗箇所: {current_op[0]}", file=sys.stderr)
            print("  適用済み操作:" if applied_log else "  適用済み操作: なし", file=sys.stderr)
            for item in applied_log:
                print(f"    - {item}", file=sys.stderr)
            return 1
        print("dry-run 完了: ファイルの変更は行っていません。" if args.dry_run else f"完了: {len(plans)} 件のスキルを同期しました。")
        return 0

    results, errors = run_check(source_root, target_root, skills)
    has_drift = any(r.drifts for r in results)
    if errors:
        _print_errors("エラー: 検証前提に問題があります:", errors)
    if has_drift:
        print("ドリフトを検知しました:")
        for res in results:
            if res.drifts:
                print(f"  [{res.name}]")
                for drift in res.drifts:
                    print(f"    - {drift}")
    if errors or has_drift:
        return 1
    print(f"OK: {len(results)} 件のスキルにドリフトはありません。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
