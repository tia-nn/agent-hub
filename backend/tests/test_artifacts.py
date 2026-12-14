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
                    "role_scopes": ["shared"],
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
                {
                    "title": "管理画面 PWA（更新）",
                    "body_md": "# Updated",
                    "expected_version": 1,
                },
            )
        )
        self.assertEqual(code_put, 200)
        self.assertEqual(body_put["item"]["created_at"], created_at)
        self.assertEqual(body_put["item"]["title"], "管理画面 PWA（更新）")
        self.assertEqual(body_put["item"]["version"], 2)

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

        # shared のみトークンからは一覧に出ず、単体 GET も 403
        code_list, body_list = self._call(
            make_agent_event("GET", "/agent/artifacts", allowed_roles=["shared"])
        )
        self.assertEqual(code_list, 200)
        self.assertEqual(body_list["items"], [])

        code_get, _ = self._call(
            make_agent_event(
                "GET",
                "/agent/artifacts/art-uncensored-001",
                allowed_roles=["shared"],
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
                    "role_scopes": ["shared"],
                    "sensitivity": "invalid_level",
                },
            )
        )
        self.assertEqual(code_invalid, 400)

        # 廃止された role_scopes（coding）は 400
        code_invalid_role, _ = self._call(
            make_agent_event(
                "POST",
                "/agent/artifacts",
                {
                    "id": "art-invalid-role",
                    "title": "廃止ロール",
                    "author_agent": "antigravity",
                    "role_scopes": ["coding"],
                },
            )
        )
        self.assertEqual(code_invalid_role, 400)

    def _create(self, item_id: str, roles: list[str], body_md: str = "# body") -> None:
        code, _ = self._call(
            make_web_event(
                "POST",
                "/web/artifacts",
                {
                    "id": item_id,
                    "title": item_id,
                    "author_agent": "user",
                    "role_scopes": roles,
                    "body_md": body_md,
                },
            )
        )
        self.assertEqual(code, 201)

    def test_update_requires_expected_version_and_detects_conflict(self) -> None:
        self._create("art-lock-001", ["shared"])

        # expected_version 未指定は 400
        code_missing, _ = self._call(
            make_agent_event("PUT", "/agent/artifacts/art-lock-001", {"title": "x"})
        )
        self.assertEqual(code_missing, 400)

        code_ok, body_ok = self._call(
            make_agent_event(
                "PUT",
                "/agent/artifacts/art-lock-001",
                {"title": "更新 1", "expected_version": 1},
            )
        )
        self.assertEqual(code_ok, 200)
        self.assertEqual(body_ok["item"]["version"], 2)

        # 古い version で更新すると 409（current_version 付き）で、内容は上書きされない
        code_conflict, body_conflict = self._call(
            make_agent_event(
                "PUT",
                "/agent/artifacts/art-lock-001",
                {"title": "古い版からの上書き", "expected_version": 1},
            )
        )
        self.assertEqual(code_conflict, 409)
        self.assertEqual(body_conflict["error"]["details"]["current_version"], 2)
        _, body_get = self._call(make_agent_event("GET", "/agent/artifacts/art-lock-001"))
        self.assertEqual(body_get["item"]["title"], "更新 1")

    def test_concurrent_role_change_between_read_and_write_is_rejected(self) -> None:
        self._create("art-race-001", ["shared"])
        original_update = self.ddb.update_item

        def update_with_interleaved_update(**kwargs):
            # coding エージェントが読み取った直後に、Web から uncensored 専用へ変更されたとみなす
            self.ddb.update_item = original_update
            res = app.lambda_handler(
                make_web_event(
                    "PUT",
                    "/web/artifacts/art-race-001",
                    {"role_scopes": ["uncensored"], "expected_version": 1},
                ),
                None,
                ddb_client=self.ddb,
                table_name=self.table,
                now_fn=self._tick,
            )
            self.assertEqual(res["statusCode"], 200)
            return original_update(**kwargs)

        self.ddb.update_item = update_with_interleaved_update
        code, _ = self._call(
            make_agent_event(
                "PUT",
                "/agent/artifacts/art-race-001",
                {"body_md": "shared からの上書き", "expected_version": 1},
                allowed_roles=["shared"],
            )
        )
        self.assertEqual(code, 409)
        _, body_get = self._call(make_web_event("GET", "/web/artifacts/art-race-001"))
        self.assertEqual(body_get["item"]["role_scopes"], ["uncensored"])
        self.assertEqual(body_get["item"]["body_md"], "# body")

    def test_legacy_artifact_without_version_is_treated_as_version_1(self) -> None:
        self._create("art-legacy-001", ["shared"])
        key = ("ITEM#art-legacy-001", "META")
        del self.ddb.tables[self.table][key]["version"]

        code_conflict, _ = self._call(
            make_agent_event(
                "PUT",
                "/agent/artifacts/art-legacy-001",
                {"title": "x", "expected_version": 2},
            )
        )
        self.assertEqual(code_conflict, 409)

        code, body = self._call(
            make_agent_event(
                "PUT",
                "/agent/artifacts/art-legacy-001",
                {"title": "移行後", "expected_version": 1},
            )
        )
        self.assertEqual(code, 200)
        self.assertEqual(body["item"]["version"], 2)

    def test_list_omits_body_and_paginates_with_cursor(self) -> None:
        # 新しい順: 006, 005, ... 001。uncensored のものは shared トークンから見えない
        for i in range(1, 7):
            roles = ["uncensored"] if i in (2, 5) else ["shared"]
            self._create(f"art-page-{i:03d}", roles)

        seen: list[str] = []
        cursor = None
        pages = 0
        while True:
            query = {"limit": "2"}
            if cursor:
                query["cursor"] = cursor
            code, body = self._call(
                make_agent_event(
                    "GET", "/agent/artifacts", query=query, allowed_roles=["shared"]
                )
            )
            self.assertEqual(code, 200)
            pages += 1
            for item in body["items"]:
                self.assertNotIn("body_md", item)
                self.assertIn("version", item)
            seen.extend(item["id"] for item in body["items"])
            cursor = body["next_cursor"]
            if not cursor:
                break

        self.assertEqual(
            seen, ["art-page-006", "art-page-004", "art-page-003", "art-page-001"]
        )
        self.assertEqual(pages, 2)

    def test_list_rejects_invalid_limit_and_cursor(self) -> None:
        for query in ({"limit": "0"}, {"limit": "101"}, {"limit": "abc"}, {"cursor": "!!"}):
            code, _ = self._call(make_web_event("GET", "/web/artifacts", query=query))
            self.assertEqual(code, 400, query)

        # 他種別（memory）のパーティションを指すカーソルは受け付けない
        import base64

        forged = base64.urlsafe_b64encode(
            json.dumps(
                {
                    "PK": "ITEM#x",
                    "SK": "META",
                    "GSI1PK": "TYPE#memory",
                    "GSI1SK": "2026#x",
                }
            ).encode()
        ).decode().rstrip("=")
        code, _ = self._call(
            make_web_event("GET", "/web/artifacts", query={"cursor": forged})
        )
        self.assertEqual(code, 400)


if __name__ == "__main__":
    unittest.main()
