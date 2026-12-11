#!/usr/bin/env python3
"""エージェント用 Bearer トークンと SSM 登録用 SHA-256 エントリを生成するヘルパー。

平文トークンは標準出力へ一度だけ表示し、ファイルへは書き出しません。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import sys

VALID_ROLES = {"shared", "secretary", "coding", "uncensored"}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="エージェントトークンと SSM Parameter Store 登録用 JSON を生成します"
    )
    parser.add_argument("--name", required=True, help="エージェント識別名（例: antigravity）")
    parser.add_argument(
        "--roles",
        required=True,
        help="カンマ区切りの許可ロール（例: shared,coding）",
    )
    parser.add_argument(
        "--apps",
        default="",
        help="カンマ区切りの汎用データ API 許可アプリスラッグ（例: my-tool）",
    )
    parser.add_argument(
        "--deployable-apps",
        default="",
        help="カンマ区切りの PWA バンドルデプロイ許可アプリスラッグ（例: * または my-tool,diary）",
    )
    args = parser.parse_args()

    roles = [r.strip() for r in args.roles.split(",") if r.strip()]
    invalid = [r for r in roles if r not in VALID_ROLES]
    if not roles or invalid:
        print(
            f"エラー: 不正なロールが含まれています: {invalid}（有効値: {sorted(VALID_ROLES)}）",
            file=sys.stderr,
        )
        return 1

    apps = [a.strip() for a in args.apps.split(",") if a.strip()]
    deployable_apps = [
        a.strip() for a in args.deployable_apps.split(",") if a.strip()
    ]
    token = secrets.token_urlsafe(32)
    sha256_hex = hashlib.sha256(token.encode("utf-8")).hexdigest()

    ssm_entry = {
        "name": args.name.strip(),
        "sha256": sha256_hex,
        "allowed_roles": roles,
        "allowed_apps": apps,
        "deployable_apps": deployable_apps,
    }

    print("=== 発行された平文トークン（各エージェント環境の AGENT_HUB_API_TOKEN 等に設定・Git 保存厳禁） ===")
    print(token)
    print()
    print("=== SSM Parameter Store (/agent-hub/agent-tokens) の tokens 配列へ追加する JSON ===")
    print(json.dumps(ssm_entry, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
