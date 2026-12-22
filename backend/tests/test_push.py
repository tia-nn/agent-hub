"""PWA プッシュ通知 API（VAPID 公開鍵・購読管理・通知送信）の単体テスト。"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import unittest
from typing import Any
from unittest.mock import patch

import app
from fakes import (
    InMemoryDynamoDBClient,
    InMemorySSMClient,
    make_agent_event,
    make_web_event,
)
from handlers import push

_VAPID_PUBLIC_KEY_PARAM = "/agent-hub/vapid-public-key"
_SENDER_FN = "agent-hub-push-sender-test"


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


_VALID_P256DH = _b64url(b"\x04" + bytes(range(1, 65)))
_VALID_P256DH_2 = _b64url(b"\x04" + bytes(range(65, 129)))
_VALID_AUTH = _b64url(b"0123456789abcdef")
_VALID_VAPID_PUB = _b64url(b"\x04" + b"\x11" * 64)
_VALID_VAPID_PUB_2 = _b64url(b"\x04" + b"\x33" * 64)


class FakeLambdaClient:
    """boto3 Lambda client の invoke を記録・モックするフェイク。"""

    def __init__(
        self,
        response_payload: dict[str, Any] | bytes | None = None,
        function_error: str | None = None,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self.response_payload: dict[str, Any] | bytes = (
            {"results": []} if response_payload is None else response_payload
        )
        self.function_error = function_error

    def invoke(
        self,
        FunctionName: str,
        InvocationType: str = "RequestResponse",
        Payload: bytes = b"{}",
    ) -> dict[str, Any]:
        parsed = json.loads(Payload.decode("utf-8"))
        self.calls.append(
            {
                "FunctionName": FunctionName,
                "InvocationType": InvocationType,
                "Payload": parsed,
            }
        )
        raw_bytes = (
            self.response_payload
            if isinstance(self.response_payload, bytes)
            else json.dumps(self.response_payload).encode("utf-8")
        )
        res: dict[str, Any] = {
            "StatusCode": 200,
            "Payload": io.BytesIO(raw_bytes),
        }
        if self.function_error:
            res["FunctionError"] = self.function_error
        return res


class RecordingSSMClient(InMemorySSMClient):
    """get_parameter の引数（WithDecryption 等）も記録する SSM フェイク。"""

    def __init__(self, params: dict[str, str] | None = None) -> None:
        super().__init__(params)
        self.get_calls: list[dict[str, Any]] = []

    def get_parameter(self, Name: str, WithDecryption: bool = False) -> dict[str, Any]:
        self.get_calls.append({"Name": Name, "WithDecryption": WithDecryption})
        return super().get_parameter(Name=Name, WithDecryption=WithDecryption)


class FailingDeleteDynamoDBClient(InMemoryDynamoDBClient):
    """特定 SK の delete_item のみ例外を投げるフェイク。"""

    def __init__(self, fail_sks: set[str], page_size: int = 100) -> None:
        super().__init__(page_size=page_size)
        self.fail_sks = fail_sks

    def delete_item(
        self,
        TableName: str,
        Key: dict[str, Any],
        ConditionExpression: str | None = None,
        ExpressionAttributeValues: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if Key["SK"]["S"] in self.fail_sks:
            raise RuntimeError("simulated delete failure")
        return super().delete_item(
            TableName=TableName,
            Key=Key,
            ConditionExpression=ConditionExpression,
            ExpressionAttributeValues=ExpressionAttributeValues,
        )


class PushApiTests(unittest.TestCase):
    def setUp(self) -> None:
        push.clear_vapid_cache()
        self.ddb = InMemoryDynamoDBClient()
        self.clock = [1700000000]
        self.ssm = RecordingSSMClient({_VAPID_PUBLIC_KEY_PARAM: _VALID_VAPID_PUB})
        self.lambda_client = FakeLambdaClient()

    def _tick(self) -> int:
        self.clock[0] += 10
        return self.clock[0]

    def _call(
        self,
        event: dict[str, Any],
        ddb: InMemoryDynamoDBClient | None = None,
        ssm: InMemorySSMClient | None = None,
        lambda_client: FakeLambdaClient | None = None,
        sender_fn: str | None = _SENDER_FN,
        now_fn: Any = None,
    ) -> tuple[int, dict[str, Any]]:
        res = app.lambda_handler(
            event,
            None,
            ddb_client=self.ddb if ddb is None else ddb,
            table_name="agent-hub-items",
            now_fn=self._tick if now_fn is None else now_fn,
            ssm_client=self.ssm if ssm is None else ssm,
            lambda_client=self.lambda_client if lambda_client is None else lambda_client,
            vapid_public_key_param_name=_VAPID_PUBLIC_KEY_PARAM,
            push_sender_function_name=sender_fn,
        )
        return res["statusCode"], json.loads(res["body"])

    def _create_artifact(
        self,
        artifact_id: str,
        app_slug: str | None,
        role_scopes: list[str] | None = None,
        artifact_kind: str = "pwa",
        status: str = "active",
        ddb: InMemoryDynamoDBClient | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "id": artifact_id,
            "title": f"App {artifact_id}",
            "author_agent": "antigravity",
            "role_scopes": role_scopes or ["shared"],
            "artifact_kind": artifact_kind,
            "status": status,
        }
        if app_slug is not None:
            payload["app_slug"] = app_slug
        code, body = self._call(
            make_web_event("POST", "/web/artifacts", payload),
            ddb=ddb,
        )
        self.assertEqual(code, 201, body)

    def test_get_vapid_public_key_ttl_cache_and_missing_503(self) -> None:
        t = [1700000000]
        code, body = self._call(
            make_web_event("GET", "/web/push/vapid-public-key"),
            now_fn=lambda: t[0],
        )
        self.assertEqual(code, 200)
        self.assertEqual(body, {"publicKey": _VALID_VAPID_PUB})
        self.assertEqual(self.ssm.call_count, 1)
        self.assertEqual(self.ssm.get_calls[0]["Name"], _VAPID_PUBLIC_KEY_PARAM)
        self.assertFalse(self.ssm.get_calls[0]["WithDecryption"])

        # TTL 内（299秒経過）はキャッシュヒット
        self.ssm.params[_VAPID_PUBLIC_KEY_PARAM] = _VALID_VAPID_PUB_2
        t[0] += 299
        code_cached, body_cached = self._call(
            make_web_event("GET", "/web/push/vapid-public-key"),
            now_fn=lambda: t[0],
        )
        self.assertEqual(code_cached, 200)
        self.assertEqual(body_cached, {"publicKey": _VALID_VAPID_PUB})
        self.assertEqual(self.ssm.call_count, 1)

        # TTL 失効（300秒経過）後は SSM から再取得
        t[0] += 1
        code_refreshed, body_refreshed = self._call(
            make_web_event("GET", "/web/push/vapid-public-key"),
            now_fn=lambda: t[0],
        )
        self.assertEqual(code_refreshed, 200)
        self.assertEqual(body_refreshed, {"publicKey": _VALID_VAPID_PUB_2})
        self.assertEqual(self.ssm.call_count, 2)

        # 未設定時は 503
        push.clear_vapid_cache()
        empty_ssm = InMemorySSMClient({})
        code_503, body_503 = self._call(
            make_web_event("GET", "/web/push/vapid-public-key"), ssm=empty_ssm
        )
        self.assertEqual(code_503, 503)
        self.assertEqual(body_503["error"]["code"], "PUSH_NOT_CONFIGURED")

        # 公開鍵形式不正時も 503
        push.clear_vapid_cache()
        bad_ssm = InMemorySSMClient({_VAPID_PUBLIC_KEY_PARAM: "not-a-65byte-key"})
        code_bad, body_bad = self._call(
            make_web_event("GET", "/web/push/vapid-public-key"), ssm=bad_ssm
        )
        self.assertEqual(code_bad, 503)
        self.assertEqual(body_bad["error"]["code"], "PUSH_NOT_CONFIGURED")

    def test_duplicate_app_slug_artifacts_fail_closed_and_filter_pwa_active(self) -> None:
        # 1. doc や archived のみでは 404（購読も送信も不可）
        self._create_artifact("art-doc", "only-doc", ["shared"], artifact_kind="doc")
        self._create_artifact("art-arch", "only-arch", ["shared"], artifact_kind="pwa", status="archived")

        sub_body = {
            "endpoint": "https://fcm.googleapis.com/fcm/send/dup-test",
            "keys": {"p256dh": _VALID_P256DH, "auth": _VALID_AUTH},
        }
        self.assertEqual(
            self._call(make_web_event("POST", "/web/apps/only-doc/push/subscriptions", sub_body))[0],
            404,
        )
        self.assertEqual(
            self._call(make_web_event("POST", "/web/apps/only-arch/push/subscriptions", sub_body))[0],
            404,
        )
        self.assertEqual(
            self._call(
                make_agent_event(
                    "POST",
                    "/agent/apps/only-arch/push/send",
                    {"title": "hi", "body": "body"},
                    allowed_roles=["shared"],
                    allowed_apps=["only-arch"],
                )
            )[0],
            404,
        )

        # 2. secretary の PWA Artifact に対して後から shared の同名 app_slug Artifact を作成しても認可バイパス不可
        self._create_artifact("art-sec-orig", "secret-app", ["secretary"], artifact_kind="pwa")
        self._create_artifact("art-sec-decoy", "secret-app", ["shared"], artifact_kind="pwa")
        # archived の uncensored Artifact は判定対象外であること
        self._create_artifact(
            "art-sec-old",
            "secret-app",
            ["uncensored"],
            artifact_kind="pwa",
            status="archived",
        )

        # shared のみのエージェントは全件の role_scopes を満たさないため 403
        code_bypass, _ = self._call(
            make_agent_event(
                "POST",
                "/agent/apps/secret-app/push/send",
                {"title": "hi", "body": "body"},
                allowed_roles=["shared"],
                allowed_apps=["secret-app"],
            )
        )
        self.assertEqual(code_bypass, 403)

        # secretary のみでも decoy(shared) を満たさないためフェイルクローズで 403
        code_sec_only, _ = self._call(
            make_agent_event(
                "POST",
                "/agent/apps/secret-app/push/send",
                {"title": "hi", "body": "body"},
                allowed_roles=["secretary"],
                allowed_apps=["secret-app"],
            )
        )
        self.assertEqual(code_sec_only, 403)

        # 有効な全 Artifact（shared + secretary）を満たすエージェントは 200（archived uncensored は除外）
        code_ok, _ = self._call(
            make_agent_event(
                "POST",
                "/agent/apps/secret-app/push/send",
                {"title": "hi", "body": "body"},
                allowed_roles=["shared", "secretary"],
                allowed_apps=["secret-app"],
            )
        )
        self.assertEqual(code_ok, 200)

    def test_pagination_across_artifacts_and_subscriptions(self) -> None:
        # 1ページ 2 件の極小ページサイズで GSI1 検索と購読一覧取得のページネーションを検証
        paged_ddb = InMemoryDynamoDBClient(page_size=2)
        self._create_artifact("art-a", "app-a", ["shared"], ddb=paged_ddb)
        self._create_artifact("art-b", "app-b", ["shared"], ddb=paged_ddb)
        self._create_artifact("art-target-1", "paged-app", ["secretary"], ddb=paged_ddb)
        self._create_artifact("art-c", "app-c", ["shared"], ddb=paged_ddb)
        self._create_artifact("art-target-2", "paged-app", ["shared"], ddb=paged_ddb)

        endpoints = [
            f"https://fcm.googleapis.com/fcm/send/paged-{i}" for i in range(5)
        ]
        for ep in endpoints:
            code, _ = self._call(
                make_web_event(
                    "POST",
                    "/web/apps/paged-app/push/subscriptions",
                    {"endpoint": ep, "keys": {"p256dh": _VALID_P256DH, "auth": _VALID_AUTH}},
                ),
                ddb=paged_ddb,
            )
            self.assertEqual(code, 200)

        # 2 ページ目の art-target-1 (secretary) も収集され、shared のみは 403
        self.assertEqual(
            self._call(
                make_agent_event(
                    "POST",
                    "/agent/apps/paged-app/push/send",
                    {"title": "t", "body": "b"},
                    allowed_roles=["shared"],
                    allowed_apps=["paged-app"],
                ),
                ddb=paged_ddb,
            )[0],
            403,
        )

        # 5 件の購読すべてが 3 ページ跨ぎで送信 Lambda へ渡されること
        fake_lambda = FakeLambdaClient(
            response_payload={
                "results": [
                    {
                        "endpointHash": hashlib.sha256(ep.encode("utf-8")).hexdigest(),
                        "status": 201,
                    }
                    for ep in endpoints
                ]
            }
        )
        code, body = self._call(
            make_agent_event(
                "POST",
                "/agent/apps/paged-app/push/send",
                {"title": "t", "body": "b"},
                allowed_roles=["shared", "secretary"],
                allowed_apps=["paged-app"],
            ),
            ddb=paged_ddb,
            lambda_client=fake_lambda,
        )
        self.assertEqual(code, 200)
        self.assertEqual(body["sent"], 5)
        self.assertEqual(len(fake_lambda.calls[0]["Payload"]["subscriptions"]), 5)

    def test_subscription_upsert_update_delete_and_cap(self) -> None:
        self._create_artifact("art-todo", "todo", ["shared"])
        endpoint = "https://fcm.googleapis.com/fcm/send/sample-token-001"

        code1, body1 = self._call(
            make_web_event(
                "POST",
                "/web/apps/todo/push/subscriptions",
                {
                    "endpoint": endpoint,
                    "keys": {"p256dh": _VALID_P256DH, "auth": _VALID_AUTH},
                },
            )
        )
        self.assertEqual(code1, 200)
        self.assertTrue(body1["subscribed"])
        self.assertNotIn("endpoint", body1)
        first_created_at = body1["created_at"]

        # 同一 endpoint の upsert で created_at 維持・keys 更新
        code2, body2 = self._call(
            make_web_event(
                "POST",
                "/web/apps/todo/push/subscriptions",
                {
                    "endpoint": endpoint,
                    "keys": {"p256dh": _VALID_P256DH_2, "auth": _VALID_AUTH},
                },
            )
        )
        self.assertEqual(code2, 200)
        self.assertEqual(body2["created_at"], first_created_at)
        self.assertNotEqual(body2["updated_at"], first_created_at)

        # 購読数上限テスト（パッチで上限を 2 にして検証）
        with patch.object(push, "_MAX_SUBSCRIPTIONS_PER_APP", 2):
            ep2 = "https://fcm.googleapis.com/fcm/send/sample-token-002"
            ep3 = "https://fcm.googleapis.com/fcm/send/sample-token-003"
            self.assertEqual(
                self._call(
                    make_web_event(
                        "POST",
                        "/web/apps/todo/push/subscriptions",
                        {"endpoint": ep2, "keys": {"p256dh": _VALID_P256DH, "auth": _VALID_AUTH}},
                    )
                )[0],
                200,
            )
            # 上限到達後の新規登録は 400
            self.assertEqual(
                self._call(
                    make_web_event(
                        "POST",
                        "/web/apps/todo/push/subscriptions",
                        {"endpoint": ep3, "keys": {"p256dh": _VALID_P256DH, "auth": _VALID_AUTH}},
                    )
                )[0],
                400,
            )
            # 既存 endpoint の更新 upsert は上限到達時でも許可
            self.assertEqual(
                self._call(
                    make_web_event(
                        "POST",
                        "/web/apps/todo/push/subscriptions",
                        {"endpoint": ep2, "keys": {"p256dh": _VALID_P256DH_2, "auth": _VALID_AUTH}},
                    )
                )[0],
                200,
            )

        # 削除（存在しない場合も成功）
        self.assertEqual(
            self._call(
                make_web_event(
                    "DELETE",
                    "/web/apps/todo/push/subscriptions",
                    {"endpoint": endpoint},
                )
            )[0],
            200,
        )
        self.assertEqual(
            self._call(
                make_web_event(
                    "DELETE",
                    "/web/apps/todo/push/subscriptions",
                    {"endpoint": endpoint},
                )
            )[0],
            200,
        )

    def test_validation_endpoints_url_boundary_and_payload_size(self) -> None:
        self._create_artifact("art-notes", "notes", ["shared"])

        # endpoint 制御文字・#fragment を含め拒否
        rejected_endpoints = [
            "http://fcm.googleapis.com/fcm/send/tok",
            "https://169.254.169.254/latest/meta-data/",
            "https://evil.com/push",
            "https://fcm.googleapis.com.evil.com/fcm/send/tok",
            "https://sub.fcm.googleapis.com/fcm/send/tok",
            "https://push.apple.com/tok",
            "https://notify.windows.com/tok",
            "https://fcm.googleapis.com:8443/fcm/send/tok",
            "https://user:pass@fcm.googleapis.com/fcm/send/tok",
            "https://fcm.googleapis.com/",
            "https://fcm.googleapis.com/fcm/send/tok#frag",
            "https://fcm.googleapis.com/fcm/send/tok\r\n",
            "https://fcm.googleapis.com/fcm/send/tok\x7f",
        ]
        for ep in rejected_endpoints:
            code, _ = self._call(
                make_web_event(
                    "POST",
                    "/web/apps/hub/push/subscriptions",
                    {"endpoint": ep, "keys": {"p256dh": _VALID_P256DH, "auth": _VALID_AUTH}},
                )
            )
            self.assertEqual(code, 400, f"should reject {ep!r}")

        # url は自アプリ配下（/apps/{slug}/ 始まり）のみ許可
        invalid_urls = [
            "https://evil.example/apps/notes/",
            "//evil.example/apps/notes/",
            "/apps/other/",
            "/apps/notes-other/",
            "/",
            "/apps/notes/../other/",
            "/apps/notes/%2e%2e/other/",
            "/apps/notes/item\x00",
            "/apps/notes/item\x7f",
            "apps/notes/",
        ]
        for bad_url in invalid_urls:
            code, _ = self._call(
                make_agent_event(
                    "POST",
                    "/agent/apps/notes/push/send",
                    {"title": "ok", "body": "ok", "url": bad_url},
                    allowed_apps=["notes"],
                )
            )
            self.assertEqual(code, 400, f"should reject url {bad_url!r}")

        # 自アプリ配下は許可
        code_ok_url, _ = self._call(
            make_agent_event(
                "POST",
                "/agent/apps/notes/push/send",
                {"title": "ok", "body": "ok", "url": "/apps/notes/view?id=1#top"},
                allowed_apps=["notes"],
            )
        )
        self.assertEqual(code_ok_url, 200)

        # ペイロード UTF-8 バイト上限（3993B 超は購読 0 件でも 400 VALIDATION_ERROR）
        # 日本語 3B/文字 × 1000 文字 + title 3B × 200 + url 等で 3993B を超えさせる
        big_title = "あ" * 200  # 600B
        big_body = "い" * 1000  # 3000B
        big_url = "/apps/notes/" + ("u" * 400)  # 412B → JSON 全体で > 3993B
        code_large, body_large = self._call(
            make_agent_event(
                "POST",
                "/agent/apps/notes/push/send",
                {"title": big_title, "body": big_body, "url": big_url},
                allowed_apps=["notes"],
            )
        )
        self.assertEqual(code_large, 400)
        self.assertEqual(body_large["error"]["code"], "VALIDATION_ERROR")

    def test_send_error_handling_and_partial_delete_failure_protection(self) -> None:
        self._create_artifact("art-notes", "notes", ["shared"])
        ep_ok = "https://fcm.googleapis.com/fcm/send/ep-ok"
        ep_404_fail = "https://fcm.googleapis.com/fcm/send/ep-404-fail"
        ep_410_ok = "https://updates.push.services.mozilla.com/wpush/v2/ep-410-ok"

        h_ok = hashlib.sha256(ep_ok.encode("utf-8")).hexdigest()
        h_404_fail = hashlib.sha256(ep_404_fail.encode("utf-8")).hexdigest()
        h_410_ok = hashlib.sha256(ep_410_ok.encode("utf-8")).hexdigest()

        ddb = FailingDeleteDynamoDBClient(fail_sks={f"SUB#{h_404_fail}"})
        self._create_artifact("art-notes", "notes", ["shared"], ddb=ddb)
        for ep in (ep_ok, ep_404_fail, ep_410_ok):
            self.assertEqual(
                self._call(
                    make_web_event(
                        "POST",
                        "/web/apps/notes/push/subscriptions",
                        {"endpoint": ep, "keys": {"p256dh": _VALID_P256DH, "auth": _VALID_AUTH}},
                    ),
                    ddb=ddb,
                )[0],
                200,
            )

        # 1. PUSH_SENDER_FUNCTION_NAME 未設定は 503
        with patch.dict(os.environ, {"PUSH_SENDER_FUNCTION_NAME": ""}, clear=False):
            code_unconf, body_unconf = self._call(
                make_agent_event(
                    "POST",
                    "/agent/apps/notes/push/send",
                    {"title": "t", "body": "b"},
                    allowed_apps=["notes"],
                ),
                ddb=ddb,
                sender_fn="",
            )
        self.assertEqual(code_unconf, 503)
        self.assertEqual(body_unconf["error"]["code"], "PUSH_NOT_CONFIGURED")

        # 2. FunctionError は 502
        code_fn_err, body_fn_err = self._call(
            make_agent_event(
                "POST",
                "/agent/apps/notes/push/send",
                {"title": "t", "body": "b"},
                allowed_apps=["notes"],
            ),
            ddb=ddb,
            lambda_client=FakeLambdaClient(function_error="Unhandled"),
        )
        self.assertEqual(code_fn_err, 502)
        self.assertEqual(body_fn_err["error"]["code"], "PUSH_SEND_FAILED")

        # 3. Node 側から VAPID_NOT_CONFIGURED → 503
        code_vapid_503, body_vapid_503 = self._call(
            make_agent_event(
                "POST",
                "/agent/apps/notes/push/send",
                {"title": "t", "body": "b"},
                allowed_apps=["notes"],
            ),
            ddb=ddb,
            lambda_client=FakeLambdaClient(
                response_payload={"errorCode": "VAPID_NOT_CONFIGURED", "results": []}
            ),
        )
        self.assertEqual(code_vapid_503, 503)
        self.assertEqual(body_vapid_503["error"]["code"], "PUSH_NOT_CONFIGURED")

        # 4. Node 側から PAYLOAD_TOO_LARGE → 400 VALIDATION_ERROR
        code_too_large, body_too_large = self._call(
            make_agent_event(
                "POST",
                "/agent/apps/notes/push/send",
                {"title": "t", "body": "b"},
                allowed_apps=["notes"],
            ),
            ddb=ddb,
            lambda_client=FakeLambdaClient(
                response_payload={"errorCode": "PAYLOAD_TOO_LARGE", "results": []}
            ),
        )
        self.assertEqual(code_too_large, 400)
        self.assertEqual(body_too_large["error"]["code"], "VALIDATION_ERROR")

        # 5. Node 側から不正応答（JSON 破損 / results 非リスト）→ 502
        for bad_payload in (b"{broken", {"results": "not-a-list"}):
            code_bad_res, body_bad_res = self._call(
                make_agent_event(
                    "POST",
                    "/agent/apps/notes/push/send",
                    {"title": "t", "body": "b"},
                    allowed_apps=["notes"],
                ),
                ddb=ddb,
                lambda_client=FakeLambdaClient(response_payload=bad_payload),
            )
            self.assertEqual(code_bad_res, 502)
            self.assertEqual(body_bad_res["error"]["code"], "PUSH_SEND_FAILED")

        # 6. 404 削除が 1 件例外を起こしても 410 の削除は継続され 200 で返ること
        code_partial, body_partial = self._call(
            make_agent_event(
                "POST",
                "/agent/apps/notes/push/send",
                {"title": "t", "body": "b"},
                allowed_apps=["notes"],
            ),
            ddb=ddb,
            lambda_client=FakeLambdaClient(
                response_payload={
                    "results": [
                        {"endpointHash": h_ok, "status": 201},
                        {"endpointHash": h_404_fail, "status": 404},
                        {"endpointHash": h_410_ok, "status": 410},
                    ]
                }
            ),
        )
        self.assertEqual(code_partial, 200)
        self.assertEqual(
            body_partial,
            {"app_slug": "notes", "sent": 1, "failed": 1, "removed": 1},
        )
        table = ddb.tables["agent-hub-items"]
        self.assertIn(("PUSH#notes", f"SUB#{h_ok}"), table)
        self.assertIn(("PUSH#notes", f"SUB#{h_404_fail}"), table)
        self.assertNotIn(("PUSH#notes", f"SUB#{h_410_ok}"), table)

    def test_channel_guards_hub_send_and_keys_ttl_urgency_validation(self) -> None:
        self._create_artifact("art-sec", "sec-app", ["secretary"])
        sub_body = {
            "endpoint": "https://web.push.apple.com/Q_test_token",
            "keys": {"p256dh": _VALID_P256DH, "auth": _VALID_AUTH},
        }

        # web/agent チャネル取り違えはすべて 403
        self.assertEqual(
            self._call(make_agent_event("GET", "/agent/push/vapid-public-key"))[0],
            403,
        )
        self.assertEqual(
            self._call(
                make_agent_event("POST", "/agent/apps/hub/push/subscriptions", sub_body)
            )[0],
            403,
        )
        self.assertEqual(
            self._call(
                make_agent_event(
                    "DELETE",
                    "/agent/apps/hub/push/subscriptions",
                    {"endpoint": sub_body["endpoint"]},
                )
            )[0],
            403,
        )
        self.assertEqual(
            self._call(
                make_web_event(
                    "POST",
                    "/web/apps/hub/push/send",
                    {"title": "Hi", "body": "Body"},
                )
            )[0],
            403,
        )

        # allowed_apps 外・Artifact 不存在
        self.assertEqual(
            self._call(
                make_agent_event(
                    "POST",
                    "/agent/apps/sec-app/push/send",
                    {"title": "Hi", "body": "Body"},
                    allowed_roles=["secretary"],
                    allowed_apps=["other-app"],
                )
            )[0],
            403,
        )
        self.assertEqual(
            self._call(
                make_agent_event(
                    "POST",
                    "/agent/apps/ghost-app/push/send",
                    {"title": "Hi", "body": "Body"},
                    allowed_roles=["shared"],
                    allowed_apps=["*"],
                )
            )[0],
            404,
        )

        # hub は Artifact 未登録でも購読・送信可能（購読 0 件時は Lambda 未呼出で 200）
        code_hub_send, body_hub_send = self._call(
            make_agent_event(
                "POST",
                "/agent/apps/hub/push/send",
                {"title": "お知らせ", "body": "テスト通知"},
                allowed_roles=["shared"],
                allowed_apps=["*"],
            )
        )
        self.assertEqual(code_hub_send, 200)
        self.assertEqual(
            body_hub_send, {"app_slug": "hub", "sent": 0, "failed": 0, "removed": 0}
        )
        self.assertEqual(len(self.lambda_client.calls), 0)

        code_hub_sub, _ = self._call(
            make_web_event("POST", "/web/apps/hub/push/subscriptions", sub_body)
        )
        self.assertEqual(code_hub_sub, 200)

        # 不正な keys / ttl / urgency / title / body / slug は 400
        for bad_keys in (
            {"p256dh": "not+valid/b64url", "auth": _VALID_AUTH},
            {"p256dh": _b64url(b"\x02" + b"\x00" * 64), "auth": _VALID_AUTH},
            {"p256dh": _b64url(b"\x04" + b"\x00" * 31), "auth": _VALID_AUTH},
            {"p256dh": _VALID_P256DH, "auth": _b64url(b"short")},
        ):
            self.assertEqual(
                self._call(
                    make_web_event(
                        "POST",
                        "/web/apps/hub/push/subscriptions",
                        {"endpoint": sub_body["endpoint"], "keys": bad_keys},
                    )
                )[0],
                400,
            )

        for bad_send in (
            {"title": "", "body": "ok"},
            {"title": "ok", "body": ""},
            {"title": "a" * 201, "body": "ok"},
            {"title": "ok", "body": "b" * 1001},
            {"title": "ok", "body": "ok", "ttl": -1},
            {"title": "ok", "body": "ok", "ttl": 2419201},
            {"title": "ok", "body": "ok", "ttl": True},
            {"title": "ok", "body": "ok", "urgency": "urgent"},
        ):
            self.assertEqual(
                self._call(
                    make_agent_event(
                        "POST",
                        "/agent/apps/hub/push/send",
                        bad_send,
                        allowed_apps=["*"],
                    )
                )[0],
                400,
            )

        self.assertEqual(
            self._call(
                make_agent_event(
                    "POST",
                    "/agent/apps/Bad_Slug/push/send",
                    {"title": "ok", "body": "ok"},
                    allowed_apps=["*"],
                )
            )[0],
            400,
        )


if __name__ == "__main__":
    unittest.main()
