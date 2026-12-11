"""Lambda Authorizer の単体テスト。"""

from __future__ import annotations

import hashlib
import json
import unittest

import authorizer
from fakes import InMemorySSMClient


class AuthorizerTests(unittest.TestCase):
    def setUp(self) -> None:
        authorizer.clear_cache()
        self.coding_token = "tok-coding-secret-123"
        self.secretary_token = "tok-secretary-secret-456"
        param_payload = json.dumps(
            {
                "tokens": [
                    {
                        "name": "antigravity",
                        "sha256": hashlib.sha256(self.coding_token.encode()).hexdigest(),
                        "allowed_roles": ["shared", "coding"],
                        "allowed_apps": ["ideas"],
                        "deployable_apps": ["*"],
                    },
                    {
                        "name": "openclaw-local",
                        "sha256": hashlib.sha256(self.secretary_token.encode()).hexdigest(),
                        "allowed_roles": ["shared", "secretary", "uncensored"],
                        "allowed_apps": ["ideas", "diary"],
                    },
                ]
            }
        )
        self.ssm = InMemorySSMClient({"/agent-hub/agent-tokens": param_payload})

    def test_valid_bearer_token_returns_context(self) -> None:
        event = {"headers": {"Authorization": f"Bearer {self.coding_token}"}}
        res = authorizer.lambda_handler(event, None, ssm_client=self.ssm, now_fn=lambda: 1000.0)
        self.assertTrue(res["isAuthorized"])
        self.assertEqual(res["context"]["agent_name"], "antigravity")
        self.assertEqual(json.loads(res["context"]["allowed_roles"]), ["shared", "coding"])
        self.assertEqual(json.loads(res["context"]["allowed_apps"]), ["ideas"])
        self.assertEqual(json.loads(res["context"]["deployable_apps"]), ["*"])

        # deployable_apps 未指定の既存トークンは空配列にフォールバックする
        sec_event = {"headers": {"Authorization": f"Bearer {self.secretary_token}"}}
        sec_res = authorizer.lambda_handler(sec_event, None, ssm_client=self.ssm, now_fn=lambda: 1000.0)
        self.assertTrue(sec_res["isAuthorized"])
        self.assertEqual(json.loads(sec_res["context"]["deployable_apps"]), [])

    def test_invalid_or_missing_token_denied(self) -> None:
        for event in [
            {},
            {"headers": {}},
            {"headers": {"authorization": "Basic abc"}},
            {"headers": {"authorization": "Bearer wrong-token"}},
        ]:
            res = authorizer.lambda_handler(event, None, ssm_client=self.ssm, now_fn=lambda: 1000.0)
            self.assertFalse(res["isAuthorized"])

    def test_ssm_cache_reused_until_ttl_expires(self) -> None:
        now_holder = [1000.0]
        event = {"headers": {"authorization": f"bearer {self.secretary_token}"}}

        res1 = authorizer.lambda_handler(
            event, None, ssm_client=self.ssm, now_fn=lambda: now_holder[0]
        )
        res2 = authorizer.lambda_handler(
            event, None, ssm_client=self.ssm, now_fn=lambda: now_holder[0] + 100.0
        )
        self.assertTrue(res1["isAuthorized"])
        self.assertTrue(res2["isAuthorized"])
        self.assertEqual(self.ssm.call_count, 1)

        # デフォルト TTL 300 秒経過後は再読込する
        now_holder[0] = 1301.0
        res3 = authorizer.lambda_handler(
            event, None, ssm_client=self.ssm, now_fn=lambda: now_holder[0]
        )
        self.assertTrue(res3["isAuthorized"])
        self.assertEqual(self.ssm.call_count, 2)

    def test_ssm_failure_fails_closed(self) -> None:
        empty_ssm = InMemorySSMClient({})
        event = {"headers": {"authorization": f"Bearer {self.coding_token}"}}
        res = authorizer.lambda_handler(event, None, ssm_client=empty_ssm, now_fn=lambda: 1000.0)
        self.assertFalse(res["isAuthorized"])


if __name__ == "__main__":
    unittest.main()
