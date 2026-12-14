"""CloudFront Signed Cookies 用の純 Python RSA-SHA1 (PKCS#1 v1.5) 署名モジュール。

Lambda パッケージの外部依存を増やさず（標準ライブラリのみ）かつ KMS 課金を避けるため、
SSM Parameter Store の PEM 秘密鍵（PKCS#1 / PKCS#8）をパースして署名を生成する。
"""

from __future__ import annotations

import base64
import hashlib
import json

# RFC 8017 Section 9.2: SHA-1 の ASN.1 DigestInfo プレフィックス
_SHA1_DIGEST_INFO_PREFIX = bytes.fromhex("3021300906052b0e03021a05000414")
# PKCS#8 rsaEncryption OID (1.2.840.113549.1.1.1) の DER 値バイト列
_RSA_ENCRYPTION_OID_VALUE = bytes.fromhex("2a864886f70d010101")
_MIN_RSA_KEY_BITS = 2048
_CF_B64_TRANS = str.maketrans({"+": "-", "=": "_", "/": "~"})


class SigningKeyError(ValueError):
    """RSA 秘密鍵 PEM の解析に失敗した際の例外。"""


def _read_der_tlv(data: bytes, offset: int) -> tuple[int, bytes, int]:
    """DER エンコードされた 1 つの TLV (tag, value, next_offset) を読み取る。"""
    if offset >= len(data):
        raise SigningKeyError("DER データが途中で終了しました")
    tag = data[offset]
    offset += 1
    if offset >= len(data):
        raise SigningKeyError("DER 長さバイトが不足しています")

    first_len = data[offset]
    offset += 1
    if first_len < 0x80:
        length = first_len
    else:
        num_bytes = first_len & 0x7F
        if num_bytes == 0 or offset + num_bytes > len(data):
            raise SigningKeyError("DER 長さフィールドが不正です")
        length = int.from_bytes(data[offset : offset + num_bytes], "big")
        offset += num_bytes

    end = offset + length
    if end > len(data):
        raise SigningKeyError("DER 値の長さがデータ範囲外です")
    return tag, data[offset:end], end


def _read_der_int(data: bytes, offset: int) -> tuple[int, int]:
    """DER INTEGER を正の整数として読み取る。"""
    tag, value, next_offset = _read_der_tlv(data, offset)
    if tag != 0x02 or not value:
        raise SigningKeyError("DER INTEGER が期待されました")
    return int.from_bytes(value, "big"), next_offset


def _parse_pkcs1_rsa_key(der: bytes) -> tuple[int, int]:
    """PKCS#1 RSAPrivateKey DER から (modulus n, private_exponent d) を抽出する。"""
    tag, seq_body, _ = _read_der_tlv(der, 0)
    if tag != 0x30:
        raise SigningKeyError("PKCS#1 秘密鍵の SEQUENCE が見つかりません")
    _, pos = _read_der_int(seq_body, 0)  # version
    n, pos = _read_der_int(seq_body, pos)  # modulus
    _, pos = _read_der_int(seq_body, pos)  # publicExponent
    d, _ = _read_der_int(seq_body, pos)  # privateExponent
    if n <= 0 or d <= 0:
        raise SigningKeyError("RSA パラメータ (n, d) が不正です")
    return n, d


def _parse_pkcs8_rsa_key(der: bytes) -> tuple[int, int]:
    """PKCS#8 PrivateKeyInfo DER から内包する PKCS#1 RSAPrivateKey を抽出する。"""
    tag, seq_body, _ = _read_der_tlv(der, 0)
    if tag != 0x30:
        raise SigningKeyError("PKCS#8 秘密鍵の SEQUENCE が見つかりません")
    _, pos = _read_der_int(seq_body, 0)  # version
    alg_tag, alg_body, pos = _read_der_tlv(seq_body, pos)  # privateKeyAlgorithm
    if alg_tag != 0x30:
        raise SigningKeyError("PKCS#8 アルゴリズム識別子が不正です")
    oid_tag, oid_val, _ = _read_der_tlv(alg_body, 0)
    if oid_tag != 0x06 or oid_val != _RSA_ENCRYPTION_OID_VALUE:
        raise SigningKeyError("PKCS#8 秘密鍵のアルゴリズムが RSA (rsaEncryption) ではありません")
    key_tag, inner_der, _ = _read_der_tlv(seq_body, pos)  # privateKey OCTET STRING
    if key_tag != 0x04:
        raise SigningKeyError("PKCS#8 秘密鍵 OCTET STRING が見つかりません")
    return _parse_pkcs1_rsa_key(inner_der)


def parse_rsa_private_key_pem(pem_text: str) -> tuple[int, int]:
    """PEM 形式の RSA 秘密鍵（PKCS#1 / PKCS#8 両対応）から (n, d) を返す。"""
    lines = [line.strip() for line in pem_text.strip().splitlines() if line.strip()]
    if len(lines) < 3:
        raise SigningKeyError("PEM 形式の秘密鍵が不正です")

    header = lines[0]
    footer = lines[-1]
    body_b64 = "".join(lines[1:-1])
    try:
        der = base64.b64decode(body_b64, validate=True)
    except Exception as exc:
        raise SigningKeyError("PEM 本体の Base64 デコードに失敗しました") from exc

    if header == "-----BEGIN RSA PRIVATE KEY-----" and footer == "-----END RSA PRIVATE KEY-----":
        return _parse_pkcs1_rsa_key(der)
    if header == "-----BEGIN PRIVATE KEY-----" and footer == "-----END PRIVATE KEY-----":
        return _parse_pkcs8_rsa_key(der)

    raise SigningKeyError(
        "未対応の秘密鍵ヘッダーです（PKCS#1 または PKCS#8 の非暗号化 RSA 秘密鍵を指定してください）"
    )


def rsa_sha1_sign(message: bytes, n: int, d: int) -> bytes:
    """RSASSA-PKCS1-v1_5 (SHA-1) で署名バイト列を生成する。"""
    if n.bit_length() < _MIN_RSA_KEY_BITS:
        raise SigningKeyError(
            f"RSA 鍵長が短すぎます（{_MIN_RSA_KEY_BITS} bit 以上を使用してください）"
        )
    k = (n.bit_length() + 7) // 8
    digest_info = _SHA1_DIGEST_INFO_PREFIX + hashlib.sha1(message).digest()
    ps_len = k - len(digest_info) - 3
    if ps_len < 8:
        raise SigningKeyError("RSA 鍵長が短すぎます（2048 bit 以上を使用してください）")

    encoded_msg = b"\x00\x01" + (b"\xff" * ps_len) + b"\x00" + digest_info
    sig_int = pow(int.from_bytes(encoded_msg, "big"), d, n)
    return sig_int.to_bytes(k, "big")


def cloudfront_b64encode(data: bytes) -> str:
    """CloudFront Signed URL / Signed Cookie 仕様の URL-safe Base64 エンコード。"""
    return base64.b64encode(data).decode("ascii").translate(_CF_B64_TRANS)


def build_signed_cookies(
    resource_url: str,
    expires_epoch: int,
    key_pair_id: str,
    private_key_pem: str,
) -> dict[str, str]:
    """CloudFront Custom Policy 用の 3 つの Signed Cookie 値を生成して返す。"""
    policy_obj = {
        "Statement": [
            {
                "Resource": resource_url,
                "Condition": {
                    "DateLessThan": {
                        "AWS:EpochTime": int(expires_epoch),
                    }
                },
            }
        ]
    }
    policy_bytes = json.dumps(policy_obj, separators=(",", ":")).encode("utf-8")
    n, d = parse_rsa_private_key_pem(private_key_pem)
    signature = rsa_sha1_sign(policy_bytes, n, d)

    return {
        "CloudFront-Policy": cloudfront_b64encode(policy_bytes),
        "CloudFront-Signature": cloudfront_b64encode(signature),
        "CloudFront-Key-Pair-Id": key_pair_id,
    }
