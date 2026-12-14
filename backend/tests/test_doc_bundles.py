"""doc Artifact 専用バンドル API（/artifacts/{id}/bundle）の単体テスト。"""

from __future__ import annotations

import base64
import io
import json
import unicodedata
import unittest
from urllib.parse import quote
import zipfile

import app
from fakes import (
    InMemoryCloudFrontClient,
    InMemoryDynamoDBClient,
    InMemoryS3Client,
    make_agent_event,
    make_web_event,
)


def _make_zip_base64(files: dict[str, bytes]) -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path, data in files.items():
            zf.writestr(path, data)
    return base64.b64encode(buf.getvalue()).decode("ascii")


class DocBundlesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ddb = InMemoryDynamoDBClient()
        self.s3 = InMemoryS3Client()
        self.cf = InMemoryCloudFrontClient()
        self.bucket = "test-web-bucket"
        self.dist_id = "EDIST12345"

    def _call(self, event: dict, ts: int = 1700000000) -> tuple[int, dict]:
        res = app.lambda_handler(
            event,
            None,
            ddb_client=self.ddb,
            s3_client=self.s3,
            cf_client=self.cf,
            web_bucket=self.bucket,
            distribution_id=self.dist_id,
            now_fn=lambda: ts,
        )
        return res["statusCode"], json.loads(res["body"])

    def _create_artifact(
        self,
        item_id: str,
        role_scopes: list[str] | None = None,
        artifact_kind: str = "doc",
        app_slug: str | None = None,
    ) -> None:
        payload: dict = {
            "id": item_id,
            "title": f"Test {item_id}",
            "author_agent": "antigravity",
            "role_scopes": role_scopes or ["shared"],
            "artifact_kind": artifact_kind,
            "body_md": "# 概要",
        }
        if app_slug is not None:
            payload["app_slug"] = app_slug
        ev = make_web_event("POST", "/web/artifacts", body=payload)
        status, body = self._call(ev)
        self.assertEqual(status, 201, body)

    def test_json_deploy_sync_get_preserve_and_delete(self) -> None:
        self._create_artifact("doc-design-001", role_scopes=["shared"])
        png_bytes = b"\x89PNG\r\n\x1a\nfake"
        # macOS 由来の NFD 日本語ファイル名が NFC に正規化されることを確認する
        nfd_path = unicodedata.normalize("NFD", "設計/ガイド.md")
        nfc_path = unicodedata.normalize("NFC", "設計/ガイド.md")

        ev1 = make_agent_event(
            "PUT",
            "/agent/artifacts/doc-design-001/bundle",
            body={
                "files": {
                    "README.md": "# 設計書\n\n![図](./images/arch.png)",
                    nfd_path: "# ガイド",
                    "old.md": "# 古い文書",
                    "images/arch.png": {
                        "content": base64.b64encode(png_bytes).decode("ascii"),
                        "encoding": "base64",
                    },
                }
            },
            agent_name="antigravity",
            allowed_roles=["shared"],
            deployable_apps=[],  # deployable_apps なしでも role_scopes で書込可能
        )
        status, body = self._call(ev1, ts=1700000010)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["artifact_id"], "doc-design-001")
        self.assertEqual(body["url_path"], "/apps/_docs/doc-design-001/")
        self.assertEqual(body["bundle_file_count"], 4)
        self.assertIn(nfc_path, body["uploaded"])
        self.assertEqual(body["deleted"], [])
        self.assertEqual(body["invalidation_id"], "INV-0001")
        self.assertEqual(
            self.cf.invalidations[-1]["InvalidationBatch"]["Paths"]["Items"],
            ["/apps/_docs/doc-design-001/*"],
        )
        self.assertIn(
            (self.bucket, f"apps/_docs/doc-design-001/{nfc_path}"),
            self.s3.objects,
        )

        # 一覧 API では bundle_file_count は返るが bundle_files は省略される
        status, list_body = self._call(make_web_event("GET", "/web/artifacts"))
        self.assertEqual(status, 200)
        entry = list_body["items"][0]
        self.assertEqual(entry["bundle_file_count"], 4)
        self.assertNotIn("bundle_files", entry)

        # 単体 GET では bundle_files（目次）が返る
        status, detail_body = self._call(
            make_web_event("GET", "/web/artifacts/doc-design-001")
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(detail_body["item"]["bundle_files"]), 4)

        # 概要を PUT 更新しても bundle_files / bundle_file_count は消えない
        status, upd_body = self._call(
            make_web_event(
                "PUT",
                "/web/artifacts/doc-design-001",
                body={
                    "expected_version": 1,
                    "body_md": "# 更新後の概要",
                },
            ),
            ts=1700000020,
        )
        self.assertEqual(status, 200, upd_body)
        self.assertEqual(upd_body["item"]["bundle_file_count"], 4)
        self.assertEqual(len(upd_body["item"]["bundle_files"]), 4)

        # 再デプロイ時に old.md を省くと S3 から削除される
        ev2 = make_agent_event(
            "POST",
            "/agent/artifacts/doc-design-001/bundle",
            body={
                "files": {
                    "README.md": "# 設計書 v2",
                    nfc_path: "# ガイド v2",
                    "images/arch.png": {
                        "content": base64.b64encode(png_bytes).decode("ascii"),
                        "encoding": "base64",
                    },
                }
            },
            agent_name="antigravity",
            allowed_roles=["shared"],
        )
        status, body = self._call(ev2, ts=1700000030)
        self.assertEqual(status, 200)
        self.assertEqual(body["deleted"], ["old.md"])
        self.assertEqual(body["bundle_file_count"], 3)
        self.assertNotIn(
            (self.bucket, "apps/_docs/doc-design-001/old.md"), self.s3.objects
        )

        # 日本語パスの単一ファイル取得（URL エンコードされたパス）
        encoded_path = "/".join(quote(seg, safe="") for seg in nfc_path.split("/"))
        status, file_body = self._call(
            make_agent_event(
                "GET",
                f"/agent/artifacts/doc-design-001/bundle/{encoded_path}",
                allowed_roles=["shared"],
            )
        )
        self.assertEqual(status, 200, file_body)
        self.assertEqual(file_body["path"], nfc_path)
        self.assertEqual(file_body["content"], "# ガイド v2")
        self.assertEqual(file_body["encoding"], "utf-8")

        # 一覧取得（中身あり）
        status, bundle_body = self._call(
            make_agent_event(
                "GET",
                "/agent/artifacts/doc-design-001/bundle",
                query={"include_content": "true"},
                allowed_roles=["shared"],
            )
        )
        self.assertEqual(status, 200)
        by_path = {f["path"]: f for f in bundle_body["files"]}
        self.assertEqual(by_path["README.md"]["content"], "# 設計書 v2")
        self.assertEqual(by_path["images/arch.png"]["encoding"], "base64")

        # バンドル削除
        status, del_body = self._call(
            make_agent_event(
                "DELETE",
                "/agent/artifacts/doc-design-001/bundle",
                allowed_roles=["shared"],
            ),
            ts=1700000040,
        )
        self.assertEqual(status, 200)
        self.assertTrue(del_body["deleted"])
        self.assertEqual(len(self.s3.objects), 0)

        # 削除後は単体 GET から bundle_files / bundle_file_count が消えている
        status, after_del = self._call(
            make_web_event("GET", "/web/artifacts/doc-design-001")
        )
        self.assertEqual(status, 200)
        self.assertNotIn("bundle_files", after_del["item"])
        self.assertNotIn("bundle_file_count", after_del["item"])

        # 再削除は 404
        status, _ = self._call(
            make_agent_event(
                "DELETE",
                "/agent/artifacts/doc-design-001/bundle",
                allowed_roles=["shared"],
            )
        )
        self.assertEqual(status, 404)

    def test_zip_deploy(self) -> None:
        self._create_artifact("doc-zip-001", role_scopes=["shared"])
        zip_b64 = _make_zip_base64(
            {
                "README.md": "# ZIP テスト".encode("utf-8"),
                "sub/detail.md": "# 詳細".encode("utf-8"),
                "img/diagram.svg": b"<svg xmlns='http://www.w3.org/2000/svg'></svg>",
            }
        )
        ev = make_agent_event(
            "PUT",
            "/agent/artifacts/doc-zip-001/bundle",
            body=zip_b64,
            allowed_roles=["shared"],
            headers={"Content-Type": "application/zip"},
            is_base64_encoded=True,
        )
        status, body = self._call(ev)
        self.assertEqual(status, 200, body)
        self.assertEqual(
            body["uploaded"], ["README.md", "img/diagram.svg", "sub/detail.md"]
        )

    def test_role_scopes_isolation_and_pwa_bundle_separation(self) -> None:
        self._create_artifact("doc-secret-001", role_scopes=["uncensored"])

        # uncensored を持たないエージェントは deployable_apps=["*"] でも 403
        for method in ("PUT", "GET", "DELETE"):
            ev = make_agent_event(
                method,
                "/agent/artifacts/doc-secret-001/bundle",
                body={"files": {"README.md": "# secret"}} if method == "PUT" else None,
                allowed_roles=["shared", "secretary"],
                deployable_apps=["*"],
            )
            status, _ = self._call(ev)
            self.assertEqual(status, 403, f"{method} should be 403")

        # uncensored を持つエージェントは書込・読取可能
        ev_ok = make_agent_event(
            "PUT",
            "/agent/artifacts/doc-secret-001/bundle",
            body={"files": {"README.md": "# secret"}},
            allowed_roles=["shared", "uncensored"],
        )
        status, _ = self._call(ev_ok)
        self.assertEqual(status, 200)

        # 単一ファイル取得も権限外ロールは 403 遮断
        status, _ = self._call(
            make_agent_event(
                "GET",
                "/agent/artifacts/doc-secret-001/bundle/README.md",
                allowed_roles=["shared", "secretary"],
                deployable_apps=["*"],
            )
        )
        self.assertEqual(status, 403)

        # 権限外エージェントが uncensored な pwa Artifact へアクセスしても 400 ではなく 403（存在・種別漏洩防止）
        self._create_artifact(
            "pwa-secret-001",
            role_scopes=["uncensored"],
            artifact_kind="pwa",
            app_slug="secret-pwa",
        )
        status, _ = self._call(
            make_agent_event(
                "GET",
                "/agent/artifacts/pwa-secret-001/bundle",
                allowed_roles=["shared", "secretary"],
            )
        )
        self.assertEqual(status, 403)

        # 既存 PWA バンドル API 経由で _docs を叩いても slug 検証で 400 拒否される
        ev_escape = make_agent_event(
            "GET",
            "/agent/apps/_docs/bundle",
            allowed_roles=["shared"],
            deployable_apps=["*"],
        )
        status, _ = self._call(ev_escape)
        self.assertEqual(status, 400)

    def test_validation_guards_and_kind_change_and_cleanup(self) -> None:
        self._create_artifact("doc-guard-001", role_scopes=["shared"])
        self._create_artifact(
            "pwa-guard-001",
            role_scopes=["shared"],
            artifact_kind="pwa",
            app_slug="my-pwa",
        )

        # pwa Artifact に対するバンドル操作は 400
        status, _ = self._call(
            make_web_event(
                "PUT",
                "/web/artifacts/pwa-guard-001/bundle",
                body={"files": {"README.md": "# ng"}},
            )
        )
        self.assertEqual(status, 400)

        # 存在しない Artifact は 404
        status, _ = self._call(
            make_web_event(
                "PUT",
                "/web/artifacts/doc-missing/bundle",
                body={"files": {"README.md": "# ng"}},
            )
        )
        self.assertEqual(status, 404)

        # '..' を含む Artifact ID は 400
        status, _ = self._call(
            make_web_event(
                "GET",
                "/web/artifacts/doc..bad/bundle",
            )
        )
        self.assertEqual(status, 400)

        # 画像のみ（.md なし）は 400
        status, _ = self._call(
            make_web_event(
                "PUT",
                "/web/artifacts/doc-guard-001/bundle",
                body={
                    "files": {
                        "only.png": {
                            "content": base64.b64encode(b"\x89PNG").decode("ascii"),
                            "encoding": "base64",
                        }
                    }
                },
            )
        )
        self.assertEqual(status, 400)

        # 許可外拡張子（.html）は 400
        status, _ = self._call(
            make_web_event(
                "PUT",
                "/web/artifacts/doc-guard-001/bundle",
                body={"files": {"README.md": "# ok", "index.html": "<h1>ng</h1>"}},
            )
        )
        self.assertEqual(status, 400)

        # ドットファイル・パストラバーサル・セグメント途中の '..' は 400
        for bad_path in (
            "../escape.md",
            ".hidden.md",
            "dir/.secret.md",
            "v1..2.md",
            "dir..1/a.md",
        ):
            status, _ = self._call(
                make_web_event(
                    "PUT",
                    "/web/artifacts/doc-guard-001/bundle",
                    body={"files": {"README.md": "# ok", bad_path: "# ng"}},
                )
            )
            self.assertEqual(status, 400, f"should reject {bad_path}")

        # 危険な構文を含む SVG は 400 拒否
        for bad_svg in (
            "<svg><script>alert(1)</script></svg>",
            "<svg><foreignObject><div>x</div></foreignObject></svg>",
            "<svg onload='alert(1)'></svg>",
        ):
            status, _ = self._call(
                make_web_event(
                    "PUT",
                    "/web/artifacts/doc-guard-001/bundle",
                    body={"files": {"README.md": "# ok", "bad.svg": bad_svg}},
                )
            )
            self.assertEqual(status, 400, f"should reject unsafe svg: {bad_svg}")

        # 安全なバンドルを登録した状態で doc -> pwa 変更は 400 拒否
        status, _ = self._call(
            make_web_event(
                "PUT",
                "/web/artifacts/doc-guard-001/bundle",
                body={"files": {"README.md": "# ok"}},
            )
        )
        self.assertEqual(status, 200)
        status, _ = self._call(
            make_web_event(
                "PUT",
                "/web/artifacts/doc-guard-001",
                body={
                    "expected_version": 1,
                    "artifact_kind": "pwa",
                    "app_slug": "converted-pwa",
                },
            )
        )
        self.assertEqual(status, 400)

        # S3 だけ先に消えて META に bundle_files が残った不整合状態でも DELETE で掃除できる
        self.s3.objects.clear()
        status, del_body = self._call(
            make_web_event("DELETE", "/web/artifacts/doc-guard-001/bundle")
        )
        self.assertEqual(status, 200, del_body)
        self.assertEqual(del_body["deleted_files"], [])
        self.assertIsNone(del_body["invalidation_id"])

        # バンドル削除後は doc -> pwa 変更が成功する
        status, upd = self._call(
            make_web_event(
                "PUT",
                "/web/artifacts/doc-guard-001",
                body={
                    "expected_version": 1,
                    "artifact_kind": "pwa",
                    "app_slug": "converted-pwa",
                },
            )
        )
        self.assertEqual(status, 200, upd)
        self.assertEqual(upd["item"]["artifact_kind"], "pwa")


if __name__ == "__main__":
    unittest.main()
