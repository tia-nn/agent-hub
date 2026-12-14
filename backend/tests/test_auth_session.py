"""CloudFront Signed Cookies 署名および /web/auth/session API の単体テスト。"""

from __future__ import annotations

import base64
import json
import subprocess
import tempfile
from pathlib import Path

import pytest

from app import lambda_handler
from common.cloudfront_signer import (
    SigningKeyError,
    build_signed_cookies,
    parse_rsa_private_key_pem,
)
from fakes import InMemoryDynamoDBClient, InMemorySSMClient, make_agent_event, make_web_event
from handlers import auth_session

_CF_B64_REV = str.maketrans({"-": "+", "_": "=", "~": "/"})


def _generate_rsa_keypair(tmp_path: Path, pkcs1: bool = False) -> tuple[str, Path]:
    """OpenSSL でテスト用の RSA-2048 鍵ペアを生成し (private_pem, public_pem_path) を返す。"""
    priv_path = tmp_path / ("rsa_pkcs1.pem" if pkcs1 else "rsa_pkcs8.pem")
    pub_path = tmp_path / ("rsa_pkcs1_pub.pem" if pkcs1 else "rsa_pkcs8_pub.pem")
    if pkcs1:
        subprocess.run(
            ["openssl", "genrsa", "-traditional", "-out", str(priv_path), "2048"],
            check=True,
            capture_output=True,
        )
    else:
        subprocess.run(
            ["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", str(priv_path)],
            check=True,
            capture_output=True,
        )
    subprocess.run(
        ["openssl", "rsa", "-in", str(priv_path), "-pubout", "-out", str(pub_path)],
        check=True,
        capture_output=True,
    )
    return priv_path.read_text(encoding="utf-8"), pub_path


def _verify_signature_with_openssl(
    tmp_path: Path,
    pub_path: Path,
    policy_b64: str,
    signature_b64: str,
) -> bytes:
    """CloudFront 独自 Base64 形式の Policy / Signature を OpenSSL で検証する。"""
    policy_bytes = base64.b64decode(policy_b64.translate(_CF_B64_REV))
    sig_bytes = base64.b64decode(signature_b64.translate(_CF_B64_REV))

    policy_file = tmp_path / "policy.json"
    sig_file = tmp_path / "policy.sig"
    policy_file.write_bytes(policy_bytes)
    sig_file.write_bytes(sig_bytes)

    res = subprocess.run(
        [
            "openssl",
            "dgst",
            "-sha1",
            "-verify",
            str(pub_path),
            "-signature",
            str(sig_file),
            str(policy_file),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"OpenSSL 検証失敗: {res.stdout} {res.stderr}"
    return policy_bytes


@pytest.mark.parametrize("pkcs1", [False, True])
def test_build_signed_cookies_verified_by_openssl(tmp_path: Path, pkcs1: bool) -> None:
    """PKCS#8 / PKCS#1 双方の秘密鍵で生成した Signed Cookies が OpenSSL で検証成功すること。"""
    private_pem, pub_path = _generate_rsa_keypair(tmp_path, pkcs1=pkcs1)

    cookies = build_signed_cookies(
        resource_url="https://d111111abcdef8.cloudfront.net/apps/*",
        expires_epoch=1800000000,
        key_pair_id="K2JCJMDEHXQW5F",
        private_key_pem=private_pem,
    )

    assert set(cookies.keys()) == {
        "CloudFront-Policy",
        "CloudFront-Signature",
        "CloudFront-Key-Pair-Id",
    }
    assert cookies["CloudFront-Key-Pair-Id"] == "K2JCJMDEHXQW5F"

    policy_bytes = _verify_signature_with_openssl(
        tmp_path,
        pub_path,
        cookies["CloudFront-Policy"],
        cookies["CloudFront-Signature"],
    )
    policy = json.loads(policy_bytes.decode("utf-8"))
    assert policy == {
        "Statement": [
            {
                "Resource": "https://d111111abcdef8.cloudfront.net/apps/*",
                "Condition": {"DateLessThan": {"AWS:EpochTime": 1800000000}},
            }
        ]
    }


def test_parse_invalid_pem_raises_signing_key_error() -> None:
    with pytest.raises(SigningKeyError):
        parse_rsa_private_key_pem("not-a-valid-pem")


def test_short_rsa_key_is_rejected(tmp_path: Path) -> None:
    """2048 bit 未満の RSA 鍵は SigningKeyError で拒否されること。"""
    priv_path = tmp_path / "rsa_1024.pem"
    subprocess.run(
        ["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:1024", "-out", str(priv_path)],
        check=True,
        capture_output=True,
    )
    with pytest.raises(SigningKeyError, match="2048"):
        build_signed_cookies(
            resource_url="https://d111111abcdef8.cloudfront.net/apps/*",
            expires_epoch=1800000000,
            key_pair_id="K2JCJMDEHXQW5F",
            private_key_pem=priv_path.read_text(encoding="utf-8"),
        )


def test_non_rsa_pkcs8_key_is_rejected(tmp_path: Path) -> None:
    """RSA 以外の PKCS#8 秘密鍵（EC 等）は SigningKeyError で拒否されること。"""
    priv_path = tmp_path / "ec_pkcs8.pem"
    subprocess.run(
        ["openssl", "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", str(priv_path)],
        check=True,
        capture_output=True,
    )
    with pytest.raises(SigningKeyError, match="RSA"):
        parse_rsa_private_key_pem(priv_path.read_text(encoding="utf-8"))


def test_post_and_delete_web_auth_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /web/auth/session で Signed Cookies が発行され、DELETE で即時失効されること。"""
    auth_session.clear_signing_key_cache()
    private_pem, pub_path = _generate_rsa_keypair(tmp_path, pkcs1=False)
    ssm = InMemorySSMClient(
        {"/agent-hub/cloudfront-signing-key": private_pem}
    )
    ddb = InMemoryDynamoDBClient()

    monkeypatch.setenv("CLOUDFRONT_DOMAIN", "d111111abcdef8.cloudfront.net")
    monkeypatch.setenv("CLOUDFRONT_KEY_PAIR_ID", "K2JCJMDEHXQW5F")
    monkeypatch.setenv("CLOUDFRONT_SIGNING_KEY_PARAM_NAME", "/agent-hub/cloudfront-signing-key")
    monkeypatch.setenv("CLOUDFRONT_COOKIE_TTL_SECONDS", "3600")

    res = lambda_handler(
        make_web_event("POST", "/web/auth/session"),
        None,
        ddb_client=ddb,
        ssm_client=ssm,
        now_fn=lambda: 1700000000,
    )
    assert res["statusCode"] == 200
    assert res["headers"]["Cache-Control"] == "no-store"
    body = json.loads(res["body"])
    assert body["authenticated"] is True
    assert body["max_age_seconds"] == 3600

    cookies = res.get("cookies") or []
    assert len(cookies) == 3
    parsed_cookies: dict[str, str] = {}
    for raw_cookie in cookies:
        assert "Path=/apps/" in raw_cookie
        assert "Secure" in raw_cookie
        assert "HttpOnly" in raw_cookie
        assert "SameSite=Lax" in raw_cookie
        assert "Max-Age=3600" in raw_cookie
        name, value = raw_cookie.split(";", 1)[0].split("=", 1)
        parsed_cookies[name] = value

    _verify_signature_with_openssl(
        tmp_path,
        pub_path,
        parsed_cookies["CloudFront-Policy"],
        parsed_cookies["CloudFront-Signature"],
    )

    del_res = lambda_handler(
        make_web_event("DELETE", "/web/auth/session"),
        None,
        ddb_client=ddb,
        ssm_client=ssm,
    )
    assert del_res["statusCode"] == 200
    del_cookies = del_res.get("cookies") or []
    assert len(del_cookies) == 3
    for raw_cookie in del_cookies:
        assert "Path=/apps/" in raw_cookie
        assert "Max-Age=0" in raw_cookie


def test_web_auth_session_returns_503_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CloudFront 署名設定が未構成の環境では 503 を返すこと。"""
    auth_session.clear_signing_key_cache()
    monkeypatch.delenv("CLOUDFRONT_DOMAIN", raising=False)
    monkeypatch.delenv("CLOUDFRONT_KEY_PAIR_ID", raising=False)

    res = lambda_handler(
        make_web_event("POST", "/web/auth/session"),
        None,
        ddb_client=InMemoryDynamoDBClient(),
        ssm_client=InMemorySSMClient({}),
    )
    assert res["statusCode"] == 503
    assert json.loads(res["body"])["error"]["code"] == "CLOUDFRONT_AUTH_DISABLED"


def test_agent_channel_cannot_call_auth_session() -> None:
    """エージェントチャネルから /agent/auth/session へはアクセスできないこと。"""
    res = lambda_handler(
        make_agent_event("POST", "/agent/auth/session"),
        None,
        ddb_client=InMemoryDynamoDBClient(),
        ssm_client=InMemorySSMClient({}),
    )
    assert res["statusCode"] == 404
