"""個別 Artifact PWA 汎用データ API の単体テスト。"""

from __future__ import annotations

import base64
import gzip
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
        # 作成（コロン入りキーも許可）
        code_put, body_put = self._call(
            make_agent_event(
                "PUT",
                "/agent/apps/ideas/records/idea:2026-12-15:001",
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
        self.assertEqual(body_put["item"]["key"], "idea:2026-12-15:001")
        created_at = body_put["item"]["created_at"]

        # 更新で created_at 保持
        code_upd, body_upd = self._call(
            make_web_event(
                "PUT",
                "/web/apps/ideas/records/idea:2026-12-15:001",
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
        self.assertIsNone(body_list["next_cursor"])

        code_get, body_get = self._call(
            make_web_event("GET", "/web/apps/ideas/records/idea:2026-12-15:001")
        )
        self.assertEqual(code_get, 200)
        self.assertEqual(body_get["item"]["status"], "done")

        # APP# レコードに GSI1 属性が付かないこと
        raw = from_ddb_item(
            self.ddb.tables[self.table][("APP#ideas", "DATA#idea:2026-12-15:001")]
        )
        self.assertNotIn("GSI1PK", raw)

        # 削除と再削除 404
        code_del, body_del = self._call(
            make_web_event("DELETE", "/web/apps/ideas/records/idea:2026-12-15:001")
        )
        self.assertEqual(code_del, 200)
        self.assertTrue(body_del["deleted"])

        code_del2, _ = self._call(
            make_web_event("DELETE", "/web/apps/ideas/records/idea:2026-12-15:001")
        )
        self.assertEqual(code_del2, 404)

    def test_allowed_apps_guard(self) -> None:
        # 許可されていないアプリへのアクセスは 403
        for method, path, body in [
            ("GET", "/agent/apps/diary/records", None),
            ("PUT", "/agent/apps/diary/records/d-001", {"body": "test"}),
            ("PATCH", "/agent/apps/diary/records/d-001", {"read": True}),
            ("POST", "/agent/apps/diary/records/batch", {"put": [{"key": "d-001", "data": {"a": 1}}]}),
            ("POST", "/agent/apps/diary/records/batch-get", {"keys": ["d-001"]}),
        ]:
            code, _ = self._call(
                make_agent_event(method, path, body, allowed_apps=["ideas"])
            )
            self.assertEqual(code, 403, f"{method} {path} should be 403")

    def test_list_query_prefix_range_order_pagination_and_fields(self) -> None:
        records = [
            ("config:shops", {"shops": ["a", "b"]}),
            ("item:2026-12-10:001", {"title": "商品1", "price": 1000, "read": False}),
            ("item:2026-12-11:001", {"title": "商品2", "price": 2000, "read": False}),
            ("item:2026-12-12:001", {"title": "商品3", "price": 3000, "read": True}),
            ("item:2026-12-13:001", {"title": "商品4", "price": 4000, "read": False}),
        ]
        for key, data in records:
            code, _ = self._call(make_web_event("PUT", f"/web/apps/shop/records/{key}", data))
            self.assertEqual(code, 200)

        # prefix + order=desc + limit + cursor ページング
        seen: list[str] = []
        cursor = None
        while True:
            query = {"prefix": "item:", "order": "desc", "limit": "2"}
            if cursor:
                query["cursor"] = cursor
            code, body = self._call(make_web_event("GET", "/web/apps/shop/records", query=query))
            self.assertEqual(code, 200)
            seen.extend(x["key"] for x in body["items"])
            cursor = body["next_cursor"]
            if not cursor:
                break
        self.assertEqual(
            seen,
            [
                "item:2026-12-13:001",
                "item:2026-12-12:001",
                "item:2026-12-11:001",
                "item:2026-12-10:001",
            ],
        )

        # from / to 範囲検索 + fields 射影
        code_rng, body_rng = self._call(
            make_web_event(
                "GET",
                "/web/apps/shop/records",
                query={
                    "from": "item:2026-12-11:001",
                    "to": "item:2026-12-12:001",
                    "fields": "title,price",
                },
            )
        )
        self.assertEqual(code_rng, 200)
        self.assertEqual(
            [x["key"] for x in body_rng["items"]],
            ["item:2026-12-11:001", "item:2026-12-12:001"],
        )
        self.assertEqual(
            set(body_rng["items"][0].keys()),
            {"app_slug", "key", "title", "price"},
        )

        # バリデーションエラー（prefix と from 併用 / from > to / 不正 order / 別アプリ cursor）
        code_err1, _ = self._call(
            make_web_event(
                "GET",
                "/web/apps/shop/records",
                query={"prefix": "item:", "from": "item:2026-12-10:001"},
            )
        )
        self.assertEqual(code_err1, 400)

        code_err2, _ = self._call(
            make_web_event(
                "GET",
                "/web/apps/shop/records",
                query={"from": "item:2026-12-13:001", "to": "item:2026-12-10:001"},
            )
        )
        self.assertEqual(code_err2, 400)

        code_err3, _ = self._call(
            make_web_event("GET", "/web/apps/shop/records", query={"order": "invalid"})
        )
        self.assertEqual(code_err3, 400)

        # 別アプリへのカーソル流用は 400
        _, first_page = self._call(
            make_web_event("GET", "/web/apps/shop/records", query={"limit": "1"})
        )
        code_cross, _ = self._call(
            make_web_event(
                "GET",
                "/web/apps/other/records",
                query={"cursor": first_page["next_cursor"]},
            )
        )
        self.assertEqual(code_cross, 400)

    def test_list_default_limit_is_100(self) -> None:
        # 105 件作成し、limit 省略時に 100 件 + next_cursor が返ることを確認
        puts = [{"key": f"item:{i:03d}", "data": {"n": i}} for i in range(100)]
        code_b1, _ = self._call(
            make_web_event("POST", "/web/apps/bulk/records/batch", {"put": puts})
        )
        self.assertEqual(code_b1, 200)
        puts2 = [{"key": f"item:{i:03d}", "data": {"n": i}} for i in range(100, 105)]
        code_b2, _ = self._call(
            make_web_event("POST", "/web/apps/bulk/records/batch", {"put": puts2})
        )
        self.assertEqual(code_b2, 200)

        code_p1, page1 = self._call(make_web_event("GET", "/web/apps/bulk/records"))
        self.assertEqual(code_p1, 200)
        self.assertEqual(len(page1["items"]), 100)
        self.assertIsNotNone(page1["next_cursor"])

        code_p2, page2 = self._call(
            make_web_event(
                "GET", "/web/apps/bulk/records", query={"cursor": page1["next_cursor"]}
            )
        )
        self.assertEqual(code_p2, 200)
        self.assertEqual(len(page2["items"]), 5)
        self.assertIsNone(page2["next_cursor"])

    def test_patch_record_partial_update_and_upsert(self) -> None:
        # 未存在キーへの PATCH で upsert 作成
        code_new, body_new = self._call(
            make_web_event(
                "PATCH",
                "/web/apps/shop/records/item:001",
                {"title": "新作A", "read": False},
            )
        )
        self.assertEqual(code_new, 200)
        self.assertEqual(body_new["item"]["title"], "新作A")
        self.assertFalse(body_new["item"]["read"])
        created_at = body_new["item"]["created_at"]

        # 既存キーへの PATCH で指定属性のみ更新し、他属性と created_at を維持
        code_patch, body_patch = self._call(
            make_web_event(
                "PATCH",
                "/web/apps/shop/records/item:001",
                {"read": True},
            )
        )
        self.assertEqual(code_patch, 200)
        self.assertEqual(body_patch["item"]["title"], "新作A")
        self.assertTrue(body_patch["item"]["read"])
        self.assertEqual(body_patch["item"]["created_at"], created_at)
        self.assertNotEqual(body_patch["item"]["updated_at"], created_at)

        # 予約キーのみの PATCH は 400
        code_empty, _ = self._call(
            make_web_event(
                "PATCH",
                "/web/apps/shop/records/item:001",
                {"created_at": "2020-01-01T00:00:00Z"},
            )
        )
        self.assertEqual(code_empty, 400)

    def test_batch_write_and_batch_get(self) -> None:
        # 30 件（25 件チャンクをまたぐ）一括登録
        puts = [{"key": f"k:{i:02d}", "data": {"title": f"T{i}", "price": i * 100}} for i in range(30)]
        code_w, body_w = self._call(
            make_web_event("POST", "/web/apps/shop/records/batch", {"put": puts})
        )
        self.assertEqual(code_w, 200)
        self.assertEqual(body_w["put_count"], 30)
        self.assertEqual(body_w["deleted_count"], 0)

        # put と delete の混在
        code_mix, body_mix = self._call(
            make_web_event(
                "POST",
                "/web/apps/shop/records/batch",
                {
                    "put": [{"key": "k:99", "data": {"title": "T99", "price": 9900}}],
                    "delete": ["k:00", "k:01"],
                },
            )
        )
        self.assertEqual(code_mix, 200)
        self.assertEqual(body_mix["put_count"], 1)
        self.assertEqual(body_mix["deleted_count"], 2)

        # batch-get（順序維持 + missing_keys + fields 射影）
        code_g, body_g = self._call(
            make_web_event(
                "POST",
                "/web/apps/shop/records/batch-get",
                {"keys": ["k:99", "k:00", "k:02", "k:99"], "fields": ["title"]},
            )
        )
        self.assertEqual(code_g, 200)
        self.assertEqual([x["key"] for x in body_g["items"]], ["k:99", "k:02"])
        self.assertEqual(set(body_g["items"][0].keys()), {"app_slug", "key", "title"})
        self.assertEqual(body_g["missing_keys"], ["k:00"])

        # 重複キーは 400
        code_dup, _ = self._call(
            make_web_event(
                "POST",
                "/web/apps/shop/records/batch",
                {"put": [{"key": "k:02", "data": {"a": 1}}], "delete": ["k:02"]},
            )
        )
        self.assertEqual(code_dup, 400)

    def test_gzip_compression_for_large_response(self) -> None:
        # 1KB 以上のレスポンスで Accept-Encoding: gzip があるとき圧縮されること
        large_text = "あ" * 1000
        code_put, _ = self._call(
            make_web_event("PUT", "/web/apps/shop/records/big:1", {"desc": large_text})
        )
        self.assertEqual(code_put, 200)

        res_gz = app.lambda_handler(
            make_web_event(
                "GET",
                "/web/apps/shop/records/big:1",
                headers={"Accept-Encoding": "deflate, gzip, br"},
            ),
            None,
            ddb_client=self.ddb,
            table_name=self.table,
            now_fn=self._tick,
        )
        self.assertEqual(res_gz["statusCode"], 200)
        self.assertTrue(res_gz.get("isBase64Encoded"))
        self.assertEqual(res_gz["headers"].get("Content-Encoding"), "gzip")
        self.assertIn("Accept-Encoding", res_gz["headers"].get("Vary", ""))
        decoded = json.loads(gzip.decompress(base64.b64decode(res_gz["body"])).decode("utf-8"))
        self.assertEqual(decoded["item"]["desc"], large_text)

        # 小さいレスポンスは gzip 対象外
        code_small_put, _ = self._call(
            make_web_event("PUT", "/web/apps/shop/records/small:1", {"a": 1})
        )
        self.assertEqual(code_small_put, 200)
        res_small = app.lambda_handler(
            make_web_event(
                "GET",
                "/web/apps/shop/records/small:1",
                headers={"Accept-Encoding": "gzip"},
            ),
            None,
            ddb_client=self.ddb,
            table_name=self.table,
            now_fn=self._tick,
        )
        self.assertFalse(res_small.get("isBase64Encoded", False))
        self.assertNotIn("Content-Encoding", res_small["headers"])


if __name__ == "__main__":
    unittest.main()
