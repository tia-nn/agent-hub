"""batch_probe.py のユニットテスト（標準ライブラリ + モックのみ、moto 非依存）。"""

from __future__ import annotations

import io
import json
import socket
import threading
import time
from typing import Any
import urllib.error
import urllib.request

import pytest

import batch_probe
from common.ddb import from_ddb_item
from common.validation import validate_key


class FakeHttpResponse:
    """urllib のレスポンス互換フェイクオブジェクト。"""

    def __init__(
        self,
        status: int = 200,
        body: bytes = b"",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self.code = status
        self._stream = io.BytesIO(body)
        self.headers = headers or {"Content-Type": "text/html; charset=utf-8"}
        self.closed = False

    def read(self, amt: int = -1) -> bytes:
        return self._stream.read(amt)

    def close(self) -> None:
        self.closed = True


class ScriptedOpener:
    """URL ごとに定義済みの応答または例外を返すテスト用 Opener。"""

    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.requests: list[tuple[urllib.request.Request, float]] = []
        self._lock = threading.Lock()

    def open(self, req: urllib.request.Request, timeout: float = 10.0) -> Any:
        with self._lock:
            self.requests.append((req, timeout))
        return self._handler(req, timeout)


def _public_resolver(hostname: str) -> list[str]:
    return ["93.184.216.34"]


# ---------------------------------------------------------------------------
# URL 検証（SSRF 対策）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://example.com/",
        "ftp://example.com/resource",
        "https://localhost/",
        "https://localhost./",
        "https://app.localhost/",
        "https://printer.local/",
        "https://metadata.internal/",
        "https://127.0.0.1/",
        "https://10.0.0.1/",
        "https://172.16.0.1/",
        "https://192.168.1.10/",
        "https://169.254.169.254/latest/meta-data/",
        "https://[::1]/",
        "https://[::ffff:127.0.0.1]/",
        "https://user:pass@example.com/",
        "https://user@example.com/",
        "https://example.com:8443/",
        "https://example.com:80/",
        "https://example.com/path\r\nInjected: 1",
        "https://2130706433/",
        "https://0x7f000001/",
        "https://0177.0.0.1/",
        "https://127.1/",
        "https://example.com/" + ("a" * 4100),
    ],
)
def test_ssrf_invalid_urls_are_rejected(bad_url: str) -> None:
    opener = ScriptedOpener(lambda req, timeout: FakeHttpResponse(200, b"<title>NG</title>"))
    res = batch_probe.run_probe(
        {"job_id": "ssrf-test", "targets": [{"name": "bad", "url": bad_url}]},
        opener=opener,
        resolver=_public_resolver,
        env={},
    )
    assert res["status"] == "ok"
    assert res["summary"]["counts"]["invalid_target"] == 1
    assert res["results"][0]["classification"] == "invalid_target"
    assert len(opener.requests) == 0


def test_ssrf_dns_resolving_to_private_ip_is_rejected() -> None:
    def mixed_resolver(hostname: str) -> list[str]:
        return ["93.184.216.34", "10.20.30.40"]

    opener = ScriptedOpener(lambda req, timeout: FakeHttpResponse(200, b"ok"))
    res = batch_probe.run_probe(
        {"targets": [{"name": "mixed-dns", "url": "https://example.com/"}]},
        opener=opener,
        resolver=mixed_resolver,
        env={},
    )
    assert res["results"][0]["classification"] == "invalid_target"
    assert len(opener.requests) == 0


def test_explicit_port_443_is_allowed() -> None:
    opener = ScriptedOpener(
        lambda req, timeout: FakeHttpResponse(200, b"<html><title>OK 443</title></html>")
    )
    res = batch_probe.run_probe(
        {"targets": [{"name": "port443", "url": "https://example.com:443/page"}]},
        opener=opener,
        resolver=_public_resolver,
        env={},
    )
    assert res["results"][0]["classification"] == "ok"
    assert res["results"][0]["title"] == "OK 443"


def test_redirect_follows_valid_https_and_blocks_ssrf_redirect() -> None:
    def handler(req: urllib.request.Request, timeout: float) -> Any:
        url = req.full_url
        if url == "https://example.com/start":
            return FakeHttpResponse(
                302, b"", headers={"Location": "https://example.org/final"}
            )
        if url == "https://example.org/final":
            return FakeHttpResponse(200, b"<title>Arrived</title>")
        if url == "https://example.com/evil-redirect":
            return FakeHttpResponse(
                302, b"", headers={"Location": "http://169.254.169.254/latest/meta-data/"}
            )
        raise AssertionError(f"unexpected url: {url}")

    opener = ScriptedOpener(handler)
    res = batch_probe.run_probe(
        {
            "targets": [
                {"name": "good-redir", "url": "https://example.com/start"},
                {"name": "bad-redir", "url": "https://example.com/evil-redirect"},
            ]
        },
        opener=opener,
        resolver=_public_resolver,
        env={},
    )
    assert res["results"][0]["classification"] == "ok"
    assert res["results"][0]["final_url"] == "https://example.org/final"
    assert res["results"][0]["title"] == "Arrived"

    assert res["results"][1]["classification"] == "invalid_target"
    assert res["results"][1]["final_url"] == "http://169.254.169.254/latest/meta-data/"


# ---------------------------------------------------------------------------
# 分類ロジック・title 抽出・集計
# ---------------------------------------------------------------------------


def test_classification_matrix_and_summary() -> None:
    def handler(req: urllib.request.Request, timeout: float) -> Any:
        url = req.full_url
        if url.endswith("/ok"):
            # タグ属性内の CDN URL に cloudflare が含まれても可視テキストになければ ok
            body = (
                b'<html><head><title>Normal &amp; Clean</title>'
                b'<script src="https://cdnjs.cloudflare.com/ajax/libs/x.js"></script>'
                b"</head><body>Hello world</body></html>"
            )
            return FakeHttpResponse(200, body, headers={"Server": "cloudflare", "Content-Type": "text/html"})
        if url.endswith("/403"):
            raise urllib.error.HTTPError(
                url, 403, "Forbidden", {"Content-Type": "text/html"}, io.BytesIO(b"Forbidden")
            )
        if url.endswith("/404"):
            raise urllib.error.HTTPError(
                url, 404, "Not Found", {"Content-Type": "text/html"}, io.BytesIO(b"<title>Not Found</title>")
            )
        if url.endswith("/captcha"):
            return FakeHttpResponse(
                200,
                b"<html><head><title>Verify you are human</title></head><body>Please complete the CAPTCHA</body></html>",
            )
        if url.endswith("/cf-header"):
            return FakeHttpResponse(
                200,
                b"<html><body>Loading...</body></html>",
                headers={"CF-Mitigated": "challenge", "Content-Type": "text/html"},
            )
        if url.endswith("/timeout"):
            raise urllib.error.URLError(socket.timeout("timed out"))
        if url.endswith("/neterr"):
            raise urllib.error.URLError("connection refused")
        raise AssertionError(f"unexpected url: {url}")

    targets = [
        {"name": "t-ok", "url": "https://example.com/ok"},
        {"name": "t-403", "url": "https://example.com/403"},
        {"name": "t-404", "url": "https://example.com/404"},
        {"name": "t-captcha", "url": "https://example.com/captcha"},
        {"name": "t-cf-header", "url": "https://example.com/cf-header"},
        {"name": "t-timeout", "url": "https://example.com/timeout"},
        {"name": "t-neterr", "url": "https://example.com/neterr"},
    ]

    res = batch_probe.run_probe(
        {"job_id": "cls-matrix", "targets": targets},
        opener=ScriptedOpener(handler),
        resolver=_public_resolver,
        env={},
    )
    assert res["status"] == "ok"
    # 入力順が維持されていること
    assert [r["name"] for r in res["results"]] == [t["name"] for t in targets]

    by_name = {r["name"]: r for r in res["results"]}
    assert by_name["t-ok"]["classification"] == "ok"
    assert by_name["t-ok"]["http_status"] == 200
    assert by_name["t-ok"]["title"] == "Normal & Clean"
    assert "body" not in by_name["t-ok"]

    assert by_name["t-403"]["classification"] == "blocked_suspected"
    assert by_name["t-403"]["http_status"] == 403

    assert by_name["t-404"]["classification"] == "http_error"
    assert by_name["t-404"]["http_status"] == 404
    assert by_name["t-404"]["title"] == "Not Found"

    assert by_name["t-captcha"]["classification"] == "blocked_suspected"
    assert by_name["t-cf-header"]["classification"] == "blocked_suspected"
    assert by_name["t-timeout"]["classification"] == "timeout"
    assert by_name["t-neterr"]["classification"] == "network_error"

    summary = res["summary"]
    assert summary["total"] == 7
    assert set(summary["counts"].keys()) == set(batch_probe.ALL_CLASSIFICATIONS)
    assert summary["counts"] == {
        "ok": 1,
        "http_error": 1,
        "blocked_suspected": 3,
        "timeout": 1,
        "network_error": 1,
        "invalid_target": 0,
    }
    assert summary["ok_rate"] == round(1 / 7, 4)
    assert summary["http_response_rate"] == round(5 / 7, 4)


def test_extract_title_unescapes_compresses_and_truncates() -> None:
    long_title = "  Hello\n\t&amp;   " + ("A" * 200) + "  "
    html_doc = f"<html><head><TITLE>{long_title}</TITLE></head></html>"
    extracted = batch_probe.extract_title(html_doc)
    assert extracted is not None
    assert extracted.startswith("Hello & AAAA")
    assert len(extracted) == 120
    assert batch_probe.extract_title("<html><body>no title</body></html>") is None


def test_read_limit_and_same_host_concurrency_and_timeout_clamp() -> None:
    active_by_host: dict[str, int] = {}
    max_active_by_host: dict[str, int] = {}
    lock = threading.Lock()
    oversized_body = b"<title>Big</title>" + (b"x" * (batch_probe.MAX_READ_BYTES + 10000))

    def handler(req: urllib.request.Request, timeout: float) -> FakeHttpResponse:
        assert req.get_header("Accept-encoding") == "identity"
        assert batch_probe.MAX_TIMEOUT_SECONDS - 1.0 <= timeout <= batch_probe.MAX_TIMEOUT_SECONDS
        host = req.host
        with lock:
            active_by_host[host] = active_by_host.get(host, 0) + 1
            max_active_by_host[host] = max(
                max_active_by_host.get(host, 0), active_by_host[host]
            )
        try:
            time.sleep(0.02)
            return FakeHttpResponse(200, oversized_body)
        finally:
            with lock:
                active_by_host[host] -= 1

    res = batch_probe.run_probe(
        {
            "per_target_timeout_seconds": 999,
            "targets": [
                {"name": f"same-{i}", "url": f"https://example.com/item-{i}"}
                for i in range(4)
            ],
        },
        opener=ScriptedOpener(handler),
        resolver=_public_resolver,
        env={},
    )
    assert max_active_by_host["example.com"] == 1
    assert all(r["bytes_read"] == batch_probe.MAX_READ_BYTES for r in res["results"])


# ---------------------------------------------------------------------------
# イベント入力境界ケース（no_targets / invalid_event / targets 上限）
# ---------------------------------------------------------------------------


def test_no_targets_returns_zero_summary() -> None:
    for payload in [{}, {"job_id": "empty-run", "targets": []}]:
        res = batch_probe.run_probe(payload, env={})
        assert res["status"] == "no_targets"
        assert res["summary"]["total"] == 0
        assert res["summary"]["ok_rate"] == 0.0
        assert res["summary"]["http_response_rate"] == 0.0
        assert res["results"] == []
        assert res["result_saved"] is False


@pytest.mark.parametrize(
    "bad_event",
    [
        "not-a-dict",
        {"targets": "not-a-list"},
        {"targets": [{"name": f"t{i}", "url": "https://example.com/"} for i in range(51)]},
        {"job_id": "invalid/id", "targets": []},
        {"job_id": "a" * 65, "targets": []},
        {"user_agent": "bad\r\nHeader: inject", "targets": []},
        {"user_agent": "日本語-agent/1.0", "targets": []},
        {"user_agent": "bad\u0080agent", "targets": []},
        {"user_agent": "u" * 257, "targets": []},
        {"per_target_timeout_seconds": True, "targets": []},
        {"per_target_timeout_seconds": "10", "targets": []},
    ],
)
def test_invalid_events_return_invalid_event_dict_without_raising(
    bad_event: Any,
) -> None:
    res = batch_probe.run_probe(bad_event, env={})
    assert res["status"] == "invalid_event"
    assert "error" in res
    assert res["summary"]["total"] == 0
    assert res["result_saved"] is False


def test_structured_log_omits_raw_urls(capsys: pytest.CaptureFixture[str]) -> None:
    opener = ScriptedOpener(lambda req, timeout: FakeHttpResponse(200, b"<title>Hi</title>"))
    batch_probe.run_probe(
        {
            "job_id": "log-check",
            "targets": [
                {"name": "sample-site", "url": "https://example.com/secret-path?token=abc"}
            ],
        },
        opener=opener,
        resolver=_public_resolver,
        env={},
    )
    out = capsys.readouterr().out.strip()
    parsed = json.loads(out)
    assert parsed["event"] == "batch_probe_completed"
    assert parsed["job_id"] == "log-check"
    assert parsed["target_outcomes"] == [
        {"name": "sample-site", "classification": "ok", "http_status": 200}
    ]
    assert "secret-path" not in out


# ---------------------------------------------------------------------------
# 結果保存（DynamoDB モック、成功・失敗）
# ---------------------------------------------------------------------------


def test_save_run_result_success() -> None:
    captured: list[dict[str, Any]] = []

    class MockDdbClient:
        def put_item(self, **kwargs: Any) -> dict[str, Any]:
            captured.append(kwargs)
            return {}

    fixed_epoch = 1766000000.0
    opener = ScriptedOpener(lambda req, timeout: FakeHttpResponse(200, b"<title>Saved</title>"))
    res = batch_probe.run_probe(
        {
            "job_id": "save-ok",
            "targets": [{"name": "site-1", "url": "https://example.com/"}],
        },
        opener=opener,
        resolver=_public_resolver,
        ddb_client=MockDdbClient(),
        now_fn=lambda: fixed_epoch,
        env={"RESULT_APP_SLUG": "batch-probe-poc", "TABLE_NAME": "agent-hub-items"},
    )
    assert res["status"] == "ok"
    assert res["result_saved"] is True
    assert "result_save_error" not in res
    assert len(captured) == 1
    assert captured[0]["TableName"] == "agent-hub-items"

    item = from_ddb_item(captured[0]["Item"])
    assert item["PK"] == "APP#batch-probe-poc"
    assert item["app_slug"] == "batch-probe-poc"
    assert item["key"].startswith("batch-run:save-ok:")
    assert validate_key(item["key"]) == item["key"]
    assert item["SK"] == f"DATA#{item['key']}"
    assert item["ttl"] == int(fixed_epoch) + 90 * 24 * 60 * 60
    assert item["summary"]["total"] == 1
    assert len(item["results"]) == 1


def test_save_run_result_failure_is_swallowed_and_reported() -> None:
    class FailingDdbClient:
        def put_item(self, **kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("AccessDeniedException: not authorized")

    opener = ScriptedOpener(lambda req, timeout: FakeHttpResponse(200, b"<title>Still OK</title>"))
    res = batch_probe.run_probe(
        {
            "job_id": "save-ng",
            "targets": [{"name": "site-1", "url": "https://example.com/"}],
        },
        opener=opener,
        resolver=_public_resolver,
        ddb_client=FailingDdbClient(),
        env={"RESULT_APP_SLUG": "batch-probe-poc", "TABLE_NAME": "agent-hub-items"},
    )
    assert res["status"] == "ok"
    assert res["summary"]["counts"]["ok"] == 1
    assert res["result_saved"] is False
    assert "AccessDeniedException" in res["result_save_error"]


# ---------------------------------------------------------------------------
# 追加検証: 全体バジェット・ターゲット総タイムアウト・Proxy・偽陽性・DynamoDB ガード・境界系
# ---------------------------------------------------------------------------


def test_overall_budget_timeout_preserves_completed_results_and_saves() -> None:
    captured_ddb: list[dict[str, Any]] = []

    class MockDdbClient:
        def put_item(self, **kwargs: Any) -> dict[str, Any]:
            captured_ddb.append(kwargs)
            return {}

    release_slow = threading.Event()

    def handler(req: urllib.request.Request, timeout: float) -> FakeHttpResponse:
        if req.full_url.endswith("/fast"):
            return FakeHttpResponse(200, b"<title>Fast OK</title>")
        release_slow.wait(timeout=2.0)
        return FakeHttpResponse(200, b"<title>Too Late</title>")

    try:
        res = batch_probe.run_probe(
            {
                "job_id": "budget-cut",
                "per_target_timeout_seconds": 10,
                "targets": [
                    {"name": "fast-site", "url": "https://example.com/fast"},
                    {"name": "slow-site", "url": "https://example.org/slow"},
                ],
            },
            opener=ScriptedOpener(handler),
            resolver=_public_resolver,
            ddb_client=MockDdbClient(),
            overall_budget_seconds=0.15,
            env={"RESULT_APP_SLUG": "batch-probe-poc", "TABLE_NAME": "agent-hub-items"},
        )
    finally:
        release_slow.set()

    assert res["status"] == "ok"
    assert [r["name"] for r in res["results"]] == ["fast-site", "slow-site"]
    assert res["results"][0]["classification"] == "ok"
    assert res["results"][1]["classification"] == "timeout"
    assert res["summary"]["counts"]["ok"] == 1
    assert res["summary"]["counts"]["timeout"] == 1
    assert res["result_saved"] is True
    assert len(captured_ddb) == 1


def test_lambda_handler_applies_remaining_time_reserve(monkeypatch: pytest.MonkeyPatch) -> None:
    class LowRemainingContext:
        def get_remaining_time_in_millis(self) -> int:
            # 15秒の余白より少ないため全体バジェット 0 秒になる
            return 10_000

    called = False

    def fail_if_called(*args: Any, **kwargs: Any) -> Any:
        nonlocal called
        called = True
        raise AssertionError("opener should not be called when overall budget is 0")

    monkeypatch.setattr(batch_probe, "_build_default_opener", lambda: ScriptedOpener(fail_if_called))
    monkeypatch.setattr(batch_probe, "_default_resolver", _public_resolver)
    monkeypatch.delenv("RESULT_APP_SLUG", raising=False)
    monkeypatch.delenv("TABLE_NAME", raising=False)

    res = batch_probe.lambda_handler(
        {"job_id": "low-rem", "targets": [{"name": "t1", "url": "https://example.com/"}]},
        LowRemainingContext(),
    )
    assert res["status"] == "ok"
    assert res["results"][0]["classification"] == "timeout"
    assert called is False


def test_per_target_timeout_decreases_across_redirects_and_reads() -> None:
    now = [100.0]

    def fake_mono() -> float:
        return now[0]

    seen_timeouts: list[float] = []

    def handler(req: urllib.request.Request, timeout: float) -> FakeHttpResponse:
        seen_timeouts.append(timeout)
        if req.full_url.endswith("/hop1"):
            now[0] += 1.2
            return FakeHttpResponse(302, b"redir", headers={"Location": "https://example.com/hop2"})
        if req.full_url.endswith("/hop2"):
            now[0] += 1.0  # 合計 2.2s > 2.0s 期限超過
            return FakeHttpResponse(200, b"<title>Late</title>")
        raise AssertionError(f"unexpected url: {req.full_url}")

    res = batch_probe.run_probe(
        {
            "per_target_timeout_seconds": 2.0,
            "targets": [{"name": "redir-timeout", "url": "https://example.com/hop1"}],
        },
        opener=ScriptedOpener(handler),
        resolver=_public_resolver,
        monotonic_fn=fake_mono,
        env={},
    )
    assert len(seen_timeouts) == 2
    assert seen_timeouts[0] == pytest.approx(2.0)
    assert seen_timeouts[1] == pytest.approx(0.8)
    assert res["results"][0]["classification"] == "timeout"


def test_default_opener_disables_proxy_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:8888")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:8888")
    opener = batch_probe._build_default_opener()
    # ProxyHandler({}) を明示しているため環境変数のプロキシが登録されないこと
    proxy_handlers = [
        h for h in opener.handlers if isinstance(h, urllib.request.ProxyHandler)
    ]
    assert all(h.proxies == {} for h in proxy_handlers)
    https_open_handlers = opener.handle_open.get("https", [])
    assert not any(isinstance(h, urllib.request.ProxyHandler) for h in https_open_handlers)


def test_save_run_result_key_uniqueness_within_same_second() -> None:
    captured_keys: list[str] = []

    class MockDdbClient:
        def put_item(self, **kwargs: Any) -> dict[str, Any]:
            item = from_ddb_item(kwargs["Item"])
            captured_keys.append(item["key"])
            return {}

    fixed_epoch = 1766000000.0
    opener = ScriptedOpener(lambda req, timeout: FakeHttpResponse(200, b"<title>OK</title>"))
    for _ in range(2):
        res = batch_probe.run_probe(
            {"job_id": "a" * 64, "targets": [{"name": "s1", "url": "https://example.com/"}]},
            opener=opener,
            resolver=_public_resolver,
            ddb_client=MockDdbClient(),
            now_fn=lambda: fixed_epoch,
            env={"RESULT_APP_SLUG": "batch-probe-poc", "TABLE_NAME": "agent-hub-items"},
        )
        assert res["result_saved"] is True

    assert len(captured_keys) == 2
    assert captured_keys[0] != captured_keys[1]
    for key in captured_keys:
        assert len(key) <= 128
        assert validate_key(key) == key


def test_save_run_result_rejects_reserved_hub_slug() -> None:
    put_called = False

    class GuardDdbClient:
        def put_item(self, **kwargs: Any) -> dict[str, Any]:
            nonlocal put_called
            put_called = True
            return {}

    opener = ScriptedOpener(lambda req, timeout: FakeHttpResponse(200, b"<title>OK</title>"))
    res = batch_probe.run_probe(
        {"job_id": "hub-ng", "targets": [{"name": "s1", "url": "https://example.com/"}]},
        opener=opener,
        resolver=_public_resolver,
        ddb_client=GuardDdbClient(),
        env={"RESULT_APP_SLUG": "hub", "TABLE_NAME": "agent-hub-items"},
    )
    assert res["status"] == "ok"
    assert res["result_saved"] is False
    assert "hub" in res["result_save_error"]
    assert put_called is False


def test_save_run_result_rejects_oversized_record(monkeypatch: pytest.MonkeyPatch) -> None:
    put_called = False

    class GuardDdbClient:
        def put_item(self, **kwargs: Any) -> dict[str, Any]:
            nonlocal put_called
            put_called = True
            return {}

    monkeypatch.setattr(batch_probe, "MAX_DDB_RECORD_BYTES", 100)
    opener = ScriptedOpener(lambda req, timeout: FakeHttpResponse(200, b"<title>Big</title>"))
    res = batch_probe.run_probe(
        {"job_id": "big-save", "targets": [{"name": "s1", "url": "https://example.com/"}]},
        opener=opener,
        resolver=_public_resolver,
        ddb_client=GuardDdbClient(),
        env={"RESULT_APP_SLUG": "batch-probe-poc", "TABLE_NAME": "agent-hub-items"},
    )
    assert res["status"] == "ok"
    assert res["result_saved"] is False
    assert "上限" in res["result_save_error"]
    assert put_called is False


def test_save_run_result_reuses_common_ddb_client(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[dict[str, Any]] = []

    class SharedMockClient:
        def put_item(self, **kwargs: Any) -> dict[str, Any]:
            captured.append(kwargs)
            return {}

    import common.ddb as common_ddb

    monkeypatch.setattr(common_ddb, "get_dynamodb_client", lambda: SharedMockClient())
    opener = ScriptedOpener(lambda req, timeout: FakeHttpResponse(200, b"<title>OK</title>"))
    res = batch_probe.run_probe(
        {"job_id": "shared-ddb", "targets": [{"name": "s1", "url": "https://example.com/"}]},
        opener=opener,
        resolver=_public_resolver,
        env={"RESULT_APP_SLUG": "batch-probe-poc", "TABLE_NAME": "agent-hub-items"},
    )
    assert res["result_saved"] is True
    assert len(captured) == 1


def test_redirect_url_exceeding_max_length_is_rejected() -> None:
    long_location = "https://example.org/" + ("x" * (batch_probe.MAX_URL_LENGTH + 10))

    def handler(req: urllib.request.Request, timeout: float) -> FakeHttpResponse:
        return FakeHttpResponse(302, b"", headers={"Location": long_location})

    res = batch_probe.run_probe(
        {"targets": [{"name": "long-redir", "url": "https://example.com/start"}]},
        opener=ScriptedOpener(handler),
        resolver=_public_resolver,
        env={},
    )
    assert res["results"][0]["classification"] == "invalid_target"
    assert "長さ" in res["results"][0]["error"]


def test_target_name_with_control_chars_is_rejected(capsys: pytest.CaptureFixture[str]) -> None:
    opener = ScriptedOpener(lambda req, timeout: FakeHttpResponse(200, b"<title>OK</title>"))
    res = batch_probe.run_probe(
        {"targets": [{"name": "bad\x00\r\nname", "url": "https://example.com/"}]},
        opener=opener,
        resolver=_public_resolver,
        env={},
    )
    assert res["results"][0]["classification"] == "invalid_target"
    assert res["results"][0]["name"] == "target-1"
    assert len(opener.requests) == 0
    out = capsys.readouterr().out
    assert "\x00" not in out


def test_blocked_header_false_positives_and_unclosed_script_are_ignored() -> None:
    def handler(req: urllib.request.Request, timeout: float) -> FakeHttpResponse:
        # 除外対象ヘッダーに captcha / challenge / access denied が含まれても ok 判定
        headers = {
            "Content-Type": "text/html; charset=utf-8",
            "Content-Security-Policy": "frame-src https://challenges.cloudflare.com https://captcha.example.com",
            "Content-Security-Policy-Report-Only": "default-src 'self' https://challenge.example.com",
            "Permissions-Policy": "interest-cohort=(), challenge=()",
            "Link": "<https://captcha.example.com/script.js>; rel=preconnect",
            "Set-Cookie": "session=challenge_token_captcha; Path=/; HttpOnly",
        }
        # 256KB 打ち切り等で末尾の <script> や <style> が閉じていなくても誤検知しないこと
        body = (
            b"<html><head><title>Normal Store</title></head>"
            b"<body>Welcome to our catalog"
            b"<script>const msg = 'Verify you are human / CAPTCHA / cloudflare';"
        )
        return FakeHttpResponse(200, body, headers=headers)

    res = batch_probe.run_probe(
        {"targets": [{"name": "clean-site", "url": "https://example.com/"}]},
        opener=ScriptedOpener(handler),
        resolver=_public_resolver,
        env={},
    )
    assert res["results"][0]["classification"] == "ok"
    assert res["results"][0]["title"] == "Normal Store"


def test_redirect_limit_429_503_dns_failure_and_cumulative_bytes() -> None:
    def handler(req: urllib.request.Request, timeout: float) -> FakeHttpResponse:
        url = req.full_url
        if "/loop/" in url:
            step = int(url.rsplit("/", 1)[1])
            return FakeHttpResponse(
                302, b"12345", headers={"Location": f"https://example.com/loop/{step + 1}"}
            )
        if url.endswith("/redir-ok"):
            return FakeHttpResponse(
                301, b"1234567890", headers={"Location": "https://example.com/redir-dest"}
            )
        if url.endswith("/redir-dest"):
            return FakeHttpResponse(200, b"<title>Done</title>!")
        if url.endswith("/429"):
            raise urllib.error.HTTPError(
                url, 429, "Too Many Requests", {"Content-Type": "text/plain"}, io.BytesIO(b"rate limit")
            )
        if url.endswith("/503"):
            raise urllib.error.HTTPError(
                url, 503, "Service Unavailable", {"Content-Type": "text/plain"}, io.BytesIO(b"busy")
            )
        raise AssertionError(f"unexpected url: {url}")

    def custom_resolver(hostname: str) -> list[str]:
        if hostname == "nxdomain.example":
            raise socket.gaierror("Name or service not known")
        return ["93.184.216.34"]

    res = batch_probe.run_probe(
        {
            "targets": [
                {"name": "too-many-redir", "url": "https://example.com/loop/0"},
                {"name": "redir-bytes", "url": "https://example.com/redir-ok"},
                {"name": "status-429", "url": "https://example.com/429"},
                {"name": "status-503", "url": "https://example.com/503"},
                {"name": "dns-fail", "url": "https://nxdomain.example/"},
            ]
        },
        opener=ScriptedOpener(handler),
        resolver=custom_resolver,
        env={},
    )
    by_name = {r["name"]: r for r in res["results"]}

    assert by_name["too-many-redir"]["classification"] == "network_error"
    assert "リダイレクト" in by_name["too-many-redir"]["error"]

    # 10 bytes (301) + 20 bytes (200) = 30 bytes の累積になっていること
    assert by_name["redir-bytes"]["classification"] == "ok"
    assert by_name["redir-bytes"]["bytes_read"] == 30

    assert by_name["status-429"]["classification"] == "blocked_suspected"
    assert by_name["status-429"]["http_status"] == 429

    assert by_name["status-503"]["classification"] == "blocked_suspected"
    assert by_name["status-503"]["http_status"] == 503

    assert by_name["dns-fail"]["classification"] == "network_error"
    assert "DNS" in by_name["dns-fail"]["error"]
