"""Artifact API の単体テスト。"""

from __future__ import annotations

import json
import unittest

import app
from fakes import InMemoryDynamoDBClient, make_agent_event, make_web_event


class ArtifactApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ddb = InMemoryDynamoDBClient()
        self.table = "agent-hub-items"
        self.clock = [1700000000]

    def _tick(self) -> int:
        self.clock[0] += 10
        return self.clock[0]

    def _call(self, event: dict) -> tuple[int, dict]:
        res = app.lambda_handler(
            event, None, ddb_client=self.ddb, table_name=self.table, now_fn=self._tick
        )
        return res["statusCode"], json.loads(res["body"])

    def test_required_role_scopes_and_pwa_validation(self) -> None:
        # role_scopes 未指定時は 400 で拒否される（うっかり shared 公開を防止）
        code_missing, _ = self._call(
            make_agent_event(
                "POST",
                "/agent/artifacts",
                {
                    "id": "art-20261209-missing-role",
                    "title": "ロール未指定",
                    "author_agent": "antigravity",
                    "artifact_kind": "doc",
                },
            )
        )
        self.assertEqual(code_missing, 400)

        # role_scopes を明示指定すれば登録成功する
        code, body = self._call(
            make_agent_event(
                "POST",
                "/agent/artifacts",
                {
                    "id": "art-20261209-001",
                    "title": "管理画面 PWA",
                    "author_agent": "antigravity",
                    "role_scopes": ["shared"],
                    "artifact_kind": "pwa",
                    "app_slug": "hub",
                    "body_md": "# Hub",
                },
            )
        )
        self.assertEqual(code, 201)
        self.assertEqual(body["item"]["role_scopes"], ["shared"])
        self.assertEqual(body["item"]["app_slug"], "hub")

        # pwa で app_slug 欠如は 400
        code_bad, _ = self._call(
            make_agent_event(
                "POST",
                "/agent/artifacts",
                {
                    "id": "art-20261209-002",
                    "title": "壊れた PWA",
                    "author_agent": "antigravity",
                    "role_scopes": ["coding"],
                    "artifact_kind": "pwa",
                },
            )
        )
        self.assertEqual(code_bad, 400)

        # 更新で created_at が維持されること
        created_at = body["item"]["created_at"]
        code_put, body_put = self._call(
            make_agent_event(
                "PUT",
                "/agent/artifacts/art-20261209-001",
                {"title": "管理画面 PWA（更新）", "body_md": "# Updated"},
            )
        )
        self.assertEqual(code_put, 200)
        self.assertEqual(body_put["item"]["created_at"], created_at)
        self.assertEqual(body_put["item"]["title"], "管理画面 PWA（更新）")

    def test_role_visibility_and_invalid_sensitivity_rejection(self) -> None:
        self._call(
            make_web_event(
                "POST",
                "/web/artifacts",
                {
                    "id": "art-uncensored-001",
                    "title": "非公開創作メモ",
                    "author_agent": "openclaw-local",
                    "role_scopes": ["uncensored"],
                    "artifact_kind": "doc",
                },
            )
        )

        # coding トークンからは一覧に出ず、単体 GET も 403
        code_list, body_list = self._call(
            make_agent_event("GET", "/agent/artifacts", allowed_roles=["shared", "coding"])
        )
        self.assertEqual(code_list, 200)
        self.assertEqual(body_list["items"], [])

        code_get, _ = self._call(
            make_agent_event(
                "GET",
                "/agent/artifacts/art-uncensored-001",
                allowed_roles=["shared", "coding"],
            )
        )
        self.assertEqual(code_get, 403)

        # public / private_cloud 以外の不正な sensitivity は 400
        code_invalid, _ = self._call(
            make_agent_event(
                "POST",
                "/agent/artifacts",
                {
                    "id": "art-invalid",
                    "title": "不正な機密レベル",
                    "author_agent": "antigravity",
                    "role_scopes": ["coding"],
                    "sensitivity": "invalid_level",
                },
            )
        )
        self.assertEqual(code_invalid, 400)


if __name__ == "__main__":
    unittest.main()
