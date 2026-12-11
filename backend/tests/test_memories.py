"""Memory API（CRUD・楽観ロック・履歴退避・ロールバック・ロール分離）の単体テスト。"""

from __future__ import annotations

import json
import unittest

import app
from common.ddb import from_ddb_item
from handlers.memories import HISTORY_TTL_SECONDS
from fakes import InMemoryDynamoDBClient, make_agent_event, make_web_event


class MemoryApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ddb = InMemoryDynamoDBClient(page_size=2)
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

    def test_create_conflict_update_versions_and_rollback(self) -> None:
        # 1. 新規作成（version = 1）
        code, body = self._call(
            make_agent_event(
                "POST",
                "/agent/memories",
                {
                    "id": "mem-coding-001",
                    "title": "コーディング方針",
                    "author_agent": "antigravity",
                    "status": "active",
                    "sensitivity": "private_cloud",
                    "role_scopes": ["coding"],
                    "tier": "core",
                    "tags": ["coding"],
                    "body_md": "# v1",
                },
            )
        )
        self.assertEqual(code, 201)
        self.assertEqual(body["item"]["version"], 1)

        # 重複 POST は 409
        code_dup, _ = self._call(
            make_agent_event(
                "POST",
                "/agent/memories",
                {
                    "id": "mem-coding-001",
                    "title": "重複",
                    "author_agent": "antigravity",
                    "role_scopes": ["coding"],
                },
            )
        )
        self.assertEqual(code_dup, 409)

        # 2. 更新（expected_version=1 -> version=2、v1 は VER#000001 へ退避）
        code_upd, body_upd = self._call(
            make_agent_event(
                "PUT",
                "/agent/memories/mem-coding-001",
                {
                    "expected_version": 1,
                    "title": "コーディング方針 v2",
                    "author_agent": "antigravity",
                    "body_md": "# v2",
                },
            )
        )
        self.assertEqual(code_upd, 200)
        self.assertEqual(body_upd["item"]["version"], 2)
        self.assertEqual(body_upd["item"]["body_md"], "# v2")

        # expected_version 不一致は 409
        code_conflict, _ = self._call(
            make_agent_event(
                "PUT",
                "/agent/memories/mem-coding-001",
                {"expected_version": 1, "body_md": "# stale"},
            )
        )
        self.assertEqual(code_conflict, 409)

        # VER#000001 に TTL（約90日）が付与され、GSI1 属性が無いことを確認
        ver1_raw = self.ddb.tables[self.table][("ITEM#mem-coding-001", "VER#000001")]
        ver1 = from_ddb_item(ver1_raw)
        self.assertNotIn("GSI1PK", ver1)
        self.assertGreaterEqual(ver1["ttl"], self.clock[0] + HISTORY_TTL_SECONDS - 10)

        # 一覧クエリ（GSI1）に VER# が混入しないこと
        code_list, body_list = self._call(make_web_event("GET", "/web/memories"))
        self.assertEqual(code_list, 200)
        self.assertEqual(len(body_list["items"]), 1)
        self.assertEqual(body_list["items"][0]["version"], 2)
        self.assertNotIn("body_md", body_list["items"][0])
        self.assertIsNone(body_list["next_cursor"])

        # 3. Web 経由で履歴一覧取得＆非破壊ロールバック（v1 を v3 として復元）
        code_vers, body_vers = self._call(
            make_web_event("GET", "/web/memories/mem-coding-001/versions")
        )
        self.assertEqual(code_vers, 200)
        self.assertEqual([v["version"] for v in body_vers["items"]], [1])

        code_rb, body_rb = self._call(
            make_web_event(
                "POST",
                "/web/memories/mem-coding-001/rollback",
                {"target_version": 1, "expected_version": 2},
            )
        )
        self.assertEqual(code_rb, 200)
        self.assertEqual(body_rb["item"]["version"], 3)
        self.assertEqual(body_rb["item"]["body_md"], "# v1")
        self.assertEqual(body_rb["item"]["restored_from_version"], 1)

        # ロールバック後も v2 が VER#000002 として退避されていること
        code_vers2, body_vers2 = self._call(
            make_web_event("GET", "/web/memories/mem-coding-001/versions")
        )
        self.assertEqual(code_vers2, 200)
        self.assertEqual([v["version"] for v in body_vers2["items"]], [2, 1])

    def test_role_isolation_and_invalid_sensitivity_rejection(self) -> None:
        # secretary 専用メモリと shared メモリを作成
        self._call(
            make_agent_event(
                "POST",
                "/agent/memories",
                {
                    "id": "mem-sec-001",
                    "title": "秘書メモ",
                    "author_agent": "openclaw-local",
                    "role_scopes": ["secretary"],
                },
                agent_name="openclaw-local",
                allowed_roles=["shared", "secretary"],
            )
        )
        self._call(
            make_agent_event(
                "POST",
                "/agent/memories",
                {
                    "id": "mem-shared-001",
                    "title": "共通メモ",
                    "author_agent": "openclaw-local",
                    "role_scopes": ["shared"],
                },
                agent_name="openclaw-local",
                allowed_roles=["shared", "secretary"],
            )
        )

        # coding トークンでは shared のみ見え、secretary は除外される
        code_list, body_list = self._call(
            make_agent_event(
                "GET",
                "/agent/memories",
                allowed_roles=["shared", "coding"],
            )
        )
        self.assertEqual(code_list, 200)
        self.assertEqual([i["id"] for i in body_list["items"]], ["mem-shared-001"])

        # coding トークンから secretary 単体 GET / PUT は 403
        code_get, _ = self._call(
            make_agent_event(
                "GET",
                "/agent/memories/mem-sec-001",
                allowed_roles=["shared", "coding"],
            )
        )
        self.assertEqual(code_get, 403)

        code_put, _ = self._call(
            make_agent_event(
                "PUT",
                "/agent/memories/mem-sec-001",
                {"expected_version": 1, "title": "改ざん"},
                allowed_roles=["shared", "coding"],
            )
        )
        self.assertEqual(code_put, 403)

        # 許可外ロール（uncensored）を含む作成は 403
        code_post_forbidden, _ = self._call(
            make_agent_event(
                "POST",
                "/agent/memories",
                {
                    "id": "mem-uncensored-001",
                    "title": "極秘",
                    "author_agent": "antigravity",
                    "role_scopes": ["coding", "uncensored"],
                },
                allowed_roles=["shared", "coding"],
            )
        )
        self.assertEqual(code_post_forbidden, 403)

        # public / private_cloud 以外の不正な sensitivity は 400 拒否
        code_invalid, body_invalid = self._call(
            make_agent_event(
                "POST",
                "/agent/memories",
                {
                    "id": "mem-invalid-sens",
                    "title": "不正な機密レベル",
                    "author_agent": "antigravity",
                    "sensitivity": "invalid_level",
                    "role_scopes": ["coding"],
                },
            )
        )
        self.assertEqual(code_invalid, 400)
        self.assertIn("sensitivity", body_invalid["error"]["message"])

    def test_list_paginates_with_filters(self) -> None:
        # 新しい順: 005 ... 001。tag=keep のものだけを 2 件ずつ取得する
        for i in range(1, 6):
            code, _ = self._call(
                make_web_event(
                    "POST",
                    "/web/memories",
                    {
                        "id": f"mem-page-{i:03d}",
                        "title": f"page {i}",
                        "author_agent": "user",
                        "role_scopes": ["coding"],
                        "tags": ["keep"] if i != 4 else ["skip"],
                        "body_md": "x" * 1000,
                    },
                )
            )
            self.assertEqual(code, 201)

        code1, body1 = self._call(
            make_web_event("GET", "/web/memories", query={"limit": "2", "tag": "keep"})
        )
        self.assertEqual(code1, 200)
        self.assertEqual([x["id"] for x in body1["items"]], ["mem-page-005", "mem-page-003"])
        self.assertIsNotNone(body1["next_cursor"])

        code2, body2 = self._call(
            make_web_event(
                "GET",
                "/web/memories",
                query={"limit": "2", "tag": "keep", "cursor": body1["next_cursor"]},
            )
        )
        self.assertEqual(code2, 200)
        self.assertEqual([x["id"] for x in body2["items"]], ["mem-page-002", "mem-page-001"])
        self.assertIsNone(body2["next_cursor"])

        # 本文は単体 GET でのみ返る
        _, body_get = self._call(make_web_event("GET", "/web/memories/mem-page-001"))
        self.assertEqual(body_get["item"]["body_md"], "x" * 1000)

    def test_unauthenticated_requests_rejected_401(self) -> None:
        code, _ = self._call(make_web_event("GET", "/web/memories", sub=None))
        self.assertEqual(code, 401)


if __name__ == "__main__":
    unittest.main()
