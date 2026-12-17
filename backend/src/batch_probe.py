"""EventBridge Scheduler / 手動起動対応の汎用 HTTP プローブ Lambda ハンドラー。

標準ライブラリのみで動作し、DynamoDB への結果保存が有効な場合のみ boto3 を遅延インポートする。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait as wait_futures
from datetime import datetime, timezone
import html
import ipaddress
import json
import math
import os
import re
import socket
import threading
import time
from typing import Any, Callable, Sequence
import urllib.error
import urllib.parse
import urllib.request
import uuid

DEFAULT_JOB_ID = "probe"
DEFAULT_USER_AGENT = "agent-hub-batch-probe/0.1"
DEFAULT_TIMEOUT_SECONDS = 10.0
MIN_TIMEOUT_SECONDS = 1.0
MAX_TIMEOUT_SECONDS = 30.0
LAMBDA_RESERVE_SECONDS = 15.0
MAX_TARGETS = 50
MAX_CONCURRENCY = 8
MAX_READ_BYTES = 256 * 1024
_READ_CHUNK_SIZE = 16 * 1024
MAX_REDIRECTS = 5
MAX_URL_LENGTH = 4096
MAX_TITLE_LENGTH = 120
MAX_USER_AGENT_LENGTH = 256
MAX_ERROR_LENGTH = 200
MAX_NAME_LENGTH = 120
MAX_DDB_RECORD_BYTES = 350 * 1024
RUN_RESULT_TTL_SECONDS = 90 * 24 * 60 * 60
RESERVED_APP_SLUGS = frozenset({"hub"})

ALL_CLASSIFICATIONS = (
    "ok",
    "http_error",
    "blocked_suspected",
    "timeout",
    "network_error",
    "invalid_target",
)

BLOCKED_HTTP_STATUSES = frozenset({403, 429, 503})
REDIRECT_HTTP_STATUSES = frozenset({301, 302, 303, 307, 308})

# 制御文字（改行・NUL 等）および印字可能 ASCII の検出パターン
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_PRINTABLE_ASCII_RE = re.compile(r"^[\x20-\x7e]+$")
_NUMERIC_LABEL_RE = re.compile(r"^(?:0x[0-9a-f]+|[0-9]+)$")
_JOB_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_TITLE_RE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_SCRIPT_STYLE_RE = re.compile(
    r"<(script|style|noscript)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL
)
_UNCLOSED_SCRIPT_STYLE_RE = re.compile(
    r"<(script|style|noscript)(?=[\s>/]|$).*$", re.IGNORECASE | re.DOTALL
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")

# 本文（可視テキスト）・タイトルに含まれるブロック／ボット検知疑いキーワード
_BLOCK_TEXT_KEYWORDS = (
    "captcha",
    "cloudflare",
    "akamai",
    "access denied",
    "verify you are human",
    "attention required",
    "bot detection",
    "just a moment",
    "checking your browser",
    "cf-browser-verification",
)

# レスポンスヘッダー値に含まれるブロック／チャレンジ系キーワード
_BLOCK_HEADER_NAMES = frozenset({"cf-mitigated", "x-datadome"})
# 偽陽性を避けるため、値キーワード判定の対象外とするヘッダー
_IGNORED_BLOCK_KEYWORD_HEADERS = frozenset(
    {
        "content-security-policy",
        "content-security-policy-report-only",
        "permissions-policy",
        "link",
        "set-cookie",
    }
)
_BLOCK_HEADER_VALUE_KEYWORDS = (
    "captcha",
    "access denied",
    "verify you are human",
    "attention required",
    "bot detection",
    "challenge",
)

_FORBIDDEN_HOST_SUFFIXES = (".localhost", ".local", ".internal")

ResolverFn = Callable[[str], Sequence[str]]


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """リダイレクトを自動追随せずレスポンスをそのまま返すハンドラー。"""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        return None


def _build_default_opener() -> urllib.request.OpenerDirector:
    """プロキシ環境変数の自動参照とリダイレクト自動追随を抑止した既定の urllib Opener を構築する。"""
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _NoRedirectHandler(),
    )


def _default_resolver(hostname: str) -> list[str]:
    """ホスト名を DNS 解決し、重複を除いた IP アドレス文字列一覧を返す。"""
    infos = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    ips: list[str] = []
    seen: set[str] = set()
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        ip_str = str(sockaddr[0])
        if ip_str not in seen:
            seen.add(ip_str)
            ips.append(ip_str)
    return ips


def _utc_iso(epoch: float) -> str:
    """UNIX エポック秒を UTC ISO 8601 形式（YYYY-MM-DDTHH:MM:SSZ）へ変換する。"""
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _truncate(text: str, limit: int) -> str:
    """文字列を空白圧縮しつつ最大文字数に切り詰める。"""
    cleaned = _WHITESPACE_RE.sub(" ", text).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit]


def _is_public_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """指定された IP アドレスが公開（グローバル）IP のみであるかを判定する。"""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return _is_public_ip(ip_obj.ipv4_mapped)
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    ):
        return False
    return bool(ip_obj.is_global)


class _UrlValidationError(Exception):
    """URL 構文または SSRF 制約違反を表す内部例外。"""


class _DnsResolutionError(Exception):
    """ホスト名の DNS 解決失敗を表す内部例外。"""


def validate_target_url(url: str, resolver: ResolverFn | None = None) -> str:
    """URL の構文と SSRF 制約を検証し、正規化済みホスト名を返す。

    Raises:
        _UrlValidationError: スキーム・ポート・userinfo・禁止ホスト・非公開 IP 等の違反時。
        _DnsResolutionError: DNS 解決自体に失敗した場合。
    """
    if not isinstance(url, str) or not url.strip():
        raise _UrlValidationError("URL が空です")
    if len(url) > MAX_URL_LENGTH:
        raise _UrlValidationError(
            f"URL の長さが上限（{MAX_URL_LENGTH} 文字）を超えています"
        )
    if _CONTROL_CHAR_RE.search(url) or any(ch.isspace() for ch in url):
        raise _UrlValidationError("URL に制御文字または空白を含めることはできません")

    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError as exc:
        raise _UrlValidationError(f"URL 構文が不正です: {exc}") from exc

    if parsed.scheme.lower() != "https":
        raise _UrlValidationError("https スキームのみ許可されています")

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise _UrlValidationError("URL に userinfo は指定できません")

    try:
        port = parsed.port
    except ValueError as exc:
        raise _UrlValidationError(f"ポート指定が不正です: {exc}") from exc

    if port is not None and port != 443:
        raise _UrlValidationError("ポートは未指定または 443 のみ許可されています")

    raw_host = parsed.hostname
    if not raw_host:
        raise _UrlValidationError("ホスト名が指定されていません")

    hostname = raw_host.lower().rstrip(".")
    if not hostname:
        raise _UrlValidationError("ホスト名が不正です")

    if hostname == "localhost" or any(
        hostname.endswith(suffix) for suffix in _FORBIDDEN_HOST_SUFFIXES
    ):
        raise _UrlValidationError(f"禁止されたホスト名です: {hostname}")

    # IP リテラルの場合は直接公開 IP かどうかを検証する
    try:
        ip_literal = ipaddress.ip_address(hostname)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        if not _is_public_ip(ip_literal):
            raise _UrlValidationError(f"非公開 IP アドレスは許可されていません: {hostname}")
        return hostname

    # 10進単一数値・8進数・16進数・省略IPv4（例: 2130706433 / 0177.0.0.1 / 127.1）を明示拒否する
    labels = hostname.split(".")
    if labels and all(_NUMERIC_LABEL_RE.match(label) for label in labels):
        raise _UrlValidationError(
            f"非標準の数値形式ホスト名は許可されていません: {hostname}"
        )

    # ホスト名の場合は DNS 解決し、解決先すべてが公開 IP であることを検証する
    resolve_fn = resolver or _default_resolver
    try:
        resolved_ips = list(resolve_fn(hostname))
    except Exception as exc:
        raise _DnsResolutionError(f"DNS 解決に失敗しました: {exc}") from exc

    if not resolved_ips:
        raise _DnsResolutionError("DNS 解決結果が空でした")

    for ip_str in resolved_ips:
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError as exc:
            raise _UrlValidationError(f"不正な解決先 IP です: {ip_str}") from exc
        if not _is_public_ip(ip_obj):
            raise _UrlValidationError(
                f"非公開 IP に解決されたため拒否しました: {hostname}"
            )

    return hostname


def _decode_body(raw_bytes: bytes, content_type: str | None) -> str:
    """レスポンスバイト列をテキストへ安全にデコードする。"""
    if not raw_bytes:
        return ""
    charset = "utf-8"
    if content_type:
        match = re.search(r"charset=([^\s;]+)", content_type, re.IGNORECASE)
        if match:
            charset = match.group(1).strip("\"'")
    try:
        return raw_bytes.decode(charset, errors="replace")
    except LookupError:
        return raw_bytes.decode("utf-8", errors="replace")


def extract_title(html_text: str) -> str | None:
    """HTML 本文から title を抽出し、エスケープ解除・空白圧縮・120文字制限を適用する。"""
    if not html_text:
        return None
    match = _TITLE_RE.search(html_text)
    if not match:
        return None
    unescaped = html.unescape(match.group(1))
    cleaned = _truncate(unescaped, MAX_TITLE_LENGTH)
    return cleaned or None


def _extract_visible_text(html_text: str) -> str:
    """HTML タグや script/style ブロック（末尾の未閉タグ含む）を除いた可視テキストを返す。"""
    if not html_text:
        return ""
    without_scripts = _SCRIPT_STYLE_RE.sub(" ", html_text)
    without_unclosed = _UNCLOSED_SCRIPT_STYLE_RE.sub(" ", without_scripts)
    without_tags = _HTML_TAG_RE.sub(" ", without_unclosed)
    return _WHITESPACE_RE.sub(" ", html.unescape(without_tags)).strip()


def _detect_blocked_headers(headers: dict[str, str]) -> str | None:
    """レスポンスヘッダーからブロック・チャレンジ疑いのシグナルを検出する。"""
    for key, value in headers.items():
        lower_key = key.lower()
        lower_val = value.lower()
        if lower_key in _BLOCK_HEADER_NAMES and lower_val.strip():
            return f"header:{lower_key}"
        if lower_key == "x-amzn-waf-action" and lower_val.strip() in {
            "captcha",
            "challenge",
            "block",
        }:
            return f"header:{lower_key}"
        if lower_key in _IGNORED_BLOCK_KEYWORD_HEADERS:
            continue
        for kw in _BLOCK_HEADER_VALUE_KEYWORDS:
            if kw in lower_val:
                return f"header:{lower_key}"
    return None


def classify_http_response(
    status_code: int,
    headers: dict[str, str],
    body_text: str,
    title: str | None,
) -> tuple[str, str | None]:
    """HTTP ステータス・ヘッダー・本文・タイトルから応答分類と補足理由を返す。"""
    if status_code in BLOCKED_HTTP_STATUSES:
        return "blocked_suspected", f"HTTP {status_code}"

    header_hit = _detect_blocked_headers(headers)
    if header_hit is not None:
        return "blocked_suspected", header_hit

    haystack_parts = []
    if title:
        haystack_parts.append(title.lower())
    visible_text = _extract_visible_text(body_text)
    if visible_text:
        haystack_parts.append(visible_text.lower())
    haystack = " ".join(haystack_parts)

    for kw in _BLOCK_TEXT_KEYWORDS:
        if kw in haystack:
            return "blocked_suspected", f"keyword:{kw}"

    if 200 <= status_code < 400:
        return "ok", None
    return "http_error", f"HTTP {status_code}"


def _headers_to_dict(raw_headers: Any) -> dict[str, str]:
    """urllib のヘッダーオブジェクトを小文字キーの dict に変換する。"""
    if raw_headers is None:
        return {}
    if isinstance(raw_headers, dict):
        return {str(k).lower(): str(v) for k, v in raw_headers.items()}
    if hasattr(raw_headers, "items"):
        return {str(k).lower(): str(v) for k, v in raw_headers.items()}
    return {}


def _is_timeout_error(exc: BaseException) -> bool:
    """例外がタイムアウト起因かを判定する。"""
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return True
        if isinstance(reason, str) and "timed out" in reason.lower():
            return True
    return "timed out" in str(exc).lower()


def _try_set_stream_timeout(stream: Any, timeout_seconds: float) -> None:
    """下位ソケットが取得できる場合のみ読み取りタイムアウトを更新する（ベストエフォート）。"""
    if timeout_seconds <= 0:
        return
    try:
        fp = getattr(stream, "fp", None)
        raw = getattr(fp, "raw", None)
        sock = getattr(raw, "_sock", None)
        if sock is None:
            sock = getattr(stream, "_sock", None)
        if sock is not None and hasattr(sock, "settimeout"):
            sock.settimeout(timeout_seconds)
    except Exception:
        pass


def _read_with_deadline(
    stream: Any,
    max_bytes: int,
    deadline: float | None,
    monotonic_fn: Callable[[], float],
) -> bytes:
    """期限と最大バイト数を監視しながらレスポンス本文をチャンク読み取りする。"""
    if not hasattr(stream, "read"):
        return b""
    chunks: list[bytes] = []
    read_total = 0
    while read_total < max_bytes:
        if deadline is not None:
            remaining = deadline - monotonic_fn()
            if remaining <= 0:
                raise TimeoutError("timed out while reading response body")
            _try_set_stream_timeout(stream, remaining)
        to_read = min(_READ_CHUNK_SIZE, max_bytes - read_total)
        chunk = stream.read(to_read)
        if not chunk:
            break
        chunks.append(chunk)
        read_total += len(chunk)
        if deadline is not None and monotonic_fn() > deadline:
            raise TimeoutError("timed out while reading response body")
    return b"".join(chunks)


def _perform_single_hop(
    url: str,
    user_agent: str,
    timeout_seconds: float,
    opener: Any,
    *,
    deadline: float | None = None,
    monotonic_fn: Callable[[], float] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """1 ホップ分の HTTPS GET を実行し、(status, headers, raw_body) を返す。"""
    mono = monotonic_fn or time.monotonic
    hop_timeout = timeout_seconds
    if deadline is not None:
        hop_timeout = deadline - mono()
        if hop_timeout <= 0:
            raise TimeoutError("timed out before sending request")

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept-Encoding": "identity",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
        method="GET",
    )
    try:
        resp = opener.open(req, timeout=hop_timeout)
    except urllib.error.HTTPError as http_err:
        try:
            raw_bytes = _read_with_deadline(http_err, MAX_READ_BYTES, deadline, mono)
            headers = _headers_to_dict(getattr(http_err, "headers", None))
            status = int(http_err.code)
            return status, headers, raw_bytes or b""
        finally:
            try:
                http_err.close()
            except Exception:
                pass

    try:
        raw_bytes = _read_with_deadline(resp, MAX_READ_BYTES, deadline, mono)
        headers = _headers_to_dict(getattr(resp, "headers", None))
        status = int(getattr(resp, "status", getattr(resp, "code", 200)))
        return status, headers, raw_bytes or b""
    finally:
        try:
            resp.close()
        except Exception:
            pass


def _safe_target_meta(index: int, raw_target: Any) -> tuple[str, str]:
    """未完了・タイムアウト結果用に、制御文字を除いた安全な (name, url) を抽出する。"""
    fallback_name = f"target-{index + 1}"
    if not isinstance(raw_target, dict):
        return fallback_name, ""
    raw_name = raw_target.get("name")
    if isinstance(raw_name, str) and raw_name.strip():
        sanitized = _CONTROL_CHAR_RE.sub("", raw_name)
        name = _truncate(sanitized, MAX_NAME_LENGTH) or fallback_name
    else:
        name = fallback_name
    raw_url = raw_target.get("url")
    url = raw_url.strip()[:MAX_URL_LENGTH] if isinstance(raw_url, str) else ""
    return name, url


def _build_budget_timeout_result(
    index: int,
    raw_target: Any,
    elapsed_ms: int,
    *,
    reason: str = "全体タイムアウト（実行バジェット）を超過しました",
) -> dict[str, Any]:
    """全体バジェット切れで未実行・未完了となったターゲットの部分結果を生成する。"""
    name, url = _safe_target_meta(index, raw_target)
    return {
        "name": name,
        "url": url,
        "classification": "timeout",
        "final_url": url,
        "elapsed_ms": max(0, elapsed_ms),
        "bytes_read": 0,
        "error": _truncate(reason, MAX_ERROR_LENGTH),
    }


def _probe_single_target(
    index: int,
    raw_target: Any,
    user_agent: str,
    timeout_seconds: float,
    opener: Any,
    resolver: ResolverFn | None,
    host_semaphores: dict[str, threading.Semaphore],
    semaphore_lock: threading.Lock,
    overall_deadline: float | None = None,
    monotonic_fn: Callable[[], float] | None = None,
) -> dict[str, Any]:
    """単一ターゲットを検証・取得・分類して結果辞書を返す。"""
    mono = monotonic_fn or time.monotonic
    start_mono = mono()

    if overall_deadline is not None and mono() >= overall_deadline:
        return _build_budget_timeout_result(
            index,
            raw_target,
            int((mono() - start_mono) * 1000),
            reason="全体タイムアウト（実行バジェット）を超過したためスキップしました",
        )

    if not isinstance(raw_target, dict):
        return {
            "name": f"target-{index + 1}",
            "url": "",
            "classification": "invalid_target",
            "final_url": "",
            "elapsed_ms": int((mono() - start_mono) * 1000),
            "bytes_read": 0,
            "error": "target はオブジェクトで指定してください",
        }

    raw_name = raw_target.get("name")
    if isinstance(raw_name, str) and raw_name.strip():
        if _CONTROL_CHAR_RE.search(raw_name):
            raw_url_val = raw_target.get("url")
            safe_url = (
                raw_url_val.strip()[:MAX_URL_LENGTH]
                if isinstance(raw_url_val, str)
                else ""
            )
            return {
                "name": f"target-{index + 1}",
                "url": safe_url,
                "classification": "invalid_target",
                "final_url": "",
                "elapsed_ms": int((mono() - start_mono) * 1000),
                "bytes_read": 0,
                "error": "target.name に制御文字を含めることはできません",
            }
        name = _truncate(raw_name, MAX_NAME_LENGTH)
    elif raw_name is None:
        name = f"target-{index + 1}"
    else:
        return {
            "name": f"target-{index + 1}",
            "url": (
                raw_target.get("url", "").strip()[:MAX_URL_LENGTH]
                if isinstance(raw_target.get("url"), str)
                else ""
            ),
            "classification": "invalid_target",
            "final_url": "",
            "elapsed_ms": int((mono() - start_mono) * 1000),
            "bytes_read": 0,
            "error": "target.name は文字列で指定してください",
        }

    raw_url = raw_target.get("url")
    if not isinstance(raw_url, str) or not raw_url.strip():
        return {
            "name": name,
            "url": "",
            "classification": "invalid_target",
            "final_url": "",
            "elapsed_ms": int((mono() - start_mono) * 1000),
            "bytes_read": 0,
            "error": "target.url は空でない文字列で指定してください",
        }

    initial_url = raw_url.strip()
    display_initial_url = initial_url[:MAX_URL_LENGTH]
    current_url = initial_url
    # リダイレクトを含む対象全体の累積読み取りバイト数
    total_bytes_read = 0
    redirects_followed = 0
    target_deadline = start_mono + timeout_seconds
    effective_deadline = (
        target_deadline
        if overall_deadline is None
        else min(target_deadline, overall_deadline)
    )

    def _timeout_result(cur_url: str) -> dict[str, Any]:
        budget_expired = (
            overall_deadline is not None and mono() >= overall_deadline
        )
        msg = (
            "全体タイムアウト（実行バジェット）を超過しました"
            if budget_expired
            else "ターゲットの総タイムアウト期限を超過しました"
        )
        return {
            "name": name,
            "url": display_initial_url,
            "classification": "timeout",
            "final_url": cur_url[:MAX_URL_LENGTH],
            "elapsed_ms": int((mono() - start_mono) * 1000),
            "bytes_read": total_bytes_read,
            "error": msg,
        }

    while True:
        if effective_deadline - mono() <= 0:
            return _timeout_result(current_url)

        try:
            hostname = validate_target_url(current_url, resolver=resolver)
        except _UrlValidationError as exc:
            return {
                "name": name,
                "url": display_initial_url,
                "classification": "invalid_target",
                "final_url": current_url[:MAX_URL_LENGTH],
                "elapsed_ms": int((mono() - start_mono) * 1000),
                "bytes_read": total_bytes_read,
                "error": _truncate(str(exc), MAX_ERROR_LENGTH),
            }
        except _DnsResolutionError as exc:
            return {
                "name": name,
                "url": display_initial_url,
                "classification": "network_error",
                "final_url": current_url[:MAX_URL_LENGTH],
                "elapsed_ms": int((mono() - start_mono) * 1000),
                "bytes_read": total_bytes_read,
                "error": _truncate(str(exc), MAX_ERROR_LENGTH),
            }

        remaining = effective_deadline - mono()
        if remaining <= 0:
            return _timeout_result(current_url)

        with semaphore_lock:
            sem = host_semaphores.get(hostname)
            if sem is None:
                sem = threading.Semaphore(1)
                host_semaphores[hostname] = sem

        acquired = sem.acquire(timeout=remaining)
        if not acquired:
            return _timeout_result(current_url)

        try:
            remaining = effective_deadline - mono()
            if remaining <= 0:
                return _timeout_result(current_url)
            status_code, headers, raw_bytes = _perform_single_hop(
                current_url,
                user_agent,
                remaining,
                opener,
                deadline=effective_deadline,
                monotonic_fn=mono,
            )
        except Exception as exc:
            classification = "timeout" if _is_timeout_error(exc) else "network_error"
            return {
                "name": name,
                "url": display_initial_url,
                "classification": classification,
                "final_url": current_url[:MAX_URL_LENGTH],
                "elapsed_ms": int((mono() - start_mono) * 1000),
                "bytes_read": total_bytes_read,
                "error": _truncate(f"{type(exc).__name__}: {exc}", MAX_ERROR_LENGTH),
            }
        finally:
            sem.release()

        total_bytes_read += len(raw_bytes)
        location = headers.get("location")
        if status_code in REDIRECT_HTTP_STATUSES and location:
            if redirects_followed >= MAX_REDIRECTS:
                return {
                    "name": name,
                    "url": display_initial_url,
                    "classification": "network_error",
                    "http_status": status_code,
                    "final_url": current_url[:MAX_URL_LENGTH],
                    "elapsed_ms": int((mono() - start_mono) * 1000),
                    "bytes_read": total_bytes_read,
                    "error": f"リダイレクト回数が上限（{MAX_REDIRECTS}回）を超えました",
                }
            redirects_followed += 1
            current_url = urllib.parse.urljoin(current_url, location.strip())
            continue

        body_text = _decode_body(raw_bytes, headers.get("content-type"))
        title = extract_title(body_text)
        classification, reason = classify_http_response(
            status_code, headers, body_text, title
        )

        result: dict[str, Any] = {
            "name": name,
            "url": display_initial_url,
            "classification": classification,
            "http_status": status_code,
            "final_url": current_url[:MAX_URL_LENGTH],
            "elapsed_ms": int((mono() - start_mono) * 1000),
            "bytes_read": total_bytes_read,
        }
        if title:
            result["title"] = title
        if reason and classification != "ok":
            result["error"] = _truncate(reason, MAX_ERROR_LENGTH)
        return result


def build_summary(results: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """プローブ結果配列から分類別件数・ok率・HTTP応答率を集計する。"""
    counts = {cls: 0 for cls in ALL_CLASSIFICATIONS}
    for item in results:
        cls = item.get("classification")
        if cls in counts:
            counts[cls] += 1

    total = len(results)
    if total == 0:
        return {
            "total": 0,
            "counts": counts,
            "ok_rate": 0.0,
            "http_response_rate": 0.0,
        }

    http_responses = (
        counts["ok"] + counts["http_error"] + counts["blocked_suspected"]
    )
    return {
        "total": total,
        "counts": counts,
        "ok_rate": round(counts["ok"] / total, 4),
        "http_response_rate": round(http_responses / total, 4),
    }


def _validate_and_parse_event(
    event: Any,
) -> tuple[str | None, str, list[Any] | None, str, float]:
    """入力イベントを検証し、(error, job_id, targets, user_agent, timeout) を返す。

    job_id は省略/None の場合 DEFAULT_JOB_ID ("probe") とし、不正文字列は invalid_event とする。
    """
    if not isinstance(event, dict):
        return (
            "イベント入力は JSON オブジェクトで指定してください",
            DEFAULT_JOB_ID,
            None,
            DEFAULT_USER_AGENT,
            DEFAULT_TIMEOUT_SECONDS,
        )

    raw_job_id = event.get("job_id")
    if raw_job_id is None:
        job_id = DEFAULT_JOB_ID
    elif not isinstance(raw_job_id, str) or not _JOB_ID_RE.match(raw_job_id):
        return (
            "job_id は英数字と ._- のみ 1〜64 文字で指定してください",
            DEFAULT_JOB_ID,
            None,
            DEFAULT_USER_AGENT,
            DEFAULT_TIMEOUT_SECONDS,
        )
    else:
        job_id = raw_job_id

    raw_ua = event.get("user_agent")
    if raw_ua is None:
        user_agent = DEFAULT_USER_AGENT
    elif (
        not isinstance(raw_ua, str)
        or not raw_ua.strip()
        or len(raw_ua) > MAX_USER_AGENT_LENGTH
        or not _PRINTABLE_ASCII_RE.match(raw_ua)
    ):
        return (
            f"user_agent は印字可能 ASCII 文字のみの 1〜{MAX_USER_AGENT_LENGTH} 文字で指定してください",
            job_id,
            None,
            DEFAULT_USER_AGENT,
            DEFAULT_TIMEOUT_SECONDS,
        )
    else:
        user_agent = raw_ua.strip()

    raw_timeout = event.get("per_target_timeout_seconds")
    if raw_timeout is None:
        timeout_seconds = DEFAULT_TIMEOUT_SECONDS
    elif (
        isinstance(raw_timeout, bool)
        or not isinstance(raw_timeout, (int, float))
        or math.isnan(raw_timeout)
        or math.isinf(raw_timeout)
    ):
        return (
            "per_target_timeout_seconds は数値で指定してください",
            job_id,
            None,
            user_agent,
            DEFAULT_TIMEOUT_SECONDS,
        )
    else:
        timeout_seconds = max(
            MIN_TIMEOUT_SECONDS, min(MAX_TIMEOUT_SECONDS, float(raw_timeout))
        )

    raw_targets = event.get("targets")
    if raw_targets is None:
        return None, job_id, [], user_agent, timeout_seconds
    if not isinstance(raw_targets, list):
        return (
            "targets は配列で指定してください",
            job_id,
            None,
            user_agent,
            timeout_seconds,
        )
    if len(raw_targets) > MAX_TARGETS:
        return (
            f"targets は最大 {MAX_TARGETS} 件まで指定できます",
            job_id,
            None,
            user_agent,
            timeout_seconds,
        )

    return None, job_id, raw_targets, user_agent, timeout_seconds


def _save_run_result(
    *,
    table_name: str,
    app_slug: str,
    job_id: str,
    started_at: str,
    finished_at: str,
    finished_epoch: float,
    elapsed_ms: int,
    summary: dict[str, Any],
    results: list[dict[str, Any]],
    ddb_client: Any = None,
    max_record_bytes: int | None = None,
) -> tuple[bool, str | None]:
    """実行結果をアプリ汎用レコード形式で DynamoDB へ保存する。失敗時は例外を握りエラー文字列を返す。"""
    if not _SLUG_RE.match(app_slug):
        return False, f"RESULT_APP_SLUG の形式が不正です: {app_slug}"
    if app_slug in RESERVED_APP_SLUGS:
        return False, f"RESULT_APP_SLUG に予約スラッグ '{app_slug}' は指定できません"

    # 同一秒衝突を避けるため 8 文字のランダム hex サフィックスを付与する（全体最大 104 文字 <= 128 文字）
    unique_suffix = uuid.uuid4().hex[:8]
    key = f"batch-run:{job_id}:{finished_at}:{unique_suffix}"
    ttl_epoch = int(finished_epoch) + RUN_RESULT_TTL_SECONDS
    record: dict[str, Any] = {
        "PK": f"APP#{app_slug}",
        "SK": f"DATA#{key}",
        "app_slug": app_slug,
        "key": key,
        "job_id": job_id,
        "started_at": started_at,
        "finished_at": finished_at,
        "elapsed_ms": elapsed_ms,
        "created_at": finished_at,
        "updated_at": finished_at,
        "ttl": ttl_epoch,
        "summary": summary,
        "results": results,
    }

    limit_bytes = MAX_DDB_RECORD_BYTES if max_record_bytes is None else max_record_bytes
    serialized_bytes = len(
        json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    if serialized_bytes > limit_bytes:
        return (
            False,
            f"保存レコードのサイズが上限（{limit_bytes} bytes）を超過しました（{serialized_bytes} bytes）",
        )

    try:
        from common.ddb import get_dynamodb_client, to_ddb_item

        client = ddb_client if ddb_client is not None else get_dynamodb_client()
        client.put_item(
            TableName=table_name,
            Item=to_ddb_item(record),
        )
        return True, None
    except Exception as exc:
        return False, _truncate(f"{type(exc).__name__}: {exc}", MAX_ERROR_LENGTH)


def _emit_structured_log(response: dict[str, Any]) -> None:
    """構造化 JSON ログを 1 行で標準出力へ出力する（URL 全量は含めない）。"""
    log_payload: dict[str, Any] = {
        "event": "batch_probe_completed",
        "status": response["status"],
        "job_id": response["job_id"],
        "elapsed_ms": response["elapsed_ms"],
        "summary": response["summary"],
        "result_saved": response["result_saved"],
        "target_outcomes": [
            {
                "name": item.get("name"),
                "classification": item.get("classification"),
                **(
                    {"http_status": item["http_status"]}
                    if "http_status" in item
                    else {}
                ),
            }
            for item in response.get("results", [])
        ],
    }
    if "error" in response:
        log_payload["error"] = response["error"]
    if "result_save_error" in response:
        log_payload["result_save_error"] = response["result_save_error"]
    print(json.dumps(log_payload, ensure_ascii=False, separators=(",", ":")))


def run_probe(
    event: Any,
    *,
    opener: Any = None,
    resolver: ResolverFn | None = None,
    ddb_client: Any = None,
    now_fn: Callable[[], float] | None = None,
    monotonic_fn: Callable[[], float] | None = None,
    overall_budget_seconds: float | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """プローブ本体を実行し、結果辞書を返す（テスト容易性のため依存を注入可能）。"""
    clock = now_fn or time.time
    mono = monotonic_fn or time.monotonic
    started_epoch = clock()
    start_mono = mono()
    started_at = _utc_iso(started_epoch)
    overall_deadline = (
        None
        if overall_budget_seconds is None
        else start_mono + max(0.0, float(overall_budget_seconds))
    )

    validation_error, job_id, targets, user_agent, timeout_seconds = (
        _validate_and_parse_event(event)
    )

    if validation_error is not None:
        finished_epoch = clock()
        elapsed_ms = int((mono() - start_mono) * 1000)
        response: dict[str, Any] = {
            "status": "invalid_event",
            "job_id": job_id,
            "started_at": started_at,
            "finished_at": _utc_iso(finished_epoch),
            "elapsed_ms": elapsed_ms,
            "summary": build_summary([]),
            "results": [],
            "result_saved": False,
            "error": validation_error,
        }
        _emit_structured_log(response)
        return response

    assert targets is not None
    if len(targets) == 0:
        finished_epoch = clock()
        elapsed_ms = int((mono() - start_mono) * 1000)
        response = {
            "status": "no_targets",
            "job_id": job_id,
            "started_at": started_at,
            "finished_at": _utc_iso(finished_epoch),
            "elapsed_ms": elapsed_ms,
            "summary": build_summary([]),
            "results": [],
            "result_saved": False,
        }
        _emit_structured_log(response)
        return response

    if overall_deadline is not None and mono() >= overall_deadline:
        elapsed_now = int((mono() - start_mono) * 1000)
        results = [
            _build_budget_timeout_result(
                idx,
                target,
                elapsed_now,
                reason="全体タイムアウト（実行バジェット）を超過したためスキップしました",
            )
            for idx, target in enumerate(targets)
        ]
    else:
        http_opener = opener if opener is not None else _build_default_opener()
        host_semaphores: dict[str, threading.Semaphore] = {}
        semaphore_lock = threading.Lock()

        max_workers = min(MAX_CONCURRENCY, len(targets))
        executor = ThreadPoolExecutor(max_workers=max_workers)
        not_done: set[Any] = set()
        try:
            futures = [
                executor.submit(
                    _probe_single_target,
                    idx,
                    target,
                    user_agent,
                    timeout_seconds,
                    http_opener,
                    resolver,
                    host_semaphores,
                    semaphore_lock,
                    overall_deadline,
                    mono,
                )
                for idx, target in enumerate(targets)
            ]
            if overall_deadline is None:
                results = [future.result() for future in futures]
            else:
                remaining = max(0.0, overall_deadline - mono())
                _, not_done = wait_futures(futures, timeout=remaining)
                results = []
                elapsed_now = int((mono() - start_mono) * 1000)
                for idx, future in enumerate(futures):
                    if future.done() and not future.cancelled():
                        try:
                            results.append(future.result())
                        except Exception as exc:
                            results.append(
                                _build_budget_timeout_result(
                                    idx,
                                    targets[idx],
                                    elapsed_now,
                                    reason=f"{type(exc).__name__}: {exc}",
                                )
                            )
                    else:
                        future.cancel()
                        results.append(
                            _build_budget_timeout_result(
                                idx,
                                targets[idx],
                                elapsed_now,
                            )
                        )
        finally:
            # バジェット切れで未完了スレッドが残っている場合は保存・ログ出力を優先し待たずに終了する
            executor.shutdown(wait=not bool(not_done), cancel_futures=True)

    summary = build_summary(results)
    finished_epoch = clock()
    finished_at = _utc_iso(finished_epoch)
    elapsed_ms = int((mono() - start_mono) * 1000)

    env_map = os.environ if env is None else env
    app_slug = env_map.get("RESULT_APP_SLUG", "").strip()
    table_name = env_map.get("TABLE_NAME", "").strip()

    result_saved = False
    result_save_error: str | None = None
    if app_slug and table_name:
        result_saved, result_save_error = _save_run_result(
            table_name=table_name,
            app_slug=app_slug,
            job_id=job_id,
            started_at=started_at,
            finished_at=finished_at,
            finished_epoch=finished_epoch,
            elapsed_ms=elapsed_ms,
            summary=summary,
            results=results,
            ddb_client=ddb_client,
        )

    response = {
        "status": "ok",
        "job_id": job_id,
        "started_at": started_at,
        "finished_at": finished_at,
        "elapsed_ms": elapsed_ms,
        "summary": summary,
        "results": results,
        "result_saved": result_saved,
    }
    if result_save_error is not None:
        response["result_save_error"] = result_save_error

    _emit_structured_log(response)
    return response


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """AWS Lambda エントリポイント。"""
    overall_budget_seconds: float | None = None
    get_remaining = getattr(context, "get_remaining_time_in_millis", None)
    if callable(get_remaining):
        try:
            remaining_ms = get_remaining()
            if isinstance(remaining_ms, (int, float)) and not isinstance(
                remaining_ms, bool
            ):
                overall_budget_seconds = max(
                    0.0, (float(remaining_ms) / 1000.0) - LAMBDA_RESERVE_SECONDS
                )
        except Exception:
            overall_budget_seconds = None
    return run_probe(event, overall_budget_seconds=overall_budget_seconds)
