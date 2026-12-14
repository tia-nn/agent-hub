"""Artifact の更新手順書（update_guide_id と GET .../update-guide）の単体テスト。"""

from __future__ import annotations

import json
import unittest

import app
from common.ddb import to_ddb_item
from fakes import InMemoryDynamoDBClient, make_agent_event, make_web_event

_GUIDE_ID = "art-guide-001"
_TARGET_ID = "art-target-001"


class ArtifactUpdateGuideTests(unittest.TestCase):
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

    def _create(self, payload: dict, **event_kwargs: object) -> tuple[int, dict]:
        base: dict = {
            "title": "タイトル",
            "author_agent": "antigravity",
            "artifact_kind": "doc",
        }
        base.update(payload)
        return self._call(make_agent_event("POST", "/agent/artifacts", base, **event_kwargs))

    def _create_guide(self, role_scopes: list[str], **overrides: object) -> None:
        payload: dict = {
            "id": _GUIDE_ID,
            "title": "週次レポートの更新手順",
            "role_scopes": role_scopes,
            "body_md": "# 更新手順\n\n1. 先週分を集計する",
        }
        payload.update(overrides)
        code, body = self._create(payload, allowed_roles=["shared", "secretary", "coding"])
        self.assertEqual(code, 201, body)

    def _create_target(self, role_scopes: list[str], **overrides: object) -> tuple[int, dict]:
        payload: dict = {
            "id": _TARGET_ID,
            "title": "週次レポート",
            "role_scopes": role_scopes,
            "body_md": "# 週次レポート",
            "update_guide_id": _GUIDE_ID,
        }
        payload.update(overrides)
        return self._create(payload)

    def _put(self, item_id: str, body: dict) -> tuple[int, dict]:
        return self._call(make_agent_event("PUT", f"/agent/artifacts/{item_id}", body))

    def _get_guide(self, **event_kwargs: object) -> tuple[int, dict]:
        return self._call(
            make_agent_event("GET", f"/agent/artifacts/{_TARGET_ID}/update-guide", **event_kwargs)
        )

    def test_link_on_create_and_show_in_get_and_list(self) -> None:
        self._create_guide(["shared", "coding"])
        code, body = self._create_target(["coding"])
        self.assertEqual(code, 201, body)
        self.assertEqual(body["item"]["update_guide_id"], _GUIDE_ID)

        _, got = self._call(make_agent_event("GET", f"/agent/artifacts/{_TARGET_ID}"))
        self.assertEqual(got["item"]["update_guide_id"], _GUIDE_ID)

        # 一覧はメタデータとして紐づけを返すため、手順書を持つ Artifact を一覧から拾える
        _, listed = self._call(make_agent_event("GET", "/agent/artifacts"))
        by_id = {entry["id"]: entry for entry in listed["items"]}
        self.assertEqual(by_id[_TARGET_ID]["update_guide_id"], _GUIDE_ID)
        self.assertNotIn("update_guide_id", by_id[_GUIDE_ID])

    def test_link_validation_on_create(self) -> None:
        cases = [
            # (名前, 手順書の作り方, 対象の上書き, 期待ステータス, メッセージに含む語)
            ("自分自身", None, {"update_guide_id": _TARGET_ID}, 400, "自分自身"),
            ("存在しない", None, {}, 400, "見つかりません"),
            ("ID の形式不正", None, {"update_guide_id": "../x"}, 400, "update_guide_id"),
            (
                "手順書が pwa",
                {"artifact_kind": "pwa", "app_slug": "guide-app", "role_scopes": ["coding"]},
                {},
                400,
                "doc",
            ),
            # 対象を読める shared のエージェントが手順書を読めなくなるため拒否する
            ("手順書のロール不足", {"role_scopes": ["coding"]}, {"role_scopes": ["shared", "coding"]}, 400, "shared"),
            ("手順書を読めない", {"role_scopes": ["secretary"]}, {}, 403, "参照する権限"),
        ]
        for name, guide, target_overrides, expected_code, expected_text in cases:
            with self.subTest(name=name):
                self.setUp()
                if guide is not None:
                    self._create_guide(**guide)
                code, body = self._create_target(
                    target_overrides.pop("role_scopes", ["coding"]), **target_overrides
                )
                self.assertEqual(code, expected_code, body)
                self.assertIn(expected_text, body["error"]["message"])
                self.assertEqual(
                    self.ddb.tables[self.table].get((f"ITEM#{_TARGET_ID}", "META")), None
                )

    def test_update_keeps_link_when_omitted_and_unlinks_with_null(self) -> None:
        self._create_guide(["coding"])
        self._create_target(["coding"])

        code, body = self._put(_TARGET_ID, {"expected_version": 1, "title": "改題"})
        self.assertEqual(code, 200, body)
        self.assertEqual(body["item"]["update_guide_id"], _GUIDE_ID)

        code, body = self._put(_TARGET_ID, {"expected_version": 2, "update_guide_id": None})
        self.assertEqual(code, 200, body)
        self.assertNotIn("update_guide_id", body["item"])

        code, body = self._put(_TARGET_ID, {"expected_version": 3, "update_guide_id": _GUIDE_ID})
        self.assertEqual(code, 200, body)
        self.assertEqual(body["item"]["update_guide_id"], _GUIDE_ID)

    def test_update_rejects_role_change_not_covered_by_guide(self) -> None:
        self._create_guide(["coding"])
        self._create_target(["coding"])

        code, body = self._put(
            _TARGET_ID, {"expected_version": 1, "role_scopes": ["shared", "coding"]}
        )
        self.assertEqual(code, 400, body)
        self.assertIn("shared", body["error"]["message"])

    def test_update_is_not_blocked_by_guide_changed_later(self) -> None:
        self._create_guide(["shared", "coding"])
        self._create_target(["shared", "coding"])
        # 紐づけ後に手順書側のロールを狭める
        code, _ = self._put(_GUIDE_ID, {"expected_version": 1, "role_scopes": ["coding"]})
        self.assertEqual(code, 200)

        # 紐づけもロールも変えない更新は通す（問題は取得 API で検出する）
        code, body = self._put(_TARGET_ID, {"expected_version": 1, "title": "改題"})
        self.assertEqual(code, 200, body)

    def test_get_update_guide_returns_target_and_guide(self) -> None:
        self._create_guide(["shared", "coding"])
        self._create_target(["coding"])

        for event in (
            make_agent_event("GET", f"/agent/artifacts/{_TARGET_ID}/update-guide"),
            make_web_event("GET", f"/web/artifacts/{_TARGET_ID}/update-guide"),
        ):
            with self.subTest(path=event["rawPath"]):
                code, body = self._call(event)
                self.assertEqual(code, 200, body)
                self.assertEqual(body["target"]["id"], _TARGET_ID)
                self.assertEqual(body["target"]["body_md"], "# 週次レポート")
                self.assertEqual(body["target"]["version"], 1)
                self.assertEqual(body["guide"]["id"], _GUIDE_ID)
                self.assertEqual(body["guide"]["body_md"], "# 更新手順\n\n1. 先週分を集計する")
                self.assertEqual(body["guide"]["files"], [])
                self.assertNotIn("PK", body["guide"])

    def test_get_update_guide_errors(self) -> None:
        def no_guide_set() -> None:
            self._create_guide(["coding"])
            self._create_target(["coding"], update_guide_id=None)

        def dangling_guide() -> None:
            # 紐づけ後に手順書が消えた状態（削除 API は無いため直接作る）
            self._create_guide(["coding"])
            self._create_target(["coding"])
            del self.ddb.tables[self.table][(f"ITEM#{_GUIDE_ID}", "META")]

        def guide_roles_narrowed() -> None:
            self._create_guide(["shared", "coding"])
            self._create_target(["shared", "coding"])
            self._put(_GUIDE_ID, {"expected_version": 1, "role_scopes": ["coding"]})

        def guide_became_pwa() -> None:
            self._create_guide(["coding"])
            self._create_target(["coding"])
            self._put(
                _GUIDE_ID,
                {"expected_version": 1, "artifact_kind": "pwa", "app_slug": "guide-app"},
            )

        def target_unreadable() -> None:
            self._create(
                {"id": _TARGET_ID, "role_scopes": ["secretary"]},
                allowed_roles=["secretary"],
            )

        def guide_unreadable() -> None:
            # 書き込み可能なロールで作った紐づけを、手順書を読めないトークンで取得する
            self._create_guide(["shared", "secretary"])
            self.ddb.put_item(
                TableName=self.table,
                Item=to_ddb_item(
                    {
                        "PK": f"ITEM#{_TARGET_ID}",
                        "SK": "META",
                        "id": _TARGET_ID,
                        "type": "artifact",
                        "title": "t",
                        "role_scopes": ["coding"],
                        "update_guide_id": _GUIDE_ID,
                    }
                ),
            )

        cases = [
            ("手順書なし", no_guide_set, {}, 404, "NOT_FOUND", None),
            ("手順書が消えた", dangling_guide, {}, 404, "NOT_FOUND", None),
            ("手順書のロールが狭まった", guide_roles_narrowed, {}, 422, "UPDATE_GUIDE_UNSAFE", ["shared"]),
            ("手順書が pwa になった", guide_became_pwa, {}, 422, "UPDATE_GUIDE_UNSAFE", None),
            ("対象を読めない", target_unreadable, {}, 403, "FORBIDDEN", None),
            ("手順書を読めない", guide_unreadable, {"allowed_roles": ["coding"]}, 403, "FORBIDDEN", None),
        ]
        for name, arrange, event_kwargs, expected_code, expected_error, missing in cases:
            with self.subTest(name=name):
                self.setUp()
                arrange()
                code, body = self._get_guide(**event_kwargs)
                self.assertEqual(code, expected_code, body)
                self.assertEqual(body["error"]["code"], expected_error)
                if missing is not None:
                    self.assertEqual(body["error"]["details"]["missing_roles"], missing)


if __name__ == "__main__":
    unittest.main()
