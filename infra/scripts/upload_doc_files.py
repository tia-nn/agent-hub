#!/usr/bin/env python3
"""ローカルの Markdown ファイル群を doc Artifact の files として差分アップロードする CLI（AWS ログイン不要）。

サーバーの目次（各ファイルの sha256）と手元のファイルを比べ、新規・変更のあったファイルだけを送る。
手元に無いファイルは、--prune を付けたときだけサーバーからも削除する。

環境変数:
  AGENT_HUB_API_BASE_URL  API Gateway ベース URL
  AGENT_HUB_API_TOKEN     対象 Artifact の role_scopes へ書き込めるエージェント用 Bearer トークン

使い方:
  # 既存の doc Artifact へ差分アップロード
  ./infra/scripts/upload_doc_files.py <artifact-id> <source-dir>

  # 送る内容だけ確認する / 手元に無いファイルをサーバーからも削除する
  ./infra/scripts/upload_doc_files.py <artifact-id> <source-dir> --dry-run
  ./infra/scripts/upload_doc_files.py <artifact-id> <source-dir> --prune

  # Artifact が無ければ新規作成する（既にあれば通常の差分アップロード）
  ./infra/scripts/upload_doc_files.py <artifact-id> <source-dir> \\
      --create --title "設計書一式" --role-scopes coding --author-agent antigravity
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import unicodedata
import urllib.error
from urllib.parse import quote
import urllib.request

# サーバー側（backend/src/common/doc_files.py・validation.py）の上限と揃える
_MAX_DOC_FILES = 99
_MAX_FILE_CHANGES_PER_REQUEST = 99
_MAX_FILES_REQUEST_BYTES = 3 * 1024 * 1024
_MAX_FILE_BYTES = 300 * 1024
_MAX_FILE_PATH_LENGTH = 256

_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
_VALID_ROLES = {"shared", "secretary", "coding", "uncensored"}


class CliError(Exception):
    """利用者に伝えて終了するエラー。"""


def _collect_local_files(source_dir: Path) -> dict[str, bytes]:
    """source_dir 配下の .md を path（/ 区切り・NFC）→ 中身のバイト列で返す。"""
    result: dict[str, bytes] = {}
    for file_path in sorted(source_dir.rglob("*.md")):
        rel = file_path.relative_to(source_dir)
        if any(part.startswith(".") for part in rel.parts):
            continue
        # ディレクトリ外を指すリンクの中身を誤って送らないよう、シンボリックリンクは対象外にする
        if file_path.is_symlink() or not file_path.is_file():
            continue
        # macOS では NFD のファイル名があるため、サーバーと同じ NFC に揃えて比較する
        path = unicodedata.normalize("NFC", rel.as_posix())
        # 大文字小文字を区別しないファイルシステムでは *.MD も拾われるため、サーバーの規則で絞る
        if not path.endswith(".md"):
            continue
        if len(path) > _MAX_FILE_PATH_LENGTH:
            raise CliError(f"path が {_MAX_FILE_PATH_LENGTH} 文字を超えています: {path}")
        if any(unicodedata.category(ch) == "Cc" for ch in path):
            raise CliError(f"path に制御文字が含まれています: {path!r}")
        data = file_path.read_bytes()
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CliError(f"UTF-8 として読めないファイルです: {path}") from exc
        if path in result:
            raise CliError(f"Unicode 正規化後に同じ path になるファイルがあります: {path}")
        result[path] = data
    return result


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _request_json(
    method: str,
    url: str,
    token: str,
    payload: dict | None = None,
) -> tuple[int, dict]:
    headers = {"Authorization": f"Bearer {token}"}
    data = None
    if payload is not None:
        # 日本語を \\uXXXX にすると 2 倍に膨らみ Lambda のリクエスト上限に近づくため UTF-8 のまま送る
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    text = raw.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = {"raw": text}
    return status, parsed if isinstance(parsed, dict) else {"raw": parsed}


def _error_message(body: dict) -> str:
    error = body.get("error")
    if isinstance(error, dict):
        return f"{error.get('code', '')}: {error.get('message', '')}"
    return json.dumps(body, ensure_ascii=False)


def _check_limits(
    local: dict[str, bytes],
    upserts: list[str],
    deletes: list[str],
    total_after: int,
) -> None:
    """サーバーで 400 になる前に、手元で上限を確認する（分割アップロードには対応しない）。"""
    for path in upserts:
        if len(local[path]) > _MAX_FILE_BYTES:
            raise CliError(
                f"ファイルが {_MAX_FILE_BYTES} bytes を超えています: {path}（{len(local[path])} bytes）"
            )
    changes = len(upserts) + len(deletes)
    if changes > _MAX_FILE_CHANGES_PER_REQUEST:
        raise CliError(
            f"1 回で変更できるのは {_MAX_FILE_CHANGES_PER_REQUEST} 件までです（今回 {changes} 件）。"
            "分割アップロードには対応していません"
        )
    total_bytes = sum(len(local[path]) for path in upserts)
    if total_bytes > _MAX_FILES_REQUEST_BYTES:
        raise CliError(
            f"1 回で送れる本文の合計は {_MAX_FILES_REQUEST_BYTES} bytes までです（今回 {total_bytes} bytes）。"
            "分割アップロードには対応していません"
        )
    if total_after > _MAX_DOC_FILES:
        raise CliError(
            f"1 つの Artifact に置けるファイルは {_MAX_DOC_FILES} 件までです（更新後 {total_after} 件）"
        )


def _print_plan(
    local: dict[str, bytes],
    remote: dict[str, str | None],
    upserts: list[str],
    deletes: list[str],
) -> None:
    for path in upserts:
        mark = "~" if path in remote else "+"
        print(f"{mark} {path} ({len(local[path])} bytes)")
    for path in deletes:
        print(f"- {path}")


def _parse_role_scopes(raw: str) -> list[str]:
    roles = [r.strip() for r in raw.split(",") if r.strip()]
    if not roles or any(r not in _VALID_ROLES for r in roles):
        raise CliError(
            f"--role-scopes は {sorted(_VALID_ROLES)} をカンマ区切りで指定してください: {raw}"
        )
    return roles


def _run(args: argparse.Namespace) -> int:
    if not _ID_PATTERN.match(args.artifact_id):
        raise CliError(
            f"artifact_id は先頭英数字・以降英数字/._- の 1〜128 文字で指定してください: {args.artifact_id}"
        )
    base_url = args.base_url.rstrip("/")
    if not base_url or not args.token:
        raise CliError(
            "AGENT_HUB_API_BASE_URL と AGENT_HUB_API_TOKEN を環境変数またはオプションで指定してください。"
        )
    src = Path(args.source_dir)
    if not src.is_dir():
        raise CliError(f"ディレクトリが存在しません: {src}")

    local = _collect_local_files(src)
    artifact_url = f"{base_url}/agent/artifacts/{quote(args.artifact_id, safe='')}"

    status, body = _request_json("GET", artifact_url, args.token)
    if status == 404:
        if not args.create:
            raise CliError(
                f"Artifact '{args.artifact_id}' が見つかりません。新規作成する場合は --create を指定してください。"
            )
        if not args.title or not args.role_scopes or not args.author_agent:
            raise CliError("--create には --title・--role-scopes・--author-agent が必要です。")
        role_scopes = _parse_role_scopes(args.role_scopes)
        if not local:
            raise CliError(f".md ファイルが見つかりません: {src}")
        upserts = sorted(local)
        _check_limits(local, upserts, [], len(upserts))
        print(f"新規作成: {args.artifact_id}")
        _print_plan(local, {}, upserts, [])
        if args.dry_run:
            print("（--dry-run のため送信していません）")
            return 0
        payload: dict = {
            "id": args.artifact_id,
            "title": args.title,
            "author_agent": args.author_agent,
            "role_scopes": role_scopes,
            "artifact_kind": "doc",
            "put_files": [
                {"path": path, "body_md": local[path].decode("utf-8")} for path in upserts
            ],
        }
        if args.sensitivity:
            payload["sensitivity"] = args.sensitivity
        if args.tags:
            payload["tags"] = [t.strip() for t in args.tags.split(",") if t.strip()]
        status, result = _request_json(
            "POST", f"{base_url}/agent/artifacts", args.token, payload
        )
    elif status == 200:
        item = body.get("item") or {}
        if item.get("artifact_kind", "doc") != "doc":
            raise CliError(
                f"Artifact '{args.artifact_id}' は doc ではありません（artifact_kind: {item.get('artifact_kind')}）"
            )
        if args.create:
            print(
                "注意: Artifact は既に存在するため、--create のメタデータ指定は使わずに差分アップロードします。",
                file=sys.stderr,
            )
        remote = {f["path"]: f.get("sha256") for f in item.get("files") or []}
        upserts = [p for p in sorted(local) if remote.get(p) != _sha256(local[p])]
        remote_only = sorted(set(remote) - set(local))
        deletes = remote_only if args.prune else []
        total_after = len(set(remote) | set(local)) - len(deletes)
        if not upserts and not deletes:
            print("変更はありません。")
            if remote_only:
                print(f"サーバーにだけあるファイルが {len(remote_only)} 件あります（削除するには --prune）。")
            return 0
        _check_limits(local, upserts, deletes, total_after)
        _print_plan(local, remote, upserts, deletes)
        if remote_only and not args.prune:
            print(f"サーバーにだけあるファイル {len(remote_only)} 件は残します（削除するには --prune）。")
        if args.dry_run:
            print("（--dry-run のため送信していません）")
            return 0
        payload = {
            "expected_version": item.get("version", 1),
            "put_files": [
                {"path": path, "body_md": local[path].decode("utf-8")} for path in upserts
            ],
            "delete_files": deletes,
        }
        status, result = _request_json("PUT", artifact_url, args.token, payload)
    else:
        raise CliError(f"Artifact の取得に失敗しました（HTTP {status}）: {_error_message(body)}")

    if status == 409:
        details = (result.get("error") or {}).get("details") or {}
        hint = f"（current_version: {details['current_version']}）" if "current_version" in details else ""
        raise CliError(f"他の更新と競合しました{hint}。もう一度実行してください。")
    if not 200 <= status < 300:
        raise CliError(f"アップロードに失敗しました（HTTP {status}）: {_error_message(result)}")

    saved = result.get("item") or {}
    print(
        f"完了: {saved.get('id')} version {saved.get('version')}、ファイル {len(saved.get('files') or [])} 件"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="ローカルの Markdown ファイル群を doc Artifact へ差分アップロードします"
    )
    parser.add_argument("artifact_id", help="対象 Artifact の ID")
    parser.add_argument("source_dir", help="アップロードする .md を含むローカルディレクトリ")
    parser.add_argument("--dry-run", action="store_true", help="送る内容を表示するだけで送信しない")
    parser.add_argument(
        "--prune", action="store_true", help="手元に無いファイルをサーバーからも削除する"
    )
    parser.add_argument(
        "--create", action="store_true", help="Artifact が無ければ doc Artifact として新規作成する"
    )
    parser.add_argument("--title", help="--create 時のタイトル")
    parser.add_argument(
        "--role-scopes", help="--create 時の role_scopes（カンマ区切り。例: coding）"
    )
    parser.add_argument("--author-agent", help="--create 時の author_agent（例: antigravity）")
    parser.add_argument(
        "--sensitivity",
        choices=["public", "private_cloud"],
        help="--create 時の sensitivity（既定: private_cloud）",
    )
    parser.add_argument("--tags", help="--create 時の tags（カンマ区切り）")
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

    try:
        return _run(args)
    except CliError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
