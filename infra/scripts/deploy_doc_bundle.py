#!/usr/bin/env python3
"""AWS ログイン不要で agent-hub API 経由により doc Artifact バンドル（複数 Markdown + 画像）を
デプロイ・取得・削除する CLI。

環境変数:
  AGENT_HUB_API_BASE_URL  API Gateway ベース URL
  AGENT_HUB_API_TOKEN     対象 role_scopes の書込権限を持つエージェント用 Bearer トークン

使い方:
  # 既存 doc Artifact にディレクトリ配下の .md + 画像を ZIP デプロイ
  ./infra/scripts/deploy_doc_bundle.py <artifact-id> <source-dir>

  # 親 doc Artifact を新規作成してからバンドルをデプロイ
  ./infra/scripts/deploy_doc_bundle.py <artifact-id> <source-dir> \\
    --create --title "設計書一式" --role shared --author antigravity

  # 送信せず対象ファイルのみ確認
  ./infra/scripts/deploy_doc_bundle.py <artifact-id> <source-dir> --dry-run

  # デプロイ済みファイル一覧を取得（--include-content で中身も表示）
  ./infra/scripts/deploy_doc_bundle.py <artifact-id> --list [--include-content]

  # デプロイ済み doc バンドルを削除
  ./infra/scripts/deploy_doc_bundle.py <artifact-id> --delete
"""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import re
import sys
import unicodedata
import urllib.error
from urllib.parse import quote
import urllib.request
import zipfile

_IGNORED_NAMES = {".DS_Store", "Thumbs.db"}
_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
_ALLOWED_EXTENSIONS = frozenset({".md", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"})
_MAX_FILES = 100
_MAX_PATH_LENGTH = 256
_MAX_TOTAL_BYTES = 4 * 1024 * 1024


def _collect_files(source_dir: Path) -> list[tuple[str, Path, int]]:
    """対象ディレクトリから許可拡張子（.md + 画像）の通常ファイルを収集する。"""
    collected: list[tuple[str, Path, int]] = []
    seen: set[str] = set()
    for file_path in sorted(source_dir.rglob("*")):
        # シンボリックリンクは誤同梱やディレクトリ外参照を防ぐため除外する
        if file_path.is_symlink() or not file_path.is_file():
            continue
        rel = file_path.relative_to(source_dir)
        if any(part.startswith(".") or part in _IGNORED_NAMES for part in rel.parts):
            continue
        if file_path.suffix.lower() not in _ALLOWED_EXTENSIONS:
            continue
        arcname = unicodedata.normalize("NFC", rel.as_posix())
        if len(arcname) > _MAX_PATH_LENGTH:
            raise ValueError(
                f"ファイルパスが上限（{_MAX_PATH_LENGTH} 文字）を超えています: {arcname}"
            )
        if ".." in arcname:
            raise ValueError(
                f"ファイルパスに '..' は使用できません（CloudFront 配信制約）: {arcname}"
            )
        if arcname in seen:
            raise ValueError(f"NFC 正規化後にパスが重複しました: {arcname}")
        seen.add(arcname)
        collected.append((arcname, file_path, file_path.stat().st_size))
    return collected


def _build_zip_bytes(files: list[tuple[str, Path, int]]) -> bytes:
    """収集済みファイルを ZIP バイト列にまとめる。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, file_path, _ in files:
            zf.write(file_path, arcname=arcname)
    return buf.getvalue()


def _request(
    method: str,
    url: str,
    token: str,
    data: bytes | None = None,
    content_type: str | None = None,
) -> tuple[int, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return exc.code, body
    except urllib.error.URLError as exc:
        return 0, json.dumps(
            {"error": {"code": "NETWORK_ERROR", "message": f"通信エラー: {exc.reason}"}},
            ensure_ascii=False,
        )


def _print_response(body: str) -> None:
    try:
        parsed = json.loads(body)
        print(json.dumps(parsed, ensure_ascii=False, indent=2))
    except json.JSONDecodeError:
        print(body)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="agent-hub API 経由で doc Artifact バンドル（複数 .md + 画像）をデプロイ・参照・削除します"
    )
    parser.add_argument("artifact_id", help="対象 doc Artifact ID")
    parser.add_argument(
        "source_dir",
        nargs="?",
        help="デプロイ対象のローカルディレクトリ（--list / --delete 時は不要）",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument("--list", action="store_true", help="デプロイ済みファイル一覧を取得する")
    mode_group.add_argument("--delete", action="store_true", help="デプロイ済みバンドルを削除する")
    parser.add_argument(
        "--include-content",
        action="store_true",
        help="--list 時に各ファイルの中身も取得する",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="送信せず対象ファイル一覧とサイズのみ表示する",
    )
    parser.add_argument(
        "--create",
        action="store_true",
        help="親 doc Artifact を新規作成してからバンドルをデプロイする",
    )
    parser.add_argument("--title", default="", help="--create 時の Artifact タイトル")
    parser.add_argument(
        "--role",
        action="append",
        dest="roles",
        help="--create 時の role_scopes（複数指定可。例: --role shared）",
    )
    parser.add_argument(
        "--author",
        default="antigravity",
        help="--create 時の author_agent（既定: antigravity）",
    )
    parser.add_argument(
        "--sensitivity",
        default="private_cloud",
        choices=["private_cloud", "public"],
        help="--create 時の sensitivity（既定: private_cloud）",
    )
    parser.add_argument(
        "--status",
        default="active",
        choices=["active", "draft", "archived"],
        help="--create 時の status（既定: active）",
    )
    parser.add_argument(
        "--tag",
        action="append",
        dest="tags",
        help="--create 時のタグ（複数指定可）",
    )
    parser.add_argument(
        "--body-md",
        default="",
        help="--create 時の概要 Markdown",
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("AGENT_HUB_API_BASE_URL", ""),
        help="API ベース URL（既定: 環境変数 AGENT_HUB_API_BASE_URL）",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("AGENT_HUB_API_TOKEN", ""),
        help="Bearer トークン（既定: 環境変数 AGENT_HUB_API_TOKEN）",
    )
    args = parser.parse_args()

    if not _ID_PATTERN.match(args.artifact_id) or ".." in args.artifact_id:
        print(
            f"エラー: artifact_id の形式が不正です: {args.artifact_id}",
            file=sys.stderr,
        )
        return 1

    if args.delete or args.list:
        base_url = args.base_url.rstrip("/")
        if not base_url or not args.token:
            print(
                "エラー: AGENT_HUB_API_BASE_URL と AGENT_HUB_API_TOKEN を環境変数またはオプションで指定してください。",
                file=sys.stderr,
            )
            return 1
        bundle_url = f"{base_url}/agent/artifacts/{quote(args.artifact_id, safe='')}/bundle"
        if args.delete:
            status, body = _request("DELETE", bundle_url, args.token)
        else:
            query = "?include_content=true" if args.include_content else ""
            status, body = _request("GET", f"{bundle_url}{query}", args.token)
        _print_response(body)
        return 0 if 200 <= status < 300 else 1

    if not args.source_dir:
        print("エラー: デプロイ時は source_dir を指定してください。", file=sys.stderr)
        return 1

    src = Path(args.source_dir)
    if not src.is_dir():
        print(f"エラー: ディレクトリが存在しません: {src}", file=sys.stderr)
        return 1

    try:
        files = _collect_files(src)
    except ValueError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 1

    if not files:
        print("エラー: 対象ファイル（.md / 画像）が見つかりません。", file=sys.stderr)
        return 1
    if not any(arc.lower().endswith(".md") for arc, _, _ in files):
        print("エラー: 1 件以上の .md ファイルが必要です。", file=sys.stderr)
        return 1
    if len(files) > _MAX_FILES:
        print(
            f"エラー: ファイル数（{len(files)} 件）が上限（{_MAX_FILES} 件）を超えています。",
            file=sys.stderr,
        )
        return 1

    total_raw_bytes = sum(size for _, _, size in files)
    if total_raw_bytes > _MAX_TOTAL_BYTES:
        print(
            f"エラー: 合計サイズ（{total_raw_bytes} bytes）が上限（{_MAX_TOTAL_BYTES} bytes）を超えています。",
            file=sys.stderr,
        )
        return 1

    zip_bytes = _build_zip_bytes(files)
    if len(zip_bytes) > _MAX_TOTAL_BYTES:
        print(
            f"エラー: ZIP サイズ（{len(zip_bytes)} bytes）が上限（{_MAX_TOTAL_BYTES} bytes）を超えています。",
            file=sys.stderr,
        )
        return 1

    if args.create and (not args.title or not args.roles):
        print(
            "エラー: --create を指定する場合は --title と --role（1件以上）が必須です。",
            file=sys.stderr,
        )
        return 1

    if args.dry_run:
        print(
            json.dumps(
                {
                    "dry_run": True,
                    "artifact_id": args.artifact_id,
                    "create_artifact": bool(args.create),
                    "file_count": len(files),
                    "total_raw_bytes": total_raw_bytes,
                    "zip_bytes": len(zip_bytes),
                    "files": [{"path": arc, "size": size} for arc, _, size in files],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    base_url = args.base_url.rstrip("/")
    if not base_url or not args.token:
        print(
            "エラー: AGENT_HUB_API_BASE_URL と AGENT_HUB_API_TOKEN を環境変数またはオプションで指定してください。",
            file=sys.stderr,
        )
        return 1

    created_parent = False
    if args.create:
        create_payload = json.dumps(
            {
                "id": args.artifact_id,
                "title": args.title,
                "author_agent": args.author,
                "status": args.status,
                "sensitivity": args.sensitivity,
                "role_scopes": args.roles,
                "artifact_kind": "doc",
                "tags": args.tags or [],
                "body_md": args.body_md,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        c_status, c_body = _request(
            "POST",
            f"{base_url}/agent/artifacts",
            args.token,
            data=create_payload,
            content_type="application/json",
        )
        if not (200 <= c_status < 300):
            _print_response(c_body)
            return 1
        created_parent = True

    bundle_url = f"{base_url}/agent/artifacts/{quote(args.artifact_id, safe='')}/bundle"
    status, body = _request(
        "PUT",
        bundle_url,
        args.token,
        data=zip_bytes,
        content_type="application/zip",
    )
    _print_response(body)
    if not (200 <= status < 300):
        if created_parent:
            print(
                f"注意: 親 Artifact '{args.artifact_id}' は作成済みです。"
                "次回は --create なしで再実行してください。",
                file=sys.stderr,
            )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
