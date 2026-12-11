#!/usr/bin/env python3
"""AWS ログイン不要で agent-hub API 経由により独立 PWA バンドルをデプロイ・取得・削除する CLI。

環境変数:
  AGENT_HUB_API_BASE_URL  API Gateway ベース URL
  AGENT_HUB_API_TOKEN     deployable_apps 権限を持つエージェント用 Bearer トークン

使い方:
  # ローカルディレクトリを ZIP 化してデプロイ（デフォルト）
  ./infra/scripts/deploy_pwa_api.py <app-slug> <source-dir>

  # デプロイ済みファイル一覧を取得（--include-content で中身も表示）
  ./infra/scripts/deploy_pwa_api.py <app-slug> --list [--include-content]

  # デプロイ済み PWA バンドルを削除
  ./infra/scripts/deploy_pwa_api.py <app-slug> --delete
"""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.request
import zipfile

_IGNORED_NAMES = {".DS_Store", "Thumbs.db"}
_SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_MAX_ZIP_BYTES = 4 * 1024 * 1024


def _build_zip_bytes(source_dir: Path) -> bytes:
    """対象ディレクトリ配下のファイルを ZIP バイト列にまとめる。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(source_dir.rglob("*")):
            if not file_path.is_file():
                continue
            rel = file_path.relative_to(source_dir)
            if any(part.startswith(".") or part in _IGNORED_NAMES for part in rel.parts):
                continue
            zf.write(file_path, arcname=rel.as_posix())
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


def main() -> int:
    parser = argparse.ArgumentParser(
        description="agent-hub API 経由で独立 PWA バンドルをデプロイ・参照・削除します"
    )
    parser.add_argument("app_slug", help="対象アプリスラッグ（小文字英数字とハイフン）")
    parser.add_argument(
        "source_dir",
        nargs="?",
        help="デプロイ対象のローカルディレクトリ（--list / --delete 時は不要）",
    )
    parser.add_argument("--list", action="store_true", help="デプロイ済みファイル一覧を取得する")
    parser.add_argument(
        "--include-content",
        action="store_true",
        help="--list 時に各ファイルの中身も取得する",
    )
    parser.add_argument("--delete", action="store_true", help="デプロイ済みバンドルを削除する")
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

    if not _SLUG_PATTERN.match(args.app_slug):
        print(
            f"エラー: app_slug は小文字英数字とハイフン（1〜64文字）で指定してください: {args.app_slug}",
            file=sys.stderr,
        )
        return 1

    base_url = args.base_url.rstrip("/")
    if not base_url or not args.token:
        print(
            "エラー: AGENT_HUB_API_BASE_URL と AGENT_HUB_API_TOKEN を環境変数またはオプションで指定してください。",
            file=sys.stderr,
        )
        return 1

    bundle_url = f"{base_url}/agent/apps/{args.app_slug}/bundle"

    if args.delete:
        status, body = _request("DELETE", bundle_url, args.token)
    elif args.list:
        query = "?include_content=true" if args.include_content else ""
        status, body = _request("GET", f"{bundle_url}{query}", args.token)
    else:
        if not args.source_dir:
            print("エラー: デプロイ時は source_dir を指定してください。", file=sys.stderr)
            return 1
        src = Path(args.source_dir)
        if not src.is_dir():
            print(f"エラー: ディレクトリが存在しません: {src}", file=sys.stderr)
            return 1
        if not (src / "index.html").is_file():
            print(
                f"エラー: ルート直下に index.html が見つかりません: {src / 'index.html'}",
                file=sys.stderr,
            )
            return 1
        zip_bytes = _build_zip_bytes(src)
        if len(zip_bytes) > _MAX_ZIP_BYTES:
            print(
                f"エラー: ZIP サイズ（{len(zip_bytes)} bytes）が上限（{_MAX_ZIP_BYTES} bytes）を超えています。",
                file=sys.stderr,
            )
            return 1
        status, body = _request(
            "PUT",
            bundle_url,
            args.token,
            data=zip_bytes,
            content_type="application/zip",
        )

    try:
        parsed = json.loads(body)
        print(json.dumps(parsed, ensure_ascii=False, indent=2))
    except json.JSONDecodeError:
        print(body)

    return 0 if 200 <= status < 300 else 1


if __name__ == "__main__":
    raise SystemExit(main())
