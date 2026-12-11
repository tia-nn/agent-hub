"""個別 Artifact PWA バンドル API の単体テスト。"""

from __future__ import annotations

import base64
import io
import json
import unittest
import zipfile

import app
from fakes import (
    InMemoryCloudFrontClient,
    InMemoryDynamoDBClient,
    InMemoryS3Client,
    make_agent_event,
)


def _make_zip_base64(files: dict[str, bytes]) -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path, data in files.items():
            zf.writestr(path, data)
    return base64.b64encode(buf.getvalue()).decode("ascii")


class AppBundlesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ddb = InMemoryDynamoDBClient()
        self.s3 = InMemoryS3Client()
        self.cf = InMemoryCloudFrontClient()
        self.bucket = "test-web-bucket"
        self.dist_id = "EDIST12345"

    def _call(self, event: dict) -> tuple[int, dict]:
        res = app.lambda_handler(
            event,
            None,
            ddb_client=self.ddb,
            s3_client=self.s3,
            cf_client=self.cf,
            web_bucket=self.bucket,
            distribution_id=self.dist_id,
            now_fn=lambda: 1700000000,
        )
        return res["statusCode"], json.loads(res["body"])

    def test_json_deploy_sync_get_and_delete(self) -> None:
        png_bytes = b"\x89PNG\r\n\x1a\nfake"
        # 初回デプロイ（JSON 形式：文字列直書き・オブジェクト・base64 混在）
        ev1 = make_agent_event(
            "PUT",
            "/agent/apps/my-tool/bundle",
            body={
                "files": {
                    "index.html": "<!doctype html><script src='./app.js'></script>",
                    "app.js": {"content": "console.log('v1');", "encoding": "utf-8"},
                    "old.css": "body { color: red; }",
                    "icons/icon.png": {
                        "content": base64.b64encode(png_bytes).decode("ascii"),
                        "encoding": "base64",
                    },
                }
            },
            agent_name="openclaw-local",
            allowed_roles=["shared", "secretary"],
            deployable_apps=["my-tool"],
        )
        status, body = self._call(ev1)
        self.assertEqual(status, 200)
        self.assertEqual(body["app_slug"], "my-tool")
        self.assertEqual(
            body["uploaded"], ["app.js", "icons/icon.png", "index.html", "old.css"]
        )
        self.assertEqual(body["deleted"], [])
        self.assertEqual(body["invalidation_id"], "INV-0001")
        self.assertEqual(
            self.s3.objects[(self.bucket, "apps/my-tool/index.html")]["CacheControl"],
            "no-cache",
        )

        # 再デプロイ時に old.css を省略すると S3 から自動削除される
        ev2 = make_agent_event(
            "POST",
            "/agent/apps/my-tool/bundle",
            body={
                "files": {
                    "index.html": "<!doctype html><script src='./app.js'></script>",
                    "app.js": "console.log('v2');",
                }
            },
            agent_name="openclaw-local",
            allowed_roles=["shared", "secretary"],
            deployable_apps=["my-tool"],
        )
        status, body = self._call(ev2)
        self.assertEqual(status, 200)
        self.assertEqual(body["deleted"], ["icons/icon.png", "old.css"])
        self.assertNotIn((self.bucket, "apps/my-tool/old.css"), self.s3.objects)

        # 一覧取得（中身あり）
        ev_get = make_agent_event(
            "GET",
            "/agent/apps/my-tool/bundle",
            query={"include_content": "true"},
            agent_name="openclaw-local",
            allowed_roles=["shared", "secretary"],
            deployable_apps=["my-tool"],
        )
        status, body = self._call(ev_get)
        self.assertEqual(status, 200)
        files_by_path = {f["path"]: f for f in body["files"]}
        self.assertEqual(files_by_path["app.js"]["content"], "console.log('v2');")
        self.assertEqual(files_by_path["app.js"]["encoding"], "utf-8")

        # 単一ファイル取得
        ev_file = make_agent_event(
            "GET",
            "/agent/apps/my-tool/bundle/app.js",
            agent_name="openclaw-local",
            allowed_roles=["shared", "secretary"],
            deployable_apps=["my-tool"],
        )
        status, body = self._call(ev_file)
        self.assertEqual(status, 200)
        self.assertEqual(body["content"], "console.log('v2');")

        # 削除
        ev_del = make_agent_event(
            "DELETE",
            "/agent/apps/my-tool/bundle",
            agent_name="openclaw-local",
            allowed_roles=["shared", "secretary"],
            deployable_apps=["my-tool"],
        )
        status, body = self._call(ev_del)
        self.assertEqual(status, 200)
        self.assertTrue(body["deleted"])
        self.assertEqual(body["deleted_files"], ["app.js", "index.html"])
        self.assertEqual(len(self.s3.objects), 0)

        # 削除後の再削除は 404
        status, _ = self._call(ev_del)
        self.assertEqual(status, 404)

    def test_zip_deploy(self) -> None:
        zip_b64 = _make_zip_base64(
            {
                "index.html": b"<!doctype html><h1>ZIP</h1>",
                "manifest.webmanifest": b'{"name":"ZipApp"}',
            }
        )
        ev = make_agent_event(
            "PUT",
            "/agent/apps/zip-app/bundle",
            body=zip_b64,
            headers={"Content-Type": "application/zip"},
            is_base64_encoded=True,
            deployable_apps=["*"],
        )
        status, body = self._call(ev)
        self.assertEqual(status, 200)
        self.assertEqual(body["uploaded"], ["index.html", "manifest.webmanifest"])
        self.assertEqual(
            self.s3.objects[(self.bucket, "apps/zip-app/manifest.webmanifest")]["ContentType"],
            "application/manifest+json; charset=utf-8",
        )

    def test_authorization_and_reserved_slug_guardrails(self) -> None:
        # deployable_apps 権限なしは 403
        ev_no_perm = make_agent_event(
            "PUT",
            "/agent/apps/my-tool/bundle",
            body={"files": {"index.html": "<h1>ng</h1>"}},
            deployable_apps=[],
        )
        status, _ = self._call(ev_no_perm)
        self.assertEqual(status, 403)

        # 予約 slug 'hub' は deployable_apps: ["*"] でも 403
        ev_hub = make_agent_event(
            "PUT",
            "/agent/apps/hub/bundle",
            body={"files": {"index.html": "<h1>override</h1>"}},
            deployable_apps=["*"],
        )
        status, _ = self._call(ev_hub)
        self.assertEqual(status, 403)

        ev_hub_del = make_agent_event(
            "DELETE",
            "/agent/apps/hub/bundle",
            deployable_apps=["*"],
        )
        status, _ = self._call(ev_hub_del)
        self.assertEqual(status, 403)

    def test_validation_rejects_traversal_bad_ext_and_missing_index(self) -> None:
        # パストラバーサル
        ev_trav = make_agent_event(
            "PUT",
            "/agent/apps/my-tool/bundle",
            body={"files": {"index.html": "ok", "../shared/auth.js": "evil"}},
            deployable_apps=["*"],
        )
        status, _ = self._call(ev_trav)
        self.assertEqual(status, 400)

        # 許可外拡張子
        ev_ext = make_agent_event(
            "PUT",
            "/agent/apps/my-tool/bundle",
            body={"files": {"index.html": "ok", "run.sh": "echo hi"}},
            deployable_apps=["*"],
        )
        status, _ = self._call(ev_ext)
        self.assertEqual(status, 400)

        # index.html 欠落
        ev_no_idx = make_agent_event(
            "PUT",
            "/agent/apps/my-tool/bundle",
            body={"files": {"app.js": "console.log(1);"}},
            deployable_apps=["*"],
        )
        status, _ = self._call(ev_no_idx)
        self.assertEqual(status, 400)

        # クライアント指定の content_type は無視され、拡張子から安全に決定される
        ev_ct = make_agent_event(
            "PUT",
            "/agent/apps/my-tool/bundle",
            body={
                "files": {
                    "index.html": "<h1>ok</h1>",
                    "note.txt": {
                        "content": "hello",
                        "content_type": "text/html",
                    },
                }
            },
            deployable_apps=["*"],
        )
        status, _ = self._call(ev_ct)
        self.assertEqual(status, 200)
        self.assertEqual(
            self.s3.objects[(self.bucket, "apps/my-tool/note.txt")]["ContentType"],
            "text/plain; charset=utf-8",
        )


if __name__ == "__main__":
    unittest.main()
