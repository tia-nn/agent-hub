"""個別 Artifact PWA 汎用データ API の単体テスト。"""

from __future__ import annotations

import json
import unittest

import app
from common.ddb import from_ddb_item
from fakes import InMemoryDynamoDBClient, make_agent_event, make_web_event


class AppRecordsApiTests(unittest.TestCase):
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

    def test_crud_and_gsi_isolation(self) -> None:
        # 作成
        code_put, body_put = self._call(
            make_agent_event(
                "PUT",
                "/agent/apps/ideas/records/idea-001",
                {
                    "title": "エラー処理改善",
                    "note": "409 のハンドリングを見直す",
                    "status": "open",
                    "author_agent": "meta-muse",
                },
                allowed_apps=["ideas"],
            )
        )
        self.assertEqual(code_put, 200)
        self.assertEqual(body_put["item"]["app_slug"], "ideas")
        self.assertEqual(body_put["item"]["key"], "idea-001")
        created_at = body_put["item"]["created_at"]

        # 更新で created_at 保持
        code_upd, body_upd = self._call(
            make_web_event(
                "PUT",
                "/web/apps/ideas/records/idea-001",
                {"title": "エラー処理改善", "status": "done"},
            )
        )
        self.assertEqual(code_upd, 200)
        self.assertEqual(body_upd["item"]["created_at"], created_at)
        self.assertEqual(body_upd["item"]["status"], "done")

        # 一覧・単体取得
        code_list, body_list = self._call(
            make_agent_event("GET", "/agent/apps/ideas/records", allowed_apps=["ideas"])
        )
        self.assertEqual(code_list, 200)
        self.assertEqual(len(body_list["items"]), 1)

        code_get, body_get = self._call(
            make_web_event("GET", "/web/apps/ideas/records/idea-001")
        )
        self.assertEqual(code_get, 200)
        self.assertEqual(body_get["item"]["status"], "done")

        # APP# レコードに GSI1 属性が付かないこと
        raw = from_ddb_item(self.ddb.tables[self.table][("APP#ideas", "DATA#idea-001")])
        self.assertNotIn("GSI1PK", raw)

        # 削除と再削除 404
        code_del, body_del = self._call(
            make_web_event("DELETE", "/web/apps/ideas/records/idea-001")
        )
        self.assertEqual(code_del, 200)
        self.assertTrue(body_del["deleted"])

        code_del2, _ = self._call(
            make_web_event("DELETE", "/web/apps/ideas/records/idea-001")
        )
        self.assertEqual(code_del2, 404)

    def test_allowed_apps_and_local_only_guard(self) -> None:
        # 許可されていないアプリへのアクセスは 403
        code_forbid, _ = self._call(
            make_agent_event(
                "GET",
                "/agent/apps/diary/records",
                allowed_apps=["ideas"],
            )
        )
        self.assertEqual(code_forbid, 403)

        code_forbid_put, _ = self._call(
            make_agent_event(
                "PUT",
                "/agent/apps/diary/records/d-001",
                {"body": "test"},
                allowed_apps=["ideas"],
            )
        )
        self.assertEqual(code_forbid_put, 403)

        # ペイロード内（ネスト含む）に sensitivity: local_only があれば 400
        code_local, _ = self._call(
            make_agent_event(
                "PUT",
                "/agent/apps/ideas/records/idea-bad",
                {"meta": {"sensitivity": "local_only"}, "note": "secret"},
                allowed_apps=["ideas"],
            )
        )
        self.assertEqual(code_local, 400)


if __name__ == "__main__":
    unittest.main()
