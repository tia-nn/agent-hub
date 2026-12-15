"""実 boto3 クライアント + moto による DynamoDB / SSM 統合テスト。"""

from __future__ import annotations

import hashlib
import json
import unittest

try:
    import boto3
    from moto import mock_aws

    HAS_MOTO = True
except ImportError:
    HAS_MOTO = False

    def mock_aws(obj):  # type: ignore[no-redef]
        return obj


import app
import authorizer
from common.ddb import from_ddb_item, to_ddb_item
from fakes import InMemoryCloudFrontClient, make_agent_event, make_web_event
from handlers.memories import HISTORY_TTL_SECONDS

_AWS_KWARGS = {
    "region_name": "ap-northeast-1",
    "aws_access_key_id": "testing",
    "aws_secret_access_key": "testing",
    "aws_session_token": "testing",
}
_TABLE_NAME = "agent-hub-items"


def _create_table(ddb: object) -> None:
    """設計どおりのシングルテーブル（PK/SK + GSI1）を作成する。"""
    ddb.create_table(  # type: ignore[attr-defined]
        TableName=_TABLE_NAME,
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[
            {"AttributeName": "PK", "AttributeType": "S"},
            {"AttributeName": "SK", "AttributeType": "S"},
            {"AttributeName": "GSI1PK", "AttributeType": "S"},
            {"AttributeName": "GSI1SK", "AttributeType": "S"},
        ],
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
        GlobalSecondaryIndexes=[
            {
                "IndexName": "GSI1",
                "KeySchema": [
                    {"AttributeName": "GSI1PK", "KeyType": "HASH"},
                    {"AttributeName": "GSI1SK", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
    )


@unittest.skipUnless(HAS_MOTO, "boto3 と moto がインストールされていません")
@mock_aws
class MotoIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        authorizer.clear_cache()
        self.clock = [1700000000]

    def _tick(self) -> int:
        self.clock[0] += 10
        return self.clock[0]

    def _call_app(self, ddb: object, event: dict) -> tuple[int, dict]:
        res = app.lambda_handler(
            event, None, ddb_client=ddb, table_name=_TABLE_NAME, now_fn=self._tick
        )
        return res["statusCode"], json.loads(res["body"])

    def test_authorizer_with_real_ssm(self) -> None:
        ssm = boto3.client("ssm", **_AWS_KWARGS)
        token = "real-ssm-agent-token-001"
        ssm.put_parameter(
            Name="/agent-hub/agent-tokens",
            Type="SecureString",
            Value=json.dumps(
                {
                    "tokens": [
                        {
                            "name": "antigravity",
                            "sha256": hashlib.sha256(token.encode()).hexdigest(),
                            "allowed_roles": ["shared"],
                            "allowed_apps": ["ideas"],
                        }
                    ]
                }
            ),
        )

        ok = authorizer.lambda_handler(
            {"headers": {"Authorization": f"Bearer {token}"}},
            None,
            ssm_client=ssm,
            now_fn=lambda: 1000.0,
        )
        self.assertTrue(ok["isAuthorized"])
        self.assertEqual(ok["context"]["agent_name"], "antigravity")

        ng = authorizer.lambda_handler(
            {"headers": {"Authorization": "Bearer invalid-token"}},
            None,
            ssm_client=ssm,
            now_fn=lambda: 1000.0,
        )
        self.assertFalse(ng["isAuthorized"])

    def test_memories_transaction_rollback_and_race_condition(self) -> None:
        ddb = boto3.client("dynamodb", **_AWS_KWARGS)
        _create_table(ddb)

        # 1. 新規作成
        code1, body1 = self._call_app(
            ddb,
            make_agent_event(
                "POST",
                "/agent/memories",
                {
                    "id": "mem-moto-001",
                    "title": "moto テスト方針",
                    "author_agent": "antigravity",
                    "role_scopes": ["shared"],
                    "tier": "core",
                    "body_md": "# initial",
                },
            ),
        )
        self.assertEqual(code1, 201)
        self.assertEqual(body1["item"]["version"], 1)

        # 2. 重複 POST で実 ConditionalCheckFailedException -> 409
        code_dup, _ = self._call_app(
            ddb,
            make_agent_event(
                "POST",
                "/agent/memories",
                {
                    "id": "mem-moto-001",
                    "title": "重複",
                    "author_agent": "antigravity",
                    "role_scopes": ["shared"],
                },
            ),
        )
        self.assertEqual(code_dup, 409)

        # 3. PUT 更新 -> 実 TransactWriteItems で version=2 ＆ VER#000001 退避
        code2, body2 = self._call_app(
            ddb,
            make_agent_event(
                "PUT",
                "/agent/memories/mem-moto-001",
                {"expected_version": 1, "body_md": "# second"},
            ),
        )
        self.assertEqual(code2, 200)
        self.assertEqual(body2["item"]["version"], 2)

        # VER#000001 の TTL と GSI1 非混入を実テーブルで確認
        ver1_res = ddb.get_item(
            TableName=_TABLE_NAME,
            Key=to_ddb_item({"PK": "ITEM#mem-moto-001", "SK": "VER#000001"}),
        )
        ver1 = from_ddb_item(ver1_res["Item"])
        self.assertNotIn("GSI1PK", ver1)
        self.assertGreaterEqual(ver1["ttl"], self.clock[0] + HISTORY_TTL_SECONDS - 10)

        # GSI1 一覧で 1 件のみ取得されること
        code_list, body_list = self._call_app(ddb, make_web_event("GET", "/web/memories"))
        self.assertEqual(code_list, 200)
        self.assertEqual(len(body_list["items"]), 1)
        self.assertEqual(body_list["items"][0]["version"], 2)

        # 4. 古い expected_version 指定で 409
        code_stale, _ = self._call_app(
            ddb,
            make_agent_event(
                "PUT",
                "/agent/memories/mem-moto-001",
                {"expected_version": 1, "body_md": "# stale"},
            ),
        )
        self.assertEqual(code_stale, 409)

        # 5. 非破壊ロールバック（v1 を v3 として復元）
        code_vers, body_vers = self._call_app(
            ddb, make_web_event("GET", "/web/memories/mem-moto-001/versions")
        )
        self.assertEqual(code_vers, 200)
        self.assertEqual([v["version"] for v in body_vers["items"]], [1])

        code_rb, body_rb = self._call_app(
            ddb,
            make_web_event(
                "POST",
                "/web/memories/mem-moto-001/rollback",
                {"target_version": 1, "expected_version": 2},
            ),
        )
        self.assertEqual(code_rb, 200)
        self.assertEqual(body_rb["item"]["version"], 3)
        self.assertEqual(body_rb["item"]["body_md"], "# initial")

        # 6. トランザクション実行直前の並行更新競合（実 TransactionCanceledException -> 409）
        class RaceInjectingClient:
            def __init__(self, inner: object) -> None:
                self._inner = inner

            def __getattr__(self, name: str) -> object:
                return getattr(self._inner, name)

            def transact_write_items(self, **kwargs: object) -> object:
                # 直前に別リクエストが version を 99 に更新した状況を再現する
                meta = self._inner.get_item(  # type: ignore[attr-defined]
                    TableName=_TABLE_NAME,
                    Key=to_ddb_item({"PK": "ITEM#mem-moto-001", "SK": "META"}),
                )["Item"]
                plain = from_ddb_item(meta)
                plain["version"] = 99
                self._inner.put_item(  # type: ignore[attr-defined]
                    TableName=_TABLE_NAME, Item=to_ddb_item(plain)
                )
                return self._inner.transact_write_items(**kwargs)  # type: ignore[attr-defined]

        code_race, _ = self._call_app(
            RaceInjectingClient(ddb),
            make_agent_event(
                "PUT",
                "/agent/memories/mem-moto-001",
                {"expected_version": 3, "body_md": "# race"},
            ),
        )
        self.assertEqual(code_race, 409)

    def test_artifacts_and_app_records_with_real_dynamodb(self) -> None:
        ddb = boto3.client("dynamodb", **_AWS_KWARGS)
        _create_table(ddb)

        # Artifact 登録（role_scopes 未指定は 400、明示指定で 201）
        code_missing_role, _ = self._call_app(
            ddb,
            make_agent_event(
                "POST",
                "/agent/artifacts",
                {
                    "id": "art-moto-missing-role",
                    "title": "ロール未指定",
                    "author_agent": "antigravity",
                },
            ),
        )
        self.assertEqual(code_missing_role, 400)

        code_art, body_art = self._call_app(
            ddb,
            make_agent_event(
                "POST",
                "/agent/artifacts",
                {
                    "id": "art-moto-001",
                    "title": "アイデアメモ PWA",
                    "author_agent": "antigravity",
                    "role_scopes": ["shared"],
                    "artifact_kind": "pwa",
                    "app_slug": "ideas",
                },
            ),
        )
        self.assertEqual(code_art, 201)
        self.assertEqual(body_art["item"]["role_scopes"], ["shared"])
        self.assertEqual(body_art["item"]["version"], 1)

        # 楽観ロック: 正しい expected_version で更新でき、古い版からの更新は条件式で 409
        code_upd, body_upd = self._call_app(
            ddb,
            make_agent_event(
                "PUT",
                "/agent/artifacts/art-moto-001",
                {"title": "更新後", "expected_version": 1},
            ),
        )
        self.assertEqual(code_upd, 200)
        self.assertEqual(body_upd["item"]["version"], 2)
        code_stale, _ = self._call_app(
            ddb,
            make_agent_event(
                "PUT",
                "/agent/artifacts/art-moto-001",
                {"title": "古い版", "expected_version": 1},
            ),
        )
        self.assertEqual(code_stale, 409)

        # version 属性を持たない旧データも version 1 として条件付き更新できる
        ddb.update_item(
            TableName=_TABLE_NAME,
            Key=to_ddb_item({"PK": "ITEM#art-moto-001", "SK": "META"}),
            UpdateExpression="REMOVE version",
        )
        code_legacy, body_legacy = self._call_app(
            ddb,
            make_agent_event(
                "PUT",
                "/agent/artifacts/art-moto-001",
                {"title": "旧データ更新", "expected_version": 1},
            ),
        )
        self.assertEqual(code_legacy, 200)
        self.assertEqual(body_legacy["item"]["version"], 2)

        # 一覧のカーソルページング（実 DynamoDB の Limit / ExclusiveStartKey 挙動で検証）
        for i in range(1, 5):
            roles = ["uncensored"] if i == 2 else ["shared"]
            code_c, _ = self._call_app(
                ddb,
                make_web_event(
                    "POST",
                    "/web/artifacts",
                    {
                        "id": f"art-moto-page-{i}",
                        "title": f"page {i}",
                        "author_agent": "user",
                        "role_scopes": roles,
                        "body_md": "# 本文",
                    },
                ),
            )
            self.assertEqual(code_c, 201)

        seen: list[str] = []
        cursor = None
        while True:
            query = {"limit": "2"}
            if cursor:
                query["cursor"] = cursor
            code_l, body_l = self._call_app(
                ddb,
                make_agent_event(
                    "GET", "/agent/artifacts", query=query, allowed_roles=["shared"]
                ),
            )
            self.assertEqual(code_l, 200)
            self.assertTrue(all("body_md" not in x for x in body_l["items"]))
            seen.extend(x["id"] for x in body_l["items"])
            cursor = body_l["next_cursor"]
            if not cursor:
                break
        self.assertEqual(
            seen,
            ["art-moto-page-4", "art-moto-page-3", "art-moto-page-1", "art-moto-001"],
        )

        # AppRecords CRUD と allowed_apps 遮断
        code_put, _ = self._call_app(
            ddb,
            make_agent_event(
                "PUT",
                "/agent/apps/ideas/records/idea-1",
                {"title": "moto 統合テスト", "status": "open"},
                allowed_apps=["ideas"],
            ),
        )
        self.assertEqual(code_put, 200)

        code_forbid, _ = self._call_app(
            ddb,
            make_agent_event(
                "GET", "/agent/apps/diary/records", allowed_apps=["ideas"]
            ),
        )
        self.assertEqual(code_forbid, 403)

        code_del, body_del = self._call_app(
            ddb,
            make_agent_event(
                "DELETE",
                "/agent/apps/ideas/records/idea-1",
                allowed_apps=["ideas"],
            ),
        )
        self.assertEqual(code_del, 200)
        self.assertTrue(body_del["deleted"])

        code_del_again, _ = self._call_app(
            ddb,
            make_agent_event(
                "DELETE",
                "/agent/apps/ideas/records/idea-1",
                allowed_apps=["ideas"],
            ),
        )
        self.assertEqual(code_del_again, 404)

    def test_app_records_extensions_with_real_dynamodb(self) -> None:
        ddb = boto3.client("dynamodb", **_AWS_KWARGS)
        _create_table(ddb)

        # 1. BatchWriteItem（コロン入りキー + 30件チャンク分割）
        puts = [
            {"key": f"item:2026-12-{i:02d}:001", "data": {"title": f"新作{i}", "read": False}}
            for i in range(1, 28)
        ]
        puts.append({"key": "config:shops", "data": {"shops": ["store-a"]}})
        code_bw, body_bw = self._call_app(
            ddb,
            make_agent_event(
                "POST",
                "/agent/apps/shop/records/batch",
                {"put": puts},
                allowed_apps=["shop"],
            ),
        )
        self.assertEqual(code_bw, 200)
        self.assertEqual(body_bw["put_count"], 28)

        # 2. prefix + order=desc + limit + cursor + fields（実 DynamoDB Query）
        code_q1, body_q1 = self._call_app(
            ddb,
            make_web_event(
                "GET",
                "/web/apps/shop/records",
                query={"prefix": "item:", "order": "desc", "limit": "5", "fields": "title"},
            ),
        )
        self.assertEqual(code_q1, 200)
        self.assertEqual(len(body_q1["items"]), 5)
        self.assertEqual(body_q1["items"][0]["key"], "item:2026-12-27:001")
        self.assertEqual(set(body_q1["items"][0].keys()), {"app_slug", "key", "title"})
        self.assertIsNotNone(body_q1["next_cursor"])

        code_q2, body_q2 = self._call_app(
            ddb,
            make_web_event(
                "GET",
                "/web/apps/shop/records",
                query={
                    "prefix": "item:",
                    "order": "desc",
                    "limit": "5",
                    "cursor": body_q1["next_cursor"],
                },
            ),
        )
        self.assertEqual(code_q2, 200)
        self.assertEqual(body_q2["items"][0]["key"], "item:2026-12-22:001")

        # 3. from / to 範囲検索（実 DynamoDB BETWEEN）
        code_rng, body_rng = self._call_app(
            ddb,
            make_web_event(
                "GET",
                "/web/apps/shop/records",
                query={"from": "item:2026-12-10:001", "to": "item:2026-12-12:001"},
            ),
        )
        self.assertEqual(code_rng, 200)
        self.assertEqual(
            [x["key"] for x in body_rng["items"]],
            ["item:2026-12-10:001", "item:2026-12-11:001", "item:2026-12-12:001"],
        )

        # 4. PATCH 部分更新（実 DynamoDB UpdateItem + if_not_exists + ALL_NEW）
        code_p, body_p = self._call_app(
            ddb,
            make_web_event(
                "PATCH",
                "/web/apps/shop/records/item:2026-12-27:001",
                {"read": True},
            ),
        )
        self.assertEqual(code_p, 200)
        self.assertEqual(body_p["item"]["title"], "新作27")
        self.assertTrue(body_p["item"]["read"])

        # 5. BatchGetItem（存在キー + 未存在キー + fields 射影）
        code_bg, body_bg = self._call_app(
            ddb,
            make_web_event(
                "POST",
                "/web/apps/shop/records/batch-get",
                {
                    "keys": ["item:2026-12-27:001", "item:9999-99-99:001", "config:shops"],
                    "fields": ["title", "read", "shops"],
                },
            ),
        )
        self.assertEqual(code_bg, 200)
        self.assertEqual(
            [x["key"] for x in body_bg["items"]],
            ["item:2026-12-27:001", "config:shops"],
        )
        self.assertTrue(body_bg["items"][0]["read"])
        self.assertEqual(body_bg["missing_keys"], ["item:9999-99-99:001"])

    def test_app_bundles_with_real_s3(self) -> None:
        s3 = boto3.client("s3", **_AWS_KWARGS)
        cf = InMemoryCloudFrontClient()
        bucket = "agent-hub-moto-web"
        s3.create_bucket(
            Bucket=bucket,
            CreateBucketConfiguration={"LocationConstraint": "ap-northeast-1"},
        )

        # 1. デプロイ（DDB クライアント未指定でも動作することを確認）
        res_put = app.lambda_handler(
            make_agent_event(
                "PUT",
                "/agent/apps/moto-app/bundle",
                body={
                    "files": {
                        "index.html": "<!doctype html><h1>Moto</h1>",
                        "app.js": "console.log('ok');",
                    }
                },
                deployable_apps=["moto-app"],
            ),
            None,
            s3_client=s3,
            cf_client=cf,
            web_bucket=bucket,
            distribution_id="EMOTO123",
            now_fn=self._tick,
        )
        self.assertEqual(res_put["statusCode"], 200)

        # 実 S3 オブジェクトの ContentType と CacheControl を確認
        obj = s3.get_object(Bucket=bucket, Key="apps/moto-app/index.html")
        self.assertEqual(obj["ContentType"], "text/html; charset=utf-8")
        self.assertEqual(obj["CacheControl"], "no-cache")

        # 2. 存在しない単一ファイル取得で実 NoSuchKey -> 404
        res_404 = app.lambda_handler(
            make_agent_event(
                "GET",
                "/agent/apps/moto-app/bundle/missing.js",
                deployable_apps=["moto-app"],
            ),
            None,
            s3_client=s3,
            web_bucket=bucket,
        )
        self.assertEqual(res_404["statusCode"], 404)

        # 3. 削除後に S3 が空になること
        res_del = app.lambda_handler(
            make_agent_event(
                "DELETE",
                "/agent/apps/moto-app/bundle",
                deployable_apps=["moto-app"],
            ),
            None,
            s3_client=s3,
            cf_client=cf,
            web_bucket=bucket,
            distribution_id="EMOTO123",
            now_fn=self._tick,
        )
        self.assertEqual(res_del["statusCode"], 200)
        listed = s3.list_objects_v2(Bucket=bucket, Prefix="apps/moto-app/")
        self.assertEqual(listed.get("Contents", []), [])

    def test_permission_request_approve_updates_real_ssm_and_authorizer(self) -> None:
        ddb = boto3.client("dynamodb", **_AWS_KWARGS)
        ssm = boto3.client("ssm", **_AWS_KWARGS)
        _create_table(ddb)

        token = "real-ssm-muse-token-001"
        ssm.put_parameter(
            Name="/agent-hub/agent-tokens",
            Type="SecureString",
            Value=json.dumps(
                {
                    "tokens": [
                        {
                            "name": "meta-muse",
                            "sha256": hashlib.sha256(token.encode()).hexdigest(),
                            "allowed_roles": ["shared", "secretary"],
                            "allowed_apps": ["ideas"],
                            "deployable_apps": [],
                        }
                    ]
                }
            ),
        )

        # 1. エージェントから新規アプリ権限リクエスト
        res_req = app.lambda_handler(
            make_agent_event(
                "POST",
                "/agent/permission-requests",
                {
                    "app_slug": "habit-log",
                    "permissions": ["allowed_apps", "deployable_apps"],
                    "reason": "習慣トラッカー連携用",
                },
                agent_name="meta-muse",
                allowed_apps=["ideas"],
                deployable_apps=[],
            ),
            None,
            ddb_client=ddb,
            table_name=_TABLE_NAME,
            now_fn=self._tick,
            ssm_client=ssm,
        )
        self.assertEqual(res_req["statusCode"], 201)
        req_id = json.loads(res_req["body"])["item"]["id"]

        # 2. 管理画面から承認（実 SSM SecureString が更新される）
        res_approve = app.lambda_handler(
            make_web_event("POST", f"/web/permission-requests/{req_id}/approve", {}),
            None,
            ddb_client=ddb,
            table_name=_TABLE_NAME,
            now_fn=self._tick,
            ssm_client=ssm,
        )
        self.assertEqual(res_approve["statusCode"], 200)
        approved_body = json.loads(res_approve["body"])
        self.assertEqual(approved_body["item"]["status"], "approved")
        self.assertEqual(
            approved_body["agent"]["allowed_apps"], ["ideas", "habit-log"]
        )
        self.assertEqual(approved_body["agent"]["deployable_apps"], ["habit-log"])

        # 3. キャッシュクリア後の Authorizer が新権限を返すこと
        authorizer.clear_cache()
        auth_res = authorizer.lambda_handler(
            {"headers": {"Authorization": f"Bearer {token}"}},
            None,
            ssm_client=ssm,
            now_fn=lambda: 2000.0,
        )
        self.assertTrue(auth_res["isAuthorized"])
        self.assertEqual(
            json.loads(auth_res["context"]["allowed_apps"]), ["ideas", "habit-log"]
        )
        self.assertEqual(
            json.loads(auth_res["context"]["deployable_apps"]), ["habit-log"]
        )

    def test_doc_bundles_with_real_ddb_and_s3(self) -> None:
        ddb = boto3.client("dynamodb", **_AWS_KWARGS)
        _create_table(ddb)
        s3 = boto3.client("s3", **_AWS_KWARGS)
        cf = InMemoryCloudFrontClient()
        bucket = "agent-hub-moto-doc-web"
        s3.create_bucket(
            Bucket=bucket,
            CreateBucketConfiguration={"LocationConstraint": "ap-northeast-1"},
        )

        # 1. doc Artifact を作成
        code_create, _ = self._call_app(
            ddb,
            make_web_event(
                "POST",
                "/web/artifacts",
                {
                    "id": "art-moto-doc-001",
                    "title": "Moto 設計書セット",
                    "author_agent": "antigravity",
                    "role_scopes": ["shared"],
                    "artifact_kind": "doc",
                    "body_md": "# 概要",
                },
            ),
        )
        self.assertEqual(code_create, 201)

        # 2. doc バンドルを S3 へデプロイ（実 DynamoDB update_item + 実 S3 put_object）
        res_put = app.lambda_handler(
            make_agent_event(
                "PUT",
                "/agent/artifacts/art-moto-doc-001/bundle",
                body={
                    "files": {
                        "README.md": "# はじめに\n\n![図](./img/a.png)",
                        "設計/詳細.md": "# 詳細",
                        "img/a.png": {
                            "content": "iVBORw0KGgo=",
                            "encoding": "base64",
                        },
                    }
                },
                allowed_roles=["shared"],
            ),
            None,
            ddb_client=ddb,
            table_name=_TABLE_NAME,
            s3_client=s3,
            cf_client=cf,
            web_bucket=bucket,
            distribution_id="EMOTO123",
            now_fn=self._tick,
        )
        self.assertEqual(res_put["statusCode"], 200, res_put["body"])

        obj = s3.get_object(Bucket=bucket, Key="apps/_docs/art-moto-doc-001/README.md")
        self.assertEqual(obj["ContentType"], "text/markdown; charset=utf-8")
        self.assertEqual(obj["CacheControl"], "no-cache")

        # 3. 単体 GET で bundle_files が返り、一覧 GET では bundle_file_count のみ返る
        code_get, body_get = self._call_app(
            ddb, make_web_event("GET", "/web/artifacts/art-moto-doc-001")
        )
        self.assertEqual(code_get, 200)
        self.assertEqual(body_get["item"]["bundle_file_count"], 3)
        self.assertEqual(len(body_get["item"]["bundle_files"]), 3)

        code_list, body_list = self._call_app(
            ddb, make_web_event("GET", "/web/artifacts")
        )
        self.assertEqual(code_list, 200)
        self.assertEqual(body_list["items"][0]["bundle_file_count"], 3)
        self.assertNotIn("bundle_files", body_list["items"][0])

        # 4. バンドル削除で S3 オブジェクトと META 属性が消える
        res_del = app.lambda_handler(
            make_agent_event(
                "DELETE",
                "/agent/artifacts/art-moto-doc-001/bundle",
                allowed_roles=["shared"],
            ),
            None,
            ddb_client=ddb,
            table_name=_TABLE_NAME,
            s3_client=s3,
            cf_client=cf,
            web_bucket=bucket,
            distribution_id="EMOTO123",
            now_fn=self._tick,
        )
        self.assertEqual(res_del["statusCode"], 200)
        code_after, body_after = self._call_app(
            ddb, make_web_event("GET", "/web/artifacts/art-moto-doc-001")
        )
        self.assertEqual(code_after, 200)
        self.assertNotIn("bundle_files", body_after["item"])
        self.assertNotIn("bundle_file_count", body_after["item"])


if __name__ == "__main__":
    unittest.main()
