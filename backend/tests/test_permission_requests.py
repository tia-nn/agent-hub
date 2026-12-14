"""アプリ権限リクエストおよびエージェント権限管理 API の単体テスト。"""

from __future__ import annotations

import hashlib
import json
import unittest

import app
from fakes import (
    InMemoryDynamoDBClient,
    InMemorySSMClient,
    make_agent_event,
    make_web_event,
)

_PARAM_NAME = "/agent-hub/agent-tokens"


class PermissionRequestsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ddb = InMemoryDynamoDBClient()
        self.clock = [1700000000]
        self.initial_tokens = {
            "tokens": [
                {
                    "name": "antigravity",
                    "sha256": hashlib.sha256(b"tok-agy").hexdigest(),
                    "allowed_roles": ["shared"],
                    "allowed_apps": ["ideas"],
                    "deployable_apps": ["*"],
                },
                {
                    "name": "meta-muse",
                    "sha256": hashlib.sha256(b"tok-muse").hexdigest(),
                    "allowed_roles": ["shared", "secretary"],
                    "allowed_apps": ["ideas"],
                    "deployable_apps": [],
                },
            ]
        }
        self.ssm = InMemorySSMClient(
            {_PARAM_NAME: json.dumps(self.initial_tokens, ensure_ascii=False)}
        )

    def _tick(self) -> int:
        self.clock[0] += 10
        return self.clock[0]

    def _call(self, event: dict) -> tuple[int, dict]:
        res = app.lambda_handler(
            event,
            None,
            ddb_client=self.ddb,
            table_name="agent-hub-items",
            now_fn=self._tick,
            ssm_client=self.ssm,
            agent_tokens_param_name=_PARAM_NAME,
        )
        return res["statusCode"], json.loads(res["body"])

    def test_create_list_approve_and_ssm_update(self) -> None:
        # 1. エージェントが allowed_apps と deployable_apps を要求
        code, body = self._call(
            make_agent_event(
                "POST",
                "/agent/permission-requests",
                {
                    "app_slug": "habit-tracker",
                    "permissions": ["allowed_apps", "deployable_apps"],
                    "reason": "新規 PWA の記録 API とデプロイ権限が必要です",
                },
                agent_name="meta-muse",
                allowed_apps=["ideas"],
                deployable_apps=[],
            )
        )
        self.assertEqual(code, 201)
        req = body["item"]
        self.assertEqual(req["agent_name"], "meta-muse")
        self.assertEqual(req["app_slug"], "habit-tracker")
        self.assertEqual(req["permissions"], ["allowed_apps", "deployable_apps"])
        self.assertEqual(req["status"], "pending")
        req_id = req["id"]

        # 2. 同一内容の重複申請は 409 CONFLICT
        code_dup, body_dup = self._call(
            make_agent_event(
                "POST",
                "/agent/permission-requests",
                {"app_slug": "habit-tracker", "permissions": ["allowed_apps"]},
                agent_name="meta-muse",
                allowed_apps=["ideas"],
                deployable_apps=[],
            )
        )
        self.assertEqual(code_dup, 409)
        self.assertEqual(body_dup["error"]["details"]["existing_request_id"], req_id)

        # 3. 別エージェントは他者のリクエストを一覧・単体取得で見られない
        code_other_list, body_other_list = self._call(
            make_agent_event(
                "GET", "/agent/permission-requests", agent_name="antigravity"
            )
        )
        self.assertEqual(code_other_list, 200)
        self.assertEqual(body_other_list["items"], [])

        code_other_get, _ = self._call(
            make_agent_event(
                "GET", f"/agent/permission-requests/{req_id}", agent_name="antigravity"
            )
        )
        self.assertEqual(code_other_get, 403)

        # 4. 管理画面（/web）で承認（あえて allowed_apps のみ部分承認）
        code_app, body_app = self._call(
            make_web_event(
                "POST",
                f"/web/permission-requests/{req_id}/approve",
                {
                    "permissions": ["allowed_apps"],
                    "review_note": "まずデータ API のみ許可",
                },
            )
        )
        self.assertEqual(code_app, 200)
        self.assertEqual(body_app["item"]["status"], "approved")
        self.assertEqual(body_app["item"]["approved_permissions"], ["allowed_apps"])
        self.assertEqual(body_app["agent"]["allowed_apps"], ["ideas", "habit-tracker"])
        self.assertEqual(body_app["agent"]["deployable_apps"], [])
        self.assertNotIn("sha256", body_app["agent"])
        self.assertEqual(body_app["cache_ttl_seconds"], 360)

        # SSM の内容を確認（sha256 が破壊されず SecureString で上書きされていること）
        self.assertEqual(len(self.ssm.put_calls), 1)
        self.assertEqual(self.ssm.put_calls[0]["Type"], "SecureString")
        saved = json.loads(self.ssm.params[_PARAM_NAME])
        muse_entry = [t for t in saved["tokens"] if t["name"] == "meta-muse"][0]
        self.assertEqual(muse_entry["allowed_apps"], ["ideas", "habit-tracker"])
        self.assertEqual(muse_entry["deployable_apps"], [])
        self.assertEqual(
            muse_entry["sha256"], hashlib.sha256(b"tok-muse").hexdigest()
        )

        # 5. 二重承認は 409 CONFLICT
        code_again, _ = self._call(
            make_web_event("POST", f"/web/permission-requests/{req_id}/approve", {})
        )
        self.assertEqual(code_again, 409)

    def test_reject_does_not_modify_ssm(self) -> None:
        code, body = self._call(
            make_agent_event(
                "POST",
                "/agent/permission-requests",
                {"app_slug": "secret-app", "reason": "テスト"},
                agent_name="meta-muse",
                allowed_apps=["ideas"],
            )
        )
        self.assertEqual(code, 201)
        # permissions 省略時は ["allowed_apps"] が既定
        self.assertEqual(body["item"]["permissions"], ["allowed_apps"])
        req_id = body["item"]["id"]

        code_rej, body_rej = self._call(
            make_web_event(
                "POST",
                f"/web/permission-requests/{req_id}/reject",
                {"review_note": "不要なため却下"},
            )
        )
        self.assertEqual(code_rej, 200)
        self.assertEqual(body_rej["item"]["status"], "rejected")
        self.assertEqual(body_rej["item"]["review_note"], "不要なため却下")
        self.assertEqual(len(self.ssm.put_calls), 0)

    def test_guards_reserved_slug_and_already_granted(self) -> None:
        # 予約スラッグ hub は 403
        code_hub, _ = self._call(
            make_agent_event(
                "POST",
                "/agent/permission-requests",
                {"app_slug": "hub", "permissions": ["allowed_apps"]},
                agent_name="meta-muse",
            )
        )
        self.assertEqual(code_hub, 403)

        # 既に付与済みの権限要求は 409
        code_granted, _ = self._call(
            make_agent_event(
                "POST",
                "/agent/permission-requests",
                {"app_slug": "ideas", "permissions": ["allowed_apps"]},
                agent_name="meta-muse",
                allowed_apps=["ideas"],
            )
        )
        self.assertEqual(code_granted, 409)

        # ワイルドカード保持中の deployable_apps 要求も 409
        code_wild, _ = self._call(
            make_agent_event(
                "POST",
                "/agent/permission-requests",
                {"app_slug": "new-app", "permissions": ["deployable_apps"]},
                agent_name="antigravity",
                allowed_apps=["ideas"],
                deployable_apps=["*"],
            )
        )
        self.assertEqual(code_wild, 409)

        # /agent から approve / reject / agents は不可（404）
        code_agent_approve, _ = self._call(
            make_agent_event("POST", "/agent/permission-requests/preq-1/approve", {})
        )
        self.assertEqual(code_agent_approve, 404)

    def test_list_and_update_agent_apps(self) -> None:
        # GET /web/agents は sha256 を含めない
        code_list, body_list = self._call(make_web_event("GET", "/web/agents"))
        self.assertEqual(code_list, 200)
        self.assertEqual(len(body_list["agents"]), 2)
        for ag in body_list["agents"]:
            self.assertNotIn("sha256", ag)

        # PUT /web/agents/meta-muse/apps で権限更新（追加・取消）
        code_put, body_put = self._call(
            make_web_event(
                "PUT",
                "/web/agents/meta-muse/apps",
                {
                    "allowed_apps": ["ideas", "reading-log"],
                    "deployable_apps": ["reading-log"],
                },
            )
        )
        self.assertEqual(code_put, 200)
        self.assertEqual(body_put["agent"]["allowed_apps"], ["ideas", "reading-log"])
        self.assertEqual(body_put["agent"]["deployable_apps"], ["reading-log"])
        self.assertNotIn("sha256", body_put["agent"])

        # 予約スラッグ hub の設定は 400
        code_hub, _ = self._call(
            make_web_event(
                "PUT",
                "/web/agents/meta-muse/apps",
                {"deployable_apps": ["hub"]},
            )
        )
        self.assertEqual(code_hub, 400)

        # 両方未指定は 400、存在しないエージェントは 404
        code_empty, _ = self._call(
            make_web_event("PUT", "/web/agents/meta-muse/apps", {})
        )
        self.assertEqual(code_empty, 400)

        code_404, _ = self._call(
            make_web_event(
                "PUT",
                "/web/agents/unknown-agent/apps",
                {"allowed_apps": ["ideas"]},
            )
        )
        self.assertEqual(code_404, 404)

        # ワイルドカードと重複除去、かつ sha256 / allowed_roles が維持されること
        code_wild, body_wild = self._call(
            make_web_event(
                "PUT",
                "/web/agents/meta-muse/apps",
                {"allowed_apps": ["*", "ideas", "ideas"]},
            )
        )
        self.assertEqual(code_wild, 200)
        self.assertEqual(body_wild["agent"]["allowed_apps"], ["*", "ideas"])
        saved = json.loads(self.ssm.params[_PARAM_NAME])
        muse_entry = [t for t in saved["tokens"] if t["name"] == "meta-muse"][0]
        self.assertEqual(muse_entry["allowed_roles"], ["shared", "secretary"])
        self.assertEqual(
            muse_entry["sha256"], hashlib.sha256(b"tok-muse").hexdigest()
        )

    def test_channel_guards_pagination_and_edge_cases(self) -> None:
        # POST /web/permission-requests は 403 FORBIDDEN
        code_web_post, _ = self._call(
            make_web_event(
                "POST",
                "/web/permission-requests",
                {"app_slug": "new-app", "permissions": ["allowed_apps"]},
            )
        )
        self.assertEqual(code_web_post, 403)

        # agent がボディで他者 agent_name を偽装しても auth.principal に固定される
        req_ids: list[str] = []
        for idx in range(3):
            code, body = self._call(
                make_agent_event(
                    "POST",
                    "/agent/permission-requests",
                    {
                        "app_slug": f"app-{idx}",
                        "agent_name": "antigravity",
                        "permissions": ["allowed_apps"],
                    },
                    agent_name="meta-muse",
                    allowed_apps=["ideas"],
                )
            )
            self.assertEqual(code, 201)
            self.assertEqual(body["item"]["agent_name"], "meta-muse")
            req_ids.append(body["item"]["id"])

        # limit / cursor ページングと status / agent_name フィルタ
        code_p1, body_p1 = self._call(
            make_web_event(
                "GET",
                "/web/permission-requests",
                query={"limit": "2", "agent_name": "meta-muse", "status": "pending"},
            )
        )
        self.assertEqual(code_p1, 200)
        self.assertEqual(len(body_p1["items"]), 2)
        self.assertIsNotNone(body_p1["next_cursor"])

        code_p2, body_p2 = self._call(
            make_web_event(
                "GET",
                "/web/permission-requests",
                query={"limit": "2", "cursor": body_p1["next_cursor"]},
            )
        )
        self.assertEqual(code_p2, 200)
        self.assertEqual(len(body_p2["items"]), 1)
        self.assertIsNone(body_p2["next_cursor"])

        # ITEM# プレフィックスのカーソル混入は 400
        import base64

        bad_cursor = base64.urlsafe_b64encode(
            json.dumps(
                {
                    "PK": "ITEM#art-1",
                    "SK": "META",
                    "GSI1PK": "TYPE#permission_request",
                    "GSI1SK": "2026-01-01T00:00:00Z#art-1",
                }
            ).encode("ascii")
        ).decode("ascii").rstrip("=")
        code_bad_cur, _ = self._call(
            make_web_event(
                "GET", "/web/permission-requests", query={"cursor": bad_cursor}
            )
        )
        self.assertEqual(code_bad_cur, 400)

        # agent チャネルで agent_name クエリを指定しても他エージェント分は返さない
        code_agent_q, body_agent_q = self._call(
            make_agent_event(
                "GET",
                "/agent/permission-requests",
                query={"agent_name": "meta-muse"},
                agent_name="antigravity",
            )
        )
        self.assertEqual(code_agent_q, 200)
        self.assertEqual(body_agent_q["items"], [])

        # approve / reject の 404 と状態遷移後の 409
        code_404_app, _ = self._call(
            make_web_event("POST", "/web/permission-requests/preq-missing/approve", {})
        )
        self.assertEqual(code_404_app, 404)
        code_404_rej, _ = self._call(
            make_web_event("POST", "/web/permission-requests/preq-missing/reject", {})
        )
        self.assertEqual(code_404_rej, 404)

        # rejected 後の approve は 409、approved 後の reject は 409
        self._call(
            make_web_event("POST", f"/web/permission-requests/{req_ids[0]}/reject", {})
        )
        code_rej_then_app, _ = self._call(
            make_web_event("POST", f"/web/permission-requests/{req_ids[0]}/approve", {})
        )
        self.assertEqual(code_rej_then_app, 409)

        self._call(
            make_web_event("POST", f"/web/permission-requests/{req_ids[1]}/approve", {})
        )
        code_app_then_rej, _ = self._call(
            make_web_event("POST", f"/web/permission-requests/{req_ids[1]}/reject", {})
        )
        self.assertEqual(code_app_then_rej, 409)

        # キャッシュ TTL 窓（auth には未反映だが live SSM には既付与）での再申請は 409
        code_cache_window, _ = self._call(
            make_agent_event(
                "POST",
                "/agent/permission-requests",
                {"app_slug": "app-1", "permissions": ["allowed_apps"]},
                agent_name="meta-muse",
                allowed_apps=["ideas"],
            )
        )
        self.assertEqual(code_cache_window, 409)

    def test_ssm_failure_rolls_back_ddb_and_duplicate_agent_names_aggregated(self) -> None:
        # 1. 同一 name の複数トークン（ローテーション等）が GET /web/agents で集約されること
        tokens_doc = json.loads(self.ssm.params[_PARAM_NAME])
        tokens_doc["tokens"].append(
            {
                "name": "meta-muse",
                "sha256": hashlib.sha256(b"tok-muse-v2").hexdigest(),
                "allowed_roles": ["shared", "secretary"],
                "allowed_apps": ["diary"],
                "deployable_apps": ["diary"],
            }
        )
        self.ssm.params[_PARAM_NAME] = json.dumps(tokens_doc, ensure_ascii=False)

        code_list, body_list = self._call(make_web_event("GET", "/web/agents"))
        self.assertEqual(code_list, 200)
        names = [a["name"] for a in body_list["agents"]]
        self.assertEqual(names, ["antigravity", "meta-muse"])
        muse = [a for a in body_list["agents"] if a["name"] == "meta-muse"][0]
        self.assertEqual(muse["allowed_apps"], ["ideas", "diary"])
        self.assertEqual(muse["deployable_apps"], ["diary"])

        # 2. SSM 更新失敗時に DDB の status が pending へロールバックされること
        code_req, body_req = self._call(
            make_agent_event(
                "POST",
                "/agent/permission-requests",
                {"app_slug": "rollback-app", "permissions": ["allowed_apps"]},
                agent_name="meta-muse",
                allowed_apps=["ideas"],
            )
        )
        self.assertEqual(code_req, 201)
        req_id = body_req["item"]["id"]

        class FailingPutSSM(InMemorySSMClient):
            def put_parameter(self, **kwargs):
                raise RuntimeError("SSM outage")

        failing_ssm = FailingPutSSM(dict(self.ssm.params))
        res_fail = app.lambda_handler(
            make_web_event("POST", f"/web/permission-requests/{req_id}/approve", {}),
            None,
            ddb_client=self.ddb,
            table_name="agent-hub-items",
            now_fn=self._tick,
            ssm_client=failing_ssm,
            agent_tokens_param_name=_PARAM_NAME,
        )
        self.assertEqual(res_fail["statusCode"], 500)

        code_get, body_get = self._call(
            make_web_event("GET", f"/web/permission-requests/{req_id}")
        )
        self.assertEqual(code_get, 200)
        self.assertEqual(body_get["item"]["status"], "pending")


if __name__ == "__main__":
    unittest.main()
