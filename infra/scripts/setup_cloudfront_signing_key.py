#!/usr/bin/env python3
"""CloudFront Signed Cookies 用の RSA-2048 鍵ペアを生成し、秘密鍵を SSM へ登録するヘルパー。

秘密鍵はディスクへ恒久保存せず SSM Parameter Store（SecureString）へ直接登録し、
公開鍵 PEM のみをローカルファイル（.gitignore 対象の *.pem）へ書き出します。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_PARAM_NAME = "/agent-hub/cloudfront-signing-key"
DEFAULT_PUBLIC_KEY_OUT = "infra/.local/cloudfront-public-key.pem"


def _run_openssl(args: list[str], stdin_bytes: bytes | None = None) -> bytes:
    try:
        res = subprocess.run(
            ["openssl", *args],
            input=stdin_bytes,
            check=True,
            capture_output=True,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(
            "openssl コマンドが見つかりません。OpenSSL をインストールしてから再実行してください。"
        ) from exc
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"openssl 実行に失敗しました: {stderr}") from exc
    return res.stdout


def main() -> int:
    parser = argparse.ArgumentParser(
        description="CloudFront Signed Cookies 用 RSA-2048 鍵ペアを生成し、秘密鍵を SSM SecureString へ登録します"
    )
    parser.add_argument(
        "--param-name",
        default=DEFAULT_PARAM_NAME,
        help=f"秘密鍵を保存する SSM パラメータ名（既定: {DEFAULT_PARAM_NAME}）",
    )
    parser.add_argument(
        "--public-key-out",
        default=DEFAULT_PUBLIC_KEY_OUT,
        help=f"公開鍵 PEM の保存先パス（既定: {DEFAULT_PUBLIC_KEY_OUT}）",
    )
    parser.add_argument(
        "--region",
        default=os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "ap-northeast-1",
        help="AWS リージョン（既定: ap-northeast-1）",
    )
    parser.add_argument(
        "--profile",
        default=None,
        help="AWS CLI プロファイル名（任意）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="SSM への登録を行わず、鍵生成と公開鍵書き出しのみ確認する",
    )
    args = parser.parse_args()

    try:
        private_pem_bytes = _run_openssl(
            ["genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048"]
        )
        public_pem_bytes = _run_openssl(["rsa", "-pubout"], stdin_bytes=private_pem_bytes)
    except RuntimeError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 1

    pub_path = Path(args.public_key_out).resolve()
    pub_path.parent.mkdir(parents=True, exist_ok=True)
    pub_path.write_bytes(public_pem_bytes)

    if args.dry_run:
        print("[dry-run] 秘密鍵の SSM 登録はスキップしました。")
    else:
        # 秘密鍵をプロセス引数 (--value) へ露出させないよう、0600 の一時 JSON ファイル経由で渡す
        payload = {
            "Name": args.param_name,
            "Type": "SecureString",
            "Value": private_pem_bytes.decode("utf-8"),
            "Overwrite": True,
        }
        try:
            with tempfile.TemporaryDirectory() as tmp_dir:
                json_path = Path(tmp_dir) / "put-parameter.json"
                fd = os.open(json_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fp:
                    json.dump(payload, fp, ensure_ascii=False)

                aws_cmd = [
                    "aws",
                    "ssm",
                    "put-parameter",
                    "--cli-input-json",
                    f"file://{json_path}",
                    "--region",
                    args.region,
                ]
                if args.profile:
                    aws_cmd.extend(["--profile", args.profile])

                subprocess.run(aws_cmd, check=True, capture_output=True, text=True)
        except FileNotFoundError:
            print("エラー: aws CLI が見つかりません。", file=sys.stderr)
            return 1
        except subprocess.CalledProcessError as exc:
            print(f"エラー: SSM 登録に失敗しました: {exc.stderr.strip()}", file=sys.stderr)
            return 1

        print(f"秘密鍵を SSM Parameter Store ({args.param_name}, region={args.region}) へ登録しました。")

    print(f"公開鍵 PEM を保存しました: {pub_path}")
    print()
    print("=== 次のステップ: CDK デプロイ ===")
    print(f"cd infra && npx cdk deploy -c cloudfrontPublicKeyPath={pub_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
