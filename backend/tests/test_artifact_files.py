"""doc Artifact の複数ファイル対応（put_files / delete_files / ファイル単体取得）の単体テスト。"""

from __future__ import annotations

import hashlib
import json
import unicodedata
import unittest
from urllib.parse import quote

import app
from common.doc_files import extract_title
from common.ddb import to_ddb_item
from fakes import InMemoryDynamoDBClient, make_agent_event, make_web_event

_ARTIFACT_ID = "art-docs-001"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ExtractTitleTests(unittest.TestCase):
    def test_extract_title_cases(self) -> None:
        cases = [
            ("a.md", "# 見出し\n\n本文", "見出し"),
            ("a.md", "前置き\n\n#  閉じ記号付き ##\n", "閉じ記号付き"),
            # frontmatter 内の YAML コメントを見出しと誤認しない
            ("a.md", "---\ntitle: x\n# app_slug: y\n---\n# 本当の見出し\n", "本当の見出し"),
            # コードブロック内の # は見出しではない
            ("a.md", "```bash\n# コメント\n```\n# 本文見出し\n", "本文見出し"),
            ("a.md", "﻿# BOM 付き\n", "BOM 付き"),
            ("a.md", "## レベル 2 だけ\n", "a"),
            ("dir/設計メモ.md", "本文のみ", "設計メモ"),
            ("a.md", "#ハッシュ直後に空白なし\n", "a"),
        ]
        for path, body, expected in cases:
            with self.subTest(body=body):
                self.assertEqual(extract_title(path, body), expected)


class ArtifactFilesApiTests(unittest.TestCase):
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

    def _create(self, files: list[dict] | None = None, **overrides: object) -> tuple[int, dict]:
        payload: dict = {
            "id": _ARTIFACT_ID,
            "title": "設計ドキュメント一式",
            "author_agent": "antigravity",
            "role_scopes": ["coding"],
            "artifact_kind": "doc",
            "body_md": "# 概要\n\n設計書のセット",
        }
        if files is not None:
            payload["put_files"] = files
        payload.update(overrides)
        return self._call(make_agent_event("POST", "/agent/artifacts", payload))

    def _put(self, body: dict, **event_kwargs: object) -> tuple[int, dict]:
        return self._call(
            make_agent_event("PUT", f"/agent/artifacts/{_ARTIFACT_ID}", body, **event_kwargs)
        )

    def _get_file(self, path: str, **event_kwargs: object) -> tuple[int, dict]:
        return self._call(
            make_agent_event(
                "GET",
                f"/agent/artifacts/{_ARTIFACT_ID}/files/{quote(path)}",
                **event_kwargs,
            )
        )

    def _file_keys(self) -> set[str]:
        return {
            sk
            for (pk, sk) in self.ddb.tables[self.table]
            if pk == f"ITEM#{_ARTIFACT_ID}" and sk.startswith("FILE#")
        }

    def test_create_with_files_and_read_back(self) -> None:
        code, body = self._create(
            [
                {"path": "docs/b.md", "body_md": "# B の見出し\n本文 B"},
                {"path": "README.md", "body_md": "本文だけ"},
            ]
        )
        self.assertEqual(code, 201)
        manifest = body["item"]["files"]
        # 目次は path 順に並び、本文は含まない
        self.assertEqual([f["path"] for f in manifest], ["README.md", "docs/b.md"])
        self.assertEqual(manifest[0]["title"], "README")
        self.assertEqual(manifest[1]["title"], "B の見出し")
        self.assertEqual(manifest[1]["sha256"], _sha256("# B の見出し\n本文 B"))
        self.assertEqual(manifest[1]["bytes"], len("# B の見出し\n本文 B".encode("utf-8")))
        self.assertNotIn("body_md", manifest[0])
        self.assertEqual(body["item"]["body_md"], "# 概要\n\n設計書のセット")
        self.assertEqual(self._file_keys(), {"FILE#README.md", "FILE#docs/b.md"})

        code_get, body_get = self._call(
            make_agent_event("GET", f"/agent/artifacts/{_ARTIFACT_ID}")
        )
        self.assertEqual(code_get, 200)
        self.assertEqual(body_get["item"]["files"], manifest)

        code_file, body_file = self._get_file("docs/b.md")
        self.assertEqual(code_file, 200)
        self.assertEqual(body_file["item"]["body_md"], "# B の見出し\n本文 B")
        self.assertEqual(body_file["item"]["artifact_id"], _ARTIFACT_ID)
        self.assertNotIn("PK", body_file["item"])

        # 子アイテムは一覧に出ず、一覧は目次の代わりにファイル数を返す
        code_list, body_list = self._call(make_agent_event("GET", "/agent/artifacts"))
        self.assertEqual(code_list, 200)
        self.assertEqual(len(body_list["items"]), 1)
        self.assertEqual(body_list["items"][0]["file_count"], 2)
        self.assertNotIn("files", body_list["items"][0])
        self.assertNotIn("body_md", body_list["items"][0])

    def test_diff_update_adds_updates_skips_and_deletes(self) -> None:
        self._create(
            [
                {"path": "a.md", "body_md": "# A"},
                {"path": "b.md", "body_md": "# B"},
                {"path": "c.md", "body_md": "# C"},
            ]
        )
        before = {f["path"]: f for f in self._call(
            make_agent_event("GET", f"/agent/artifacts/{_ARTIFACT_ID}")
        )[1]["item"]["files"]}

        code, body = self._put(
            {
                "expected_version": 1,
                "put_files": [
                    {"path": "a.md", "body_md": "# A"},  # 内容が同じなので書き込まない
                    {"path": "b.md", "body_md": "# B 改"},
                    {"path": "sub/d.md", "body_md": "# D"},
                ],
                "delete_files": ["c.md"],
            }
        )
        self.assertEqual(code, 200)
        self.assertEqual(body["item"]["version"], 2)
        after = {f["path"]: f for f in body["item"]["files"]}
        self.assertEqual(sorted(after), ["a.md", "b.md", "sub/d.md"])
        self.assertEqual(after["a.md"], before["a.md"])
        self.assertEqual(after["b.md"]["title"], "B 改")
        self.assertEqual(after["b.md"]["created_at"], before["b.md"]["created_at"])
        self.assertNotEqual(after["b.md"]["updated_at"], before["b.md"]["updated_at"])
        self.assertEqual(
            self._file_keys(), {"FILE#a.md", "FILE#b.md", "FILE#sub/d.md"}
        )
        self.assertEqual(self._get_file("c.md")[0], 404)
        self.assertEqual(self._get_file("b.md")[1]["item"]["body_md"], "# B 改")

    def test_update_without_files_keeps_files(self) -> None:
        self._create([{"path": "a.md", "body_md": "# A"}])

        # hub の編集画面のように put_files を送らない更新ではファイルに触らない
        code, body = self._put(
            {"expected_version": 1, "title": "タイトル変更", "body_md": "# 新しい概要"}
        )
        self.assertEqual(code, 200)
        self.assertEqual([f["path"] for f in body["item"]["files"]], ["a.md"])
        self.assertEqual(self._file_keys(), {"FILE#a.md"})

    def test_get_item_round_trip_keeps_files(self) -> None:
        self._create([{"path": "a.md", "body_md": "# A"}])

        # GET の item（目次 files 付き）を一部だけ変えてそのまま PUT に返しても通り、ファイルは変わらない
        _, got = self._call(make_agent_event("GET", f"/agent/artifacts/{_ARTIFACT_ID}"))
        item = got["item"]
        item["title"] = "タイトル変更"
        item["expected_version"] = item["version"]
        code, body = self._put(item)
        self.assertEqual(code, 200)
        self.assertEqual(body["item"]["title"], "タイトル変更")
        self.assertEqual(body["item"]["files"], got["item"]["files"])
        self.assertEqual(self._file_keys(), {"FILE#a.md"})
        self.assertEqual(self._get_file("a.md")[1]["item"]["body_md"], "# A")

    def test_files_with_body_is_rejected_as_put_files_mistake(self) -> None:
        # files に本文を付けて送った場合は、黙って無視せず put_files を案内する
        code, body = self._call(
            make_agent_event(
                "POST",
                "/agent/artifacts",
                {
                    "id": _ARTIFACT_ID,
                    "title": "t",
                    "author_agent": "antigravity",
                    "role_scopes": ["coding"],
                    "artifact_kind": "doc",
                    "files": [{"path": "a.md", "body_md": "# A"}],
                },
            )
        )
        self.assertEqual(code, 400)
        self.assertIn("put_files", body["error"]["message"])

        self.assertEqual(self._create([{"path": "a.md", "body_md": "# A"}])[0], 201)
        code, body = self._put(
            {"expected_version": 1, "files": [{"path": "b.md", "body_md": "# B"}]}
        )
        self.assertEqual(code, 400)
        self.assertIn("put_files", body["error"]["message"])
        self.assertEqual(self._file_keys(), {"FILE#a.md"})

    def test_stale_version_rejects_file_changes(self) -> None:
        self._create([{"path": "a.md", "body_md": "# A"}])
        self.assertEqual(self._put({"expected_version": 1, "title": "更新"})[0], 200)

        code, body = self._put(
            {
                "expected_version": 1,
                "put_files": [{"path": "b.md", "body_md": "# B"}],
                "delete_files": ["a.md"],
            }
        )
        self.assertEqual(code, 409)
        self.assertEqual(body["error"]["details"]["current_version"], 2)
        self.assertEqual(self._file_keys(), {"FILE#a.md"})

    def test_write_race_after_read_is_rejected_atomically(self) -> None:
        self._create([{"path": "a.md", "body_md": "# A"}])

        # 読み取り後・書き込み前に別の更新が入った状況を再現する
        original_get = self.ddb.get_item

        def get_then_bump(TableName: str, Key: dict) -> dict:
            res = original_get(TableName=TableName, Key=Key)
            if Key["SK"]["S"] == "META" and "Item" in res:
                bumped = dict(res["Item"])
                bumped["version"] = {"N": "2"}
                self.ddb.tables[TableName][("ITEM#" + _ARTIFACT_ID, "META")] = bumped
            return res

        self.ddb.get_item = get_then_bump  # type: ignore[method-assign]
        code, _ = self._put(
            {"expected_version": 1, "put_files": [{"path": "b.md", "body_md": "# B"}]}
        )
        self.ddb.get_item = original_get  # type: ignore[method-assign]
        self.assertEqual(code, 409)
        self.assertEqual(self._file_keys(), {"FILE#a.md"})

    def test_path_validation(self) -> None:
        invalid_paths = [
            "/abs.md",
            "../up.md",
            "a/../b.md",
            "./a.md",
            "a//b.md",
            "win\\path.md",
            "no-extension",
            "upper.MD",
            "tab\tname.md",
            "",
            "x" * 254 + ".md",
        ]
        for path in invalid_paths:
            with self.subTest(path=path):
                code, _ = self._create([{"path": path, "body_md": "x"}])
                self.assertEqual(code, 400)
        self.assertNotIn(("ITEM#" + _ARTIFACT_ID, "META"), self.ddb.tables[self.table])

    def test_request_validation(self) -> None:
        cases = {
            "duplicate": [{"path": "a.md", "body_md": "1"}, {"path": "a.md", "body_md": "2"}],
            "not_object": ["a.md"],
            "missing_body": [{"path": "a.md"}],
            "too_large": [{"path": "a.md", "body_md": "x" * (300 * 1024 + 1)}],
        }
        for name, files in cases.items():
            with self.subTest(name=name):
                self.assertEqual(self._create(files)[0], 400)

        self.assertEqual(self._create(delete_files=["a.md"])[0], 400)
        self.assertEqual(
            self._create(
                [{"path": "a.md", "body_md": "x"}],
                artifact_kind="pwa",
                app_slug="my-tool",
            )[0],
            400,
        )

        self.assertEqual(self._create([{"path": "a.md", "body_md": "# A"}])[0], 201)
        put_cases = {
            "overlap": {
                "put_files": [{"path": "a.md", "body_md": "x"}],
                "delete_files": ["a.md"],
            },
            "delete_missing": {"delete_files": ["nothing.md"]},
            "delete_duplicate": {"delete_files": ["a.md", "a.md"]},
            "delete_not_list": {"delete_files": "a.md"},
            "to_pwa_with_files": {"artifact_kind": "pwa", "app_slug": "my-tool"},
        }
        for name, extra in put_cases.items():
            with self.subTest(name=name):
                code, _ = self._put({"expected_version": 1, **extra})
                self.assertEqual(code, 400)

        # 全ファイルを消してからなら pwa へ変更できる
        self.assertEqual(self._put({"expected_version": 1, "delete_files": ["a.md"]})[0], 200)
        code, body = self._put(
            {"expected_version": 2, "artifact_kind": "pwa", "app_slug": "my-tool"}
        )
        self.assertEqual(code, 200)
        self.assertEqual(body["item"]["artifact_kind"], "pwa")
        self.assertEqual(
            self._put(
                {"expected_version": 3, "put_files": [{"path": "a.md", "body_md": "x"}]}
            )[0],
            400,
        )

    def test_limits(self) -> None:
        many = [{"path": f"f{i:03d}.md", "body_md": "x"} for i in range(100)]
        self.assertEqual(self._create(many)[0], 400)

        self.assertEqual(self._create(many[:99])[0], 201)
        # 差分で足しても総数 99 件を超えられない
        code, body = self._put(
            {"expected_version": 1, "put_files": [{"path": "extra.md", "body_md": "x"}]}
        )
        self.assertEqual(code, 400)
        self.assertIn("99", body["error"]["message"])

        # 1 回で送れる本文の合計は 3MiB まで
        self._put(
            {"expected_version": 1, "delete_files": [f"f{i:03d}.md" for i in range(20)]}
        )
        big = "x" * (290 * 1024)
        code_big, _ = self._put(
            {
                "expected_version": 2,
                "put_files": [{"path": f"big{i}.md", "body_md": big} for i in range(11)],
            }
        )
        self.assertEqual(code_big, 400)
        code_ok, _ = self._put(
            {
                "expected_version": 2,
                "put_files": [{"path": f"big{i}.md", "body_md": big} for i in range(10)],
            }
        )
        self.assertEqual(code_ok, 200)

    def test_meta_size_limit(self) -> None:
        long_names = [
            {"path": "あ" * 240 + f"{i:02d}.md", "body_md": "x"} for i in range(99)
        ]
        code, body = self._create(long_names, body_md="a" * (299 * 1024))
        self.assertEqual(code, 400)
        self.assertIn("目次", body["error"]["message"])

    def test_nfc_normalization_and_encoded_paths(self) -> None:
        nfd_path = unicodedata.normalize("NFD", "設計/がいよう.md")
        code, body = self._create([{"path": nfd_path, "body_md": "# 概要"}])
        self.assertEqual(code, 201)
        nfc_path = unicodedata.normalize("NFC", "設計/がいよう.md")
        self.assertEqual(body["item"]["files"][0]["path"], nfc_path)

        self.assertEqual(self._get_file(nfc_path)[0], 200)
        self.assertEqual(self._get_file(nfd_path)[0], 200)
        # / をエンコードしたパスも同じファイルとして扱う
        code_enc, _ = self._call(
            make_agent_event(
                "GET",
                f"/agent/artifacts/{_ARTIFACT_ID}/files/{quote(nfc_path, safe='')}",
            )
        )
        self.assertEqual(code_enc, 200)

    def test_role_scopes_apply_to_files_read_and_write(self) -> None:
        code, _ = self._call(
            make_web_event(
                "POST",
                "/web/artifacts",
                {
                    "id": _ARTIFACT_ID,
                    "title": "非公開メモ",
                    "author_agent": "user",
                    "role_scopes": ["uncensored"],
                    "put_files": [{"path": "a.md", "body_md": "# 秘密"}],
                },
            )
        )
        self.assertEqual(code, 201)

        # 子アイテム側に権限を持たせず、親の role_scopes で他ロールへの漏洩を防ぐ
        self.assertEqual(self._get_file("a.md", allowed_roles=["shared", "coding"])[0], 403)
        self.assertEqual(self._get_file("a.md", allowed_roles=["uncensored"])[0], 200)
        code_put, _ = self._put(
            {"expected_version": 1, "put_files": [{"path": "b.md", "body_md": "x"}]},
            allowed_roles=["shared", "coding"],
        )
        self.assertEqual(code_put, 403)
        self.assertEqual(self._file_keys(), {"FILE#a.md"})

    def test_not_found_cases(self) -> None:
        self.assertEqual(self._get_file("a.md")[0], 404)
        self._create([{"path": "a.md", "body_md": "# A"}])
        self.assertEqual(self._get_file("missing.md")[0], 404)
        self.assertEqual(self._get_file("../a.md")[0], 400)

    def test_legacy_artifact_without_files_attribute(self) -> None:
        # 複数ファイル対応前・version 導入前に作られた doc Artifact
        self.ddb.tables[self.table][(f"ITEM#{_ARTIFACT_ID}", "META")] = to_ddb_item(
            {
                "PK": f"ITEM#{_ARTIFACT_ID}",
                "SK": "META",
                "GSI1PK": "TYPE#artifact",
                "GSI1SK": f"2026-01-01T00:00:00Z#{_ARTIFACT_ID}",
                "id": _ARTIFACT_ID,
                "type": "artifact",
                "title": "旧 Artifact",
                "author_agent": "antigravity",
                "status": "active",
                "sensitivity": "private_cloud",
                "role_scopes": ["coding"],
                "artifact_kind": "doc",
                "related_ids": [],
                "tags": [],
                "body_md": "# 旧本文",
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
            }
        )
        code_get, body_get = self._call(
            make_agent_event("GET", f"/agent/artifacts/{_ARTIFACT_ID}")
        )
        self.assertEqual(code_get, 200)
        self.assertEqual(body_get["item"]["files"], [])
        self.assertEqual(
            self._call(make_agent_event("GET", "/agent/artifacts"))[1]["items"][0]["file_count"],
            0,
        )

        code, body = self._put(
            {"expected_version": 1, "put_files": [{"path": "a.md", "body_md": "# A"}]}
        )
        self.assertEqual(code, 200)
        self.assertEqual(body["item"]["version"], 2)
        self.assertEqual(body["item"]["body_md"], "# 旧本文")
        self.assertEqual([f["path"] for f in body["item"]["files"]], ["a.md"])


if __name__ == "__main__":
    unittest.main()
