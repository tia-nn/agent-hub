#!/usr/bin/env python3
"""scripts/sync_skills.py の単体・回帰テスト（標準ライブラリのみ）。"""

from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import sync_skills  # noqa: E402


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        rc = sync_skills.main(argv)
    return rc, stdout.getvalue(), stderr.getvalue()


def _create_skill(
    source_root: Path,
    dir_name: str,
    skill_md_content: str,
    *,
    subdirs: tuple[str, ...] = (),
) -> Path:
    skill_dir = source_root / dir_name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(skill_md_content, encoding="utf-8")
    for subdir in subdirs:
        sub_path = skill_dir / subdir
        sub_path.mkdir(parents=True, exist_ok=True)
        (sub_path / "dummy.txt").write_text(f"{dir_name}/{subdir}\n", encoding="utf-8")
    return skill_dir


class SyncSkillsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.source = self.base / "source-skills"
        self.target = self.base / "target-skills"
        self.source.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_import_creates_symlinks_and_skill_yaml_and_check_passes(self) -> None:
        skill_md = (
            "---\n"
            "name: sample-skill\n"
            "description: >-\n"
            "  First line of description\n"
            "  second line in Japanese: 日本語テスト。\n"
            "---\n\n"
            "# Sample Skill 見出し\n\n"
            "本文です。\n"
        )
        src_skill = _create_skill(
            self.source,
            "sample-skill",
            skill_md,
            subdirs=("scripts", "references", "assets"),
        )

        rc, out, err = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "sample-skill",
            ]
        )
        self.assertEqual(rc, 0, msg=f"stderr={err}")
        self.assertIn("sample-skill", out)

        dst_dir = self.target / "sample-skill"
        self.assertTrue(dst_dir.is_dir())
        self.assertFalse(dst_dir.is_symlink())

        dst_md = dst_dir / "SKILL.md"
        self.assertTrue(dst_md.is_symlink())
        self.assertEqual(os.readlink(dst_md), str((src_skill / "SKILL.md").resolve()))

        for sub in ("scripts", "references", "assets"):
            dst_sub = dst_dir / sub
            self.assertTrue(dst_sub.is_symlink())
            self.assertEqual(os.readlink(dst_sub), str((src_skill / sub).resolve()))

        yaml_path = dst_dir / "skill.yaml"
        self.assertTrue(yaml_path.is_file())
        parsed = sync_skills.parse_existing_skill_yaml(yaml_path).values
        self.assertEqual(parsed["name"], "sample-skill")
        self.assertEqual(parsed["title"], "Sample Skill 見出し")
        self.assertEqual(
            parsed["description"],
            "First line of description second line in Japanese: 日本語テスト。",
        )
        self.assertEqual(parsed["category"], "Productivity")
        self.assertIs(parsed["include_in_prompt"], True)

        rc_chk, out_chk, err_chk = _run_cli(
            [
                "check",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "sample-skill",
            ]
        )
        self.assertEqual(rc_chk, 0, msg=f"out={out_chk}, err={err_chk}")
        self.assertIn("ドリフトはありません", out_chk)

    def test_import_preserves_existing_skill_yaml_fields(self) -> None:
        _create_skill(
            self.source,
            "my-skill",
            "---\nname: my-skill\ndescription: New description\n---\n\n# Default Heading\n",
        )
        dst_dir = self.target / "my-skill"
        dst_dir.mkdir(parents=True)
        (dst_dir / "skill.yaml").write_text(
            "name: my-skill\n"
            "title: カスタムタイトル\n"
            "description: Old description\n"
            "category: Engineering\n"
            "include_in_prompt: false\n",
            encoding="utf-8",
        )

        rc, _, err = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "my-skill",
            ]
        )
        self.assertEqual(rc, 0, msg=err)
        parsed = sync_skills.parse_existing_skill_yaml(dst_dir / "skill.yaml").values
        self.assertEqual(parsed["name"], "my-skill")
        self.assertEqual(parsed["description"], "New description")
        self.assertEqual(parsed["title"], "カスタムタイトル")
        self.assertEqual(parsed["category"], "Engineering")
        self.assertIs(parsed["include_in_prompt"], False)

    def test_default_title_falls_back_to_name_ignoring_code_fence_headings(self) -> None:
        _create_skill(
            self.source,
            "no-heading",
            "---\nname: no-heading\ndescription: No heading skill\n---\n\n"
            "```bash\n# This is a comment not a heading\n```\n\n本文のみ。\n",
        )
        rc, _, err = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "no-heading",
            ]
        )
        self.assertEqual(rc, 0, msg=err)
        parsed = sync_skills.parse_existing_skill_yaml(
            self.target / "no-heading" / "skill.yaml"
        ).values
        self.assertEqual(parsed["title"], "no-heading")

    def test_reimport_is_idempotent_and_deterministic(self) -> None:
        _create_skill(
            self.source,
            "idem-skill",
            '---\nname: idem-skill\ndescription: "Desc with: colon and \\"quote\\""\n---\n\n# Idem\n',
            subdirs=("scripts",),
        )
        args = [
            "import",
            "--source",
            str(self.source),
            "--target",
            str(self.target),
            "--skill",
            "idem-skill",
        ]
        rc1, _, err1 = _run_cli(args)
        self.assertEqual(rc1, 0, msg=err1)
        yaml_path = self.target / "idem-skill" / "skill.yaml"
        first_bytes = yaml_path.read_bytes()

        rc2, out2, err2 = _run_cli(args)
        self.assertEqual(rc2, 0, msg=err2)
        self.assertEqual(yaml_path.read_bytes(), first_bytes)
        self.assertIn("変更なし", out2)

    def test_check_detects_description_drift_and_symlink_drift(self) -> None:
        src_skill = _create_skill(
            self.source,
            "drift-skill",
            "---\nname: drift-skill\ndescription: Initial description\n---\n\n# Drift\n",
            subdirs=("references",),
        )
        rc, _, err = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "drift-skill",
            ]
        )
        self.assertEqual(rc, 0, msg=err)

        (src_skill / "SKILL.md").write_text(
            "---\nname: drift-skill\ndescription: Updated description\n---\n\n# Drift\n",
            encoding="utf-8",
        )
        rc_desc, out_desc, _ = _run_cli(
            [
                "check",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "drift-skill",
            ]
        )
        self.assertNotEqual(rc_desc, 0)
        self.assertIn("description", out_desc)

        rc_re, _, _ = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "drift-skill",
            ]
        )
        self.assertEqual(rc_re, 0)

        other_file = self.base / "other.md"
        other_file.write_text("other", encoding="utf-8")
        dst_md = self.target / "drift-skill" / "SKILL.md"
        dst_md.unlink()
        os.symlink(str(other_file.resolve()), dst_md)

        other_dir = self.base / "other-refs"
        other_dir.mkdir()
        dst_refs = self.target / "drift-skill" / "references"
        dst_refs.unlink()
        os.symlink(str(other_dir.resolve()), dst_refs)

        rc_link, out_link, _ = _run_cli(
            [
                "check",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "drift-skill",
            ]
        )
        self.assertNotEqual(rc_link, 0)
        self.assertIn("SKILL.md のリンク先が一致しません", out_link)
        self.assertIn("references/ のリンク先が一致しません", out_link)

    def test_existing_skill_md_same_content_replaced_and_different_requires_force(self) -> None:
        good_md = "---\nname: good-skill\ndescription: Good skill\n---\n\n# Good\n"
        conflict_md = "---\nname: conflict-skill\ndescription: Source version\n---\n\n# Conflict\n"
        src_good = _create_skill(self.source, "good-skill", good_md)
        src_conflict = _create_skill(self.source, "conflict-skill", conflict_md)

        (self.target / "good-skill").mkdir(parents=True)
        (self.target / "good-skill" / "SKILL.md").write_text(good_md, encoding="utf-8")

        (self.target / "conflict-skill").mkdir(parents=True)
        (self.target / "conflict-skill" / "SKILL.md").write_text(
            "locally modified content\n", encoding="utf-8"
        )

        rc, _, err = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "good-skill",
                "--skill",
                "conflict-skill",
            ]
        )
        self.assertNotEqual(rc, 0)
        self.assertIn("--force", err)
        self.assertFalse((self.target / "good-skill" / "SKILL.md").is_symlink())
        self.assertFalse((self.target / "good-skill" / "skill.yaml").exists())

        rc_good, _, err_good = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "good-skill",
            ]
        )
        self.assertEqual(rc_good, 0, msg=err_good)
        self.assertTrue((self.target / "good-skill" / "SKILL.md").is_symlink())
        self.assertEqual(
            os.readlink(self.target / "good-skill" / "SKILL.md"),
            str((src_good / "SKILL.md").resolve()),
        )

        rc_force, _, err_force = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "conflict-skill",
                "--force",
            ]
        )
        self.assertEqual(rc_force, 0, msg=err_force)
        self.assertTrue((self.target / "conflict-skill" / "SKILL.md").is_symlink())
        self.assertEqual(
            os.readlink(self.target / "conflict-skill" / "SKILL.md"),
            str((src_conflict / "SKILL.md").resolve()),
        )

    def test_skill_md_symlink_policy_matches_subdirs(self) -> None:
        """SKILL.md symlink: 同一実体の相対→絶対正規化は自動許可、別リンク先は --force 必須。"""
        src_skill = _create_skill(
            self.source,
            "relink-skill",
            "---\nname: relink-skill\ndescription: Relink test\n---\n\n# Relink\n",
        )
        dst_dir = self.target / "relink-skill"
        dst_dir.mkdir(parents=True)

        # 1) 同一実体への相対 symlink は --force なしで絶対パスへ正規化される
        rel_target = os.path.relpath(src_skill / "SKILL.md", dst_dir)
        os.symlink(rel_target, dst_dir / "SKILL.md")
        rc_rel, out_rel, err_rel = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "relink-skill",
            ]
        )
        self.assertEqual(rc_rel, 0, msg=err_rel)
        self.assertIn("正規化", out_rel)
        self.assertEqual(
            os.readlink(dst_dir / "SKILL.md"),
            str((src_skill / "SKILL.md").resolve()),
        )

        # 2) 別ファイルへの symlink は --force なしでエラー停止
        other_md = self.base / "old-skill.md"
        other_md.write_text("old", encoding="utf-8")
        (dst_dir / "SKILL.md").unlink()
        os.symlink(str(other_md.resolve()), dst_dir / "SKILL.md")

        rc_no_force, _, err_no_force = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "relink-skill",
            ]
        )
        self.assertNotEqual(rc_no_force, 0)
        self.assertIn("--force", err_no_force)
        self.assertEqual(os.readlink(dst_dir / "SKILL.md"), str(other_md.resolve()))

        # 3) --force --dry-run では警告表示のみで変更なし
        rc_dry, out_dry, err_dry = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "relink-skill",
                "--force",
                "--dry-run",
            ]
        )
        self.assertEqual(rc_dry, 0, msg=err_dry)
        self.assertIn("[警告]", out_dry)
        self.assertEqual(os.readlink(dst_dir / "SKILL.md"), str(other_md.resolve()))

        # 4) --force で張り替え成功
        rc_force, _, err_force = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "relink-skill",
                "--force",
            ]
        )
        self.assertEqual(rc_force, 0, msg=err_force)
        self.assertEqual(
            os.readlink(dst_dir / "SKILL.md"),
            str((src_skill / "SKILL.md").resolve()),
        )

    def test_subdir_real_dir_and_different_symlink_require_force(self) -> None:
        src_skill = _create_skill(
            self.source,
            "sub-conflict",
            "---\nname: sub-conflict\ndescription: Subdir conflict test\n---\n\n# Sub\n",
            subdirs=("scripts", "assets"),
        )
        dst_dir = self.target / "sub-conflict"
        (dst_dir / "scripts").mkdir(parents=True)
        (dst_dir / "scripts" / "local.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        other_assets = self.base / "other-assets"
        other_assets.mkdir()
        os.symlink(str(other_assets.resolve()), dst_dir / "assets")

        rc, _, err = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "sub-conflict",
            ]
        )
        self.assertNotEqual(rc, 0)
        self.assertIn("実ディレクトリ", err)
        self.assertIn("リンク先", err)

        rc_force, _, err_force = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "sub-conflict",
                "--force",
            ]
        )
        self.assertEqual(rc_force, 0, msg=err_force)
        self.assertTrue((dst_dir / "scripts").is_symlink())
        self.assertEqual(
            os.readlink(dst_dir / "scripts"), str((src_skill / "scripts").resolve())
        )
        self.assertEqual(
            os.readlink(dst_dir / "assets"), str((src_skill / "assets").resolve())
        )
        # 一時退避ディレクトリが残っていないこと
        leftovers = [p.name for p in dst_dir.iterdir() if ".bak." in p.name]
        self.assertEqual(leftovers, [])

    def test_force_replace_dir_rolls_back_on_symlink_failure(self) -> None:
        """二段階置換で symlink 作成に失敗した場合、元ディレクトリが復元されること。"""
        src_skill = _create_skill(
            self.source,
            "rollback-skill",
            "---\nname: rollback-skill\ndescription: Rollback test\n---\n\n# Rollback\n",
            subdirs=("scripts",),
        )
        dst_dir = self.target / "rollback-skill"
        (dst_dir / "scripts").mkdir(parents=True)
        (dst_dir / "scripts" / "keep.txt").write_text("important", encoding="utf-8")

        real_symlink = os.symlink

        def failing_symlink(src: str, dst: str | Path, *args, **kwargs) -> None:
            if Path(dst) == dst_dir / "scripts":
                raise OSError("simulated symlink failure")
            real_symlink(src, dst, *args, **kwargs)

        with mock.patch("os.symlink", side_effect=failing_symlink):
            rc, _, err = _run_cli(
                [
                    "import",
                    "--source",
                    str(self.source),
                    "--target",
                    str(self.target),
                    "--skill",
                    "rollback-skill",
                    "--force",
                ]
            )

        self.assertNotEqual(rc, 0)
        self.assertIn("途中で失敗しました", err)
        self.assertIn("失敗箇所", err)
        self.assertIn("適用済み操作", err)
        # 実ディレクトリと中身が完全に復元されていること
        self.assertTrue((dst_dir / "scripts").is_dir())
        self.assertFalse((dst_dir / "scripts").is_symlink())
        self.assertEqual(
            (dst_dir / "scripts" / "keep.txt").read_text(encoding="utf-8"), "important"
        )
        leftovers = [p.name for p in dst_dir.iterdir() if ".bak." in p.name]
        self.assertEqual(leftovers, [])
        self.assertTrue((src_skill / "scripts").is_dir())

    def test_source_target_overlap_and_samefile_rejected(self) -> None:
        """source/target の同一・双方向包含・symlink 経由・ハードリンクを拒否する。"""
        src_skill = _create_skill(
            self.source,
            "overlap-skill",
            "---\nname: overlap-skill\ndescription: Overlap test\n---\n\n# Overlap\n",
        )
        original_content = (src_skill / "SKILL.md").read_text(encoding="utf-8")

        # 1) source == target
        rc_eq, _, err_eq = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.source),
                "--skill",
                "overlap-skill",
            ]
        )
        self.assertNotEqual(rc_eq, 0)
        self.assertIn("同一または包含関係", err_eq)

        # 2) target が source 配下（未存在パス含む）
        rc_sub, _, err_sub = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.source / "nested-uncreated" / "target"),
                "--skill",
                "overlap-skill",
            ]
        )
        self.assertNotEqual(rc_sub, 0)
        self.assertIn("同一または包含関係", err_sub)

        # 3) source が target 配下
        rc_par, _, err_par = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.base),
                "--skill",
                "overlap-skill",
            ]
        )
        self.assertNotEqual(rc_par, 0)
        self.assertIn("同一または包含関係", err_par)

        # 4) target が source を指す symlink
        sym_target = self.base / "sym-target"
        os.symlink(str(self.source), sym_target)
        rc_sym, _, err_sym = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(sym_target),
                "--skill",
                "overlap-skill",
            ]
        )
        self.assertNotEqual(rc_sym, 0)
        self.assertIn("同一または包含関係", err_sym)

        # 5) target/<skill> が source/<skill> を指す symlink
        self.target.mkdir(parents=True, exist_ok=True)
        os.symlink(str(src_skill), self.target / "overlap-skill")
        rc_sk_sym, _, err_sk_sym = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "overlap-skill",
            ]
        )
        self.assertNotEqual(rc_sk_sym, 0)
        self.assertIn("同一または包含関係", err_sk_sym)
        (self.target / "overlap-skill").unlink()

        # 6) target/<skill>/SKILL.md が正本 SKILL.md のハードリンク
        (self.target / "overlap-skill").mkdir(parents=True)
        os.link(src_skill / "SKILL.md", self.target / "overlap-skill" / "SKILL.md")
        rc_hl, _, err_hl = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "overlap-skill",
                "--force",
            ]
        )
        self.assertNotEqual(rc_hl, 0)
        self.assertIn("同一の実体", err_hl)

        # 正本 SKILL.md が破壊されていないこと
        self.assertFalse((src_skill / "SKILL.md").is_symlink())
        self.assertEqual((src_skill / "SKILL.md").read_text(encoding="utf-8"), original_content)

    def test_source_outside_symlink_rejected_but_inside_allowed(self) -> None:
        """正本ルート外を指す symlink は拒否し、正本ルート内 symlink は許可する。"""
        outside_md = self.base / "outside-SKILL.md"
        outside_md.write_text(
            "---\nname: ext-md\ndescription: Outside md\n---\n\n# Ext\n",
            encoding="utf-8",
        )
        (self.source / "ext-md").mkdir()
        os.symlink(str(outside_md), self.source / "ext-md" / "SKILL.md")

        rc_md, _, err_md = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "ext-md",
            ]
        )
        self.assertNotEqual(rc_md, 0)
        self.assertIn("正本ルート外", err_md)

        outside_scripts = self.base / "outside-scripts"
        outside_scripts.mkdir()
        src_ext_sub = _create_skill(
            self.source,
            "ext-sub",
            "---\nname: ext-sub\ndescription: Outside subdir\n---\n\n# ExtSub\n",
        )
        os.symlink(str(outside_scripts), src_ext_sub / "scripts")
        rc_sub, _, err_sub = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "ext-sub",
            ]
        )
        self.assertNotEqual(rc_sub, 0)
        self.assertIn("正本ルート外", err_sub)

        # 正本ルート内を指す symlink は許可される
        shared_scripts = self.source / "_shared_scripts"
        shared_scripts.mkdir()
        src_in = _create_skill(
            self.source,
            "inside-sym",
            "---\nname: inside-sym\ndescription: Inside symlink\n---\n\n# In\n",
        )
        os.symlink(str(shared_scripts), src_in / "scripts")
        rc_in, _, err_in = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "inside-sym",
            ]
        )
        self.assertEqual(rc_in, 0, msg=err_in)

    def test_unknown_keys_in_skill_yaml_protected_and_reported(self) -> None:
        """既存 skill.yaml の未知キーは --force なしエラー、check でドリフト、--force --dry-run で警告表示。"""
        _create_skill(
            self.source,
            "managed-skill",
            "---\nname: managed-skill\ndescription: Managed skill\n---\n\n# Managed\n",
        )
        dst_dir = self.target / "managed-skill"
        dst_dir.mkdir(parents=True)
        (dst_dir / "skill.yaml").write_text(
            'name: "managed-skill"\n'
            'title: "カスタム"\n'
            'description: "Managed skill"\n'
            'category: "Ops"\n'
            "include_in_prompt: false\n"
            "managed: true\n"
            "skill_improvement:\n"
            "  enabled: true\n"
            "  interval: daily\n",
            encoding="utf-8",
        )
        os.symlink(
            str((self.source / "managed-skill" / "SKILL.md").resolve()),
            dst_dir / "SKILL.md",
        )

        # 1) --force なし import はエラー停止し、既存 skill.yaml を変更しない
        before_bytes = (dst_dir / "skill.yaml").read_bytes()
        rc_no, _, err_no = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "managed-skill",
            ]
        )
        self.assertNotEqual(rc_no, 0)
        self.assertIn("managed", err_no)
        self.assertIn("skill_improvement", err_no)
        self.assertEqual((dst_dir / "skill.yaml").read_bytes(), before_bytes)

        # 2) check でもドリフト報告される
        rc_chk, out_chk, _ = _run_cli(
            [
                "check",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "managed-skill",
            ]
        )
        self.assertNotEqual(rc_chk, 0)
        self.assertIn("未知キー", out_chk)
        self.assertIn("managed", out_chk)
        self.assertIn("skill_improvement", out_chk)

        # 3) --force --dry-run では削除対象キー一覧を警告表示し、書き込まない
        rc_dry, out_dry, err_dry = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "managed-skill",
                "--force",
                "--dry-run",
            ]
        )
        self.assertEqual(rc_dry, 0, msg=err_dry)
        self.assertIn("[警告]", out_dry)
        self.assertIn("managed, skill_improvement", out_dry)
        self.assertEqual((dst_dir / "skill.yaml").read_bytes(), before_bytes)

        # 4) --force import で既知値を保持しつつ未知キーを削除し、check 通過
        rc_force, _, err_force = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "managed-skill",
                "--force",
            ]
        )
        self.assertEqual(rc_force, 0, msg=err_force)
        parsed = sync_skills.parse_existing_skill_yaml(dst_dir / "skill.yaml")
        self.assertEqual(parsed.unknown_keys, ())
        self.assertEqual(parsed.values["title"], "カスタム")
        self.assertEqual(parsed.values["category"], "Ops")
        self.assertIs(parsed.values["include_in_prompt"], False)

        rc_chk2, _, err_chk2 = _run_cli(
            [
                "check",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "managed-skill",
            ]
        )
        self.assertEqual(rc_chk2, 0, msg=err_chk2)

    def test_dangling_subdir_symlink_detected_and_removed(self) -> None:
        """正本から付随ディレクトリ削除後の古い symlink を check で検知し import で削除する。"""
        src_skill = _create_skill(
            self.source,
            "stale-sub",
            "---\nname: stale-sub\ndescription: Stale subdir test\n---\n\n# Stale\n",
            subdirs=("scripts",),
        )
        rc, _, err = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "stale-sub",
            ]
        )
        self.assertEqual(rc, 0, msg=err)

        # 取り込み先に正本外を指す無関係な assets symlink も配置しておく（削除されないこと）
        external_assets = self.base / "user-assets"
        external_assets.mkdir()
        os.symlink(str(external_assets), self.target / "stale-sub" / "assets")

        # 正本から scripts/ を削除
        shutil.rmtree(src_skill / "scripts")

        # check で古い symlink をドリフト検知
        rc_chk, out_chk, _ = _run_cli(
            [
                "check",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "stale-sub",
            ]
        )
        self.assertNotEqual(rc_chk, 0)
        self.assertIn("scripts/", out_chk)
        self.assertIn("古い symlink", out_chk)

        # import で削除され、無関係な assets symlink は残る
        rc_imp, out_imp, err_imp = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "stale-sub",
            ]
        )
        self.assertEqual(rc_imp, 0, msg=err_imp)
        self.assertIn("古い symlink を削除", out_imp)
        self.assertFalse(os.path.lexists(self.target / "stale-sub" / "scripts"))
        self.assertTrue((self.target / "stale-sub" / "assets").is_symlink())

        rc_chk2, _, err_chk2 = _run_cli(
            [
                "check",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "stale-sub",
            ]
        )
        self.assertEqual(rc_chk2, 0, msg=err_chk2)

    def test_yaml_roundtrip_special_values_bom_markers_and_rejects_unsupported(self) -> None:
        """YAML 出力の型化け防止・C1/行区切りエスケープ・BOM/マーカー・非対応構文拒否を検証。"""
        special_values = [
            "2026-01-01",
            "10:20",
            "0123",
            "true",
            "yes",
            "null",
            "a: b # c",
            "line1\nline2\t\"quote\"\\slash",
            "C1:\x85\x90 LS:\u2028 PS:\u2029",
            "全角スペース末尾\u3000",
        ]
        for val in special_values:
            serialized = sync_skills.format_yaml_string(val)
            self.assertTrue(serialized.startswith('"') and serialized.endswith('"'))
            if "\x85" in val:
                self.assertIn("\\u0085", serialized)
                self.assertIn("\\u0090", serialized)
                self.assertIn("\\u2028", serialized)
                self.assertIn("\\u2029", serialized)
            rendered = sync_skills.render_skill_yaml(
                name="yaml-rt",
                title=val,
                description=val,
                category=val,
                include_in_prompt=True,
            )
            tmp_yaml = self.base / "rt.yaml"
            tmp_yaml.write_bytes(rendered)
            parsed = sync_skills.parse_existing_skill_yaml(tmp_yaml).values
            self.assertEqual(parsed["title"], val)
            self.assertEqual(parsed["description"], val)
            self.assertEqual(parsed["category"], val)

        # BOM + --- / ... ドキュメントマーカー + 末尾全角スペース保持
        bom_yaml = self.base / "bom.yaml"
        bom_yaml.write_text(
            "\ufeff---\n"
            "name: bom-skill\n"
            "title: タイトル\u3000\n"
            "description: ok\n"
            "category: Productivity\n"
            "include_in_prompt: true\n"
            "...\n"
            "# trailing comment\n",
            encoding="utf-8",
        )
        parsed_bom = sync_skills.parse_existing_skill_yaml(bom_yaml).values
        self.assertEqual(parsed_bom["title"], "タイトル\u3000")

        # 非対応構文は誤受理せず明示エラー
        bad_cases = [
            ("inline_comment_continuation", "title: Foo # comment\n  continued\n"),
            ("flow_sequence", "description: [a, b]\n"),
            ("flow_mapping", "description: {a: 1}\n"),
            ("anchor", "description: &anc value\n"),
            ("alias", "description: *anc\n"),
            ("tag", "description: !!str value\n"),
            ("bad_block_header", "description: >invalid\n  line\n"),
            ("unquoted_colon_space", "description: foo: bar\n"),
            ("duplicate_key", "name: a\nname: b\n"),
            ("multi_doc", "---\nname: a\n---\nname: b\n"),
        ]
        for label, body in bad_cases:
            with self.subTest(case=label):
                with self.assertRaises(sync_skills.SkillSyncError):
                    sync_skills.parse_yaml_mapping(body, label)

    def test_atomic_write_respects_umask_and_preserves_existing_mode(self) -> None:
        """新規 skill.yaml は umask を反映し、既存ファイルはモードを引き継ぐ。"""
        _create_skill(
            self.source,
            "mode-skill",
            "---\nname: mode-skill\ndescription: Initial\n---\n\n# Mode\n",
        )
        old_umask = os.umask(0o077)
        try:
            rc, _, err = _run_cli(
                [
                    "import",
                    "--source",
                    str(self.source),
                    "--target",
                    str(self.target),
                    "--skill",
                    "mode-skill",
                ]
            )
            self.assertEqual(rc, 0, msg=err)
            yaml_path = self.target / "mode-skill" / "skill.yaml"
            self.assertEqual(stat.S_IMODE(yaml_path.stat().st_mode), 0o600)

            # 既存ファイルのモードを 0o640 に変更し、更新後も維持されることを確認
            os.chmod(yaml_path, 0o640)
            (self.source / "mode-skill" / "SKILL.md").write_text(
                "---\nname: mode-skill\ndescription: Updated\n---\n\n# Mode\n",
                encoding="utf-8",
            )
            rc2, _, err2 = _run_cli(
                [
                    "import",
                    "--source",
                    str(self.source),
                    "--target",
                    str(self.target),
                    "--skill",
                    "mode-skill",
                ]
            )
            self.assertEqual(rc2, 0, msg=err2)
            self.assertEqual(stat.S_IMODE(yaml_path.stat().st_mode), 0o640)
        finally:
            os.umask(old_umask)

    def test_skill_yaml_symlink_and_empty_title_consistency(self) -> None:
        """skill.yaml の symlink 保護と空 title/category の import/check 一貫性を検証。"""
        src_skill = _create_skill(
            self.source,
            "yaml-consist",
            "---\nname: yaml-consist\ndescription: Consistency test\n---\n\n# Default Title\n",
        )
        dst_dir = self.target / "yaml-consist"
        dst_dir.mkdir(parents=True)
        os.symlink(str((src_skill / "SKILL.md").resolve()), dst_dir / "SKILL.md")

        # 1) skill.yaml が symlink -> check でドリフト、import は --force 必須
        external_yaml = self.base / "ext.yaml"
        external_yaml.write_text(
            'name: "yaml-consist"\ntitle: "Ext"\ndescription: "Consistency test"\n'
            'category: "Productivity"\ninclude_in_prompt: true\n',
            encoding="utf-8",
        )
        os.symlink(str(external_yaml), dst_dir / "skill.yaml")

        rc_chk, out_chk, _ = _run_cli(
            [
                "check",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "yaml-consist",
            ]
        )
        self.assertNotEqual(rc_chk, 0)
        self.assertIn("通常ファイルではありません", out_chk)

        rc_imp_no, _, err_imp_no = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "yaml-consist",
            ]
        )
        self.assertNotEqual(rc_imp_no, 0)
        self.assertIn("--force", err_imp_no)

        rc_imp_force, _, err_imp_force = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "yaml-consist",
                "--force",
            ]
        )
        self.assertEqual(rc_imp_force, 0, msg=err_imp_force)
        self.assertFalse((dst_dir / "skill.yaml").is_symlink())

        # 2) 空 title / 空白のみ category -> check でドリフト検知し、import で補完後に check 通過
        (dst_dir / "skill.yaml").write_text(
            'name: "yaml-consist"\n'
            'title: ""\n'
            'description: "Consistency test"\n'
            'category: "   "\n'
            "include_in_prompt: true\n",
            encoding="utf-8",
        )
        rc_empty_chk, out_empty_chk, _ = _run_cli(
            [
                "check",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "yaml-consist",
            ]
        )
        self.assertNotEqual(rc_empty_chk, 0)
        self.assertIn("'title' が空です", out_empty_chk)
        self.assertIn("'category' が空です", out_empty_chk)

        rc_fix, _, err_fix = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "yaml-consist",
            ]
        )
        self.assertEqual(rc_fix, 0, msg=err_fix)
        fixed = sync_skills.parse_existing_skill_yaml(dst_dir / "skill.yaml").values
        self.assertEqual(fixed["title"], "Default Title")
        self.assertEqual(fixed["category"], "Productivity")

        rc_final, _, err_final = _run_cli(
            [
                "check",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "yaml-consist",
            ]
        )
        self.assertEqual(rc_final, 0, msg=err_final)

    def test_duplicate_skill_option_and_check_missing_target(self) -> None:
        """--skill 重複指定が重複排除され、check 時の target 未存在もドリフトとして扱われる。"""
        _create_skill(
            self.source,
            "dup-skill",
            "---\nname: dup-skill\ndescription: Dup test\n---\n\n# Dup\n",
        )
        # target 未存在での check
        rc_missing, out_missing, err_missing = _run_cli(
            [
                "check",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "dup-skill",
            ]
        )
        self.assertNotEqual(rc_missing, 0)
        self.assertEqual(err_missing, "")
        self.assertIn("取り込み先ディレクトリが存在しません", out_missing)

        # --skill 重複指定での import
        rc_dup, out_dup, err_dup = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "dup-skill",
                "--skill",
                "dup-skill",
            ]
        )
        self.assertEqual(rc_dup, 0, msg=err_dup)
        self.assertIn("1 件のスキルを同期しました", out_dup)
        self.assertEqual(out_dup.count("スキル 'dup-skill'"), 1)

    def test_frontmatter_folded_and_quoted_styles_and_missing_fields(self) -> None:
        _create_skill(
            self.source,
            "folded-skill",
            "---\n"
            "name: folded-skill\n"
            "description: >-\n"
            "  Para 1 line A\n"
            "  Para 1 line B\n"
            "\n"
            "  Para 2 line C\n"
            "---\n\n# Folded\n",
        )
        _create_skill(
            self.source,
            "dquote-skill",
            '---\n'
            'name: "dquote-skill"\n'
            'description: "Contains: colon, \\"quotes\\", backslash \\\\ and #hash"\n'
            '---\n\n# Double "Quoted" Title: Test\n',
        )
        _create_skill(
            self.source,
            "squote-skill",
            "---\n"
            "name: 'squote-skill'\n"
            "description: 'It''s a single-quoted: description'\n"
            "---\n\n# Single\n",
        )

        rc, _, err = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "folded-skill",
                "--skill",
                "dquote-skill",
                "--skill",
                "squote-skill",
            ]
        )
        self.assertEqual(rc, 0, msg=err)

        folded = sync_skills.parse_existing_skill_yaml(
            self.target / "folded-skill" / "skill.yaml"
        ).values
        self.assertEqual(
            folded["description"], "Para 1 line A Para 1 line B\nPara 2 line C"
        )

        dquote = sync_skills.parse_existing_skill_yaml(
            self.target / "dquote-skill" / "skill.yaml"
        ).values
        self.assertEqual(
            dquote["description"], 'Contains: colon, "quotes", backslash \\ and #hash'
        )
        self.assertEqual(dquote["title"], 'Double "Quoted" Title: Test')

        squote = sync_skills.parse_existing_skill_yaml(
            self.target / "squote-skill" / "skill.yaml"
        ).values
        self.assertEqual(squote["description"], "It's a single-quoted: description")

        rc_chk, out_chk, err_chk = _run_cli(
            [
                "check",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "folded-skill",
                "--skill",
                "dquote-skill",
                "--skill",
                "squote-skill",
            ]
        )
        self.assertEqual(rc_chk, 0, msg=f"out={out_chk}, err={err_chk}")

        _create_skill(
            self.source,
            "missing-desc",
            "---\nname: missing-desc\n---\n\n# Missing\n",
        )
        rc_miss, _, err_miss = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "missing-desc",
            ]
        )
        self.assertNotEqual(rc_miss, 0)
        self.assertIn("description", err_miss)

    def test_name_mismatch_and_invalid_names_error(self) -> None:
        _create_skill(
            self.source,
            "dir-name",
            "---\nname: other-name\ndescription: Mismatch\n---\n\n# Mismatch\n",
        )
        rc, _, err = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "dir-name",
            ]
        )
        self.assertNotEqual(rc, 0)
        self.assertIn("一致しません", err)

        for bad_name in ("UpperCase", "with_underscore", "-leading", "trailing-", "../escape"):
            rc_bad, _, err_bad = _run_cli(
                [
                    "import",
                    "--source",
                    str(self.source),
                    "--target",
                    str(self.target),
                    f"--skill={bad_name}",
                ]
            )
            self.assertNotEqual(rc_bad, 0, msg=f"bad_name={bad_name} should fail")
            self.assertIn("不正", err_bad)

        _create_skill(
            self.source,
            "valid-dir",
            "---\nname: -bad-name\ndescription: Invalid fm name\n---\n\n# Bad\n",
        )
        rc_fm, _, err_fm = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "valid-dir",
            ]
        )
        self.assertNotEqual(rc_fm, 0)
        self.assertIn("不正", err_fm)

    def test_dry_run_does_not_write_files(self) -> None:
        _create_skill(
            self.source,
            "dry-skill",
            "---\nname: dry-skill\ndescription: Dry run skill\n---\n\n# Dry\n",
            subdirs=("scripts",),
        )
        rc, out, err = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "dry-skill",
                "--dry-run",
            ]
        )
        self.assertEqual(rc, 0, msg=err)
        self.assertIn("[dry-run]", out)
        self.assertFalse(self.target.exists())

    def test_repo_agents_skills_integration(self) -> None:
        """本リポジトリの .agents/skills 実体を使った import -> check 統合テスト。"""
        repo_skills = REPO_ROOT / ".agents" / "skills"
        rc, _, err = _run_cli(
            [
                "import",
                "--source",
                str(repo_skills),
                "--target",
                str(self.target),
                "--skill",
                "agent-hub-artifacts",
                "--skill",
                "agent-hub-delegation",
            ]
        )
        self.assertEqual(rc, 0, msg=err)
        self.assertTrue((self.target / "agent-hub-artifacts" / "SKILL.md").is_symlink())
        self.assertTrue((self.target / "agent-hub-delegation" / "SKILL.md").is_symlink())
        self.assertFalse((self.target / "agent-hub-gemini-tasks").exists())

        rc_chk, out_chk, err_chk = _run_cli(
            [
                "check",
                "--source",
                str(repo_skills),
                "--target",
                str(self.target),
                "--skill",
                "agent-hub-artifacts",
                "--skill",
                "agent-hub-delegation",
            ]
        )
        self.assertEqual(rc_chk, 0, msg=f"out={out_chk}, err={err_chk}")

    def test_shared_source_root_symlink_stale_detected_and_removed(self) -> None:
        """正本ルート内共有ディレクトリへの symlink を正本側で削除した後、stale 検知・削除されること。"""
        shared_dir = self.source / "_shared"
        shared_dir.mkdir()
        (shared_dir / "helper.py").write_text("print('ok')\n", encoding="utf-8")

        src_skill = _create_skill(
            self.source,
            "shared-sub",
            "---\nname: shared-sub\ndescription: Shared subdir symlink test\n---\n\n# Shared\n",
        )
        os.symlink(str(shared_dir), src_skill / "scripts")

        rc, _, err = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "shared-sub",
            ]
        )
        self.assertEqual(rc, 0, msg=err)
        self.assertEqual(
            os.readlink(self.target / "shared-sub" / "scripts"),
            str(shared_dir.resolve()),
        )

        # 正本ルート外を指す無関係な symlink は削除対象外であること
        external_assets = self.base / "external-assets"
        external_assets.mkdir()
        os.symlink(str(external_assets), self.target / "shared-sub" / "assets")

        # 共有ディレクトリ本体 (_shared) は残したまま、スキル側 symlink のみ削除
        (src_skill / "scripts").unlink()

        rc_chk, out_chk, _ = _run_cli(
            [
                "check",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "shared-sub",
            ]
        )
        self.assertNotEqual(rc_chk, 0)
        self.assertIn("scripts/", out_chk)
        self.assertIn("古い symlink", out_chk)

        rc_imp, out_imp, err_imp = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "shared-sub",
            ]
        )
        self.assertEqual(rc_imp, 0, msg=err_imp)
        self.assertIn("古い symlink を削除", out_imp)
        self.assertFalse(os.path.lexists(self.target / "shared-sub" / "scripts"))
        self.assertTrue((self.target / "shared-sub" / "assets").is_symlink())
        self.assertTrue(shared_dir.is_dir())

        rc_chk2, _, err_chk2 = _run_cli(
            [
                "check",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "shared-sub",
            ]
        )
        self.assertEqual(rc_chk2, 0, msg=err_chk2)

    def test_circular_symlink_handled_and_force_relinks_target(self) -> None:
        """循環 symlink でクラッシュせず SkillSyncError になり、既存 symlink は --force で張り替え可能。"""
        # 1) 正本側の循環 symlink（SKILL.md / scripts）は未捕捉クラッシュせず事前検証エラー
        loop_src = self.source / "loop-src"
        loop_src.mkdir()
        os.symlink(str(loop_src / "loop_b"), loop_src / "SKILL.md")
        os.symlink(str(loop_src / "SKILL.md"), loop_src / "loop_b")
        rc_src, _, err_src = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "loop-src",
            ]
        )
        self.assertNotEqual(rc_src, 0)
        self.assertIn("パス解決に失敗", err_src)

        loop_sub_src = _create_skill(
            self.source,
            "loop-sub-src",
            "---\nname: loop-sub-src\ndescription: Loop subdir in source\n---\n\n# LoopSub\n",
        )
        os.symlink(str(loop_sub_src / "scripts_b"), loop_sub_src / "scripts")
        os.symlink(str(loop_sub_src / "scripts"), loop_sub_src / "scripts_b")
        rc_sub_src, _, err_sub_src = _run_cli(
            [
                "check",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "loop-sub-src",
            ]
        )
        self.assertNotEqual(rc_sub_src, 0)
        self.assertIn("パス解決に失敗", err_sub_src)

        # 2) 取り込み先の既存 symlink が循環 symlink の場合
        good_src = _create_skill(
            self.source,
            "loop-dst",
            "---\nname: loop-dst\ndescription: Loop in target\n---\n\n# LoopDst\n",
            subdirs=("scripts",),
        )
        dst_dir = self.target / "loop-dst"
        dst_dir.mkdir(parents=True)
        os.symlink("SKILL.md", dst_dir / "SKILL.md")
        os.symlink("scripts_loop", dst_dir / "scripts")
        os.symlink("scripts", dst_dir / "scripts_loop")
        # 正本に存在しない任意サブディレクトリに無関係な循環 symlink があってもクラッシュしないこと
        os.symlink("assets", dst_dir / "assets")

        # check はドリフト検知（クラッシュしない）
        rc_chk, out_chk, err_chk = _run_cli(
            [
                "check",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "loop-dst",
            ]
        )
        self.assertNotEqual(rc_chk, 0)
        self.assertEqual(err_chk, "")
        self.assertIn("SKILL.md", out_chk)
        self.assertIn("scripts/", out_chk)

        # --force なしの import は解決不可エラー（--force 案内あり）
        rc_no, _, err_no = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "loop-dst",
            ]
        )
        self.assertNotEqual(rc_no, 0)
        self.assertIn("--force", err_no)
        self.assertEqual(os.readlink(dst_dir / "SKILL.md"), "SKILL.md")

        # --force --dry-run は警告を出して変更なし
        rc_dry, out_dry, err_dry = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "loop-dst",
                "--force",
                "--dry-run",
            ]
        )
        self.assertEqual(rc_dry, 0, msg=err_dry)
        self.assertIn("[警告]", out_dry)
        self.assertEqual(os.readlink(dst_dir / "SKILL.md"), "SKILL.md")

        # --force で張り替え成功し、無関係な assets は維持され、check 通過
        rc_force, _, err_force = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "loop-dst",
                "--force",
            ]
        )
        self.assertEqual(rc_force, 0, msg=err_force)
        self.assertEqual(
            os.readlink(dst_dir / "SKILL.md"),
            str((good_src / "SKILL.md").resolve()),
        )
        self.assertEqual(
            os.readlink(dst_dir / "scripts"),
            str((good_src / "scripts").resolve()),
        )
        self.assertTrue((dst_dir / "assets").is_symlink())

        rc_chk2, _, err_chk2 = _run_cli(
            [
                "check",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "loop-dst",
            ]
        )
        self.assertEqual(rc_chk2, 0, msg=err_chk2)

        # 3) --target 自体および target/<skill> の循環 symlink もクラッシュせずエラー
        loop_root_a = self.base / "loop-root-a"
        loop_root_b = self.base / "loop-root-b"
        os.symlink(str(loop_root_b), loop_root_a)
        os.symlink(str(loop_root_a), loop_root_b)
        rc_root, _, err_root = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(loop_root_a),
                "--skill",
                "loop-dst",
            ]
        )
        self.assertNotEqual(rc_root, 0)
        self.assertIn("symlink", err_root)

        self.target.mkdir(exist_ok=True)
        loop_skill_target = self.target / "loop-skill-dir"
        _create_skill(
            self.source,
            "loop-skill-dir",
            "---\nname: loop-skill-dir\ndescription: Target skill dir loop\n---\n\n# LoopSkillDir\n",
        )
        os.symlink(str(loop_skill_target), loop_skill_target)
        rc_sk, _, err_sk = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "loop-skill-dir",
            ]
        )
        self.assertNotEqual(rc_sk, 0)
        self.assertIn("パス解決に失敗", err_sk)

    def test_invalid_unicode_escapes_raise_skill_sync_error(self) -> None:
        """コードポイント上限超え \\U とサロゲート領域 \\u/\\U を SkillSyncError にする。"""
        bad_escapes = [
            ("U_over_max", 'description: "\\U00110000"\n'),
            ("U_ffffffff", 'description: "\\UFFFFFFFF"\n'),
            ("u_surrogate_low", 'description: "\\uD800"\n'),
            ("u_surrogate_high", 'description: "\\uDFFF"\n'),
            ("u_surrogate_pair_elem", 'description: "\\uD83D\\uDE00"\n'),
            ("U_surrogate", 'description: "\\U0000D800"\n'),
        ]
        for label, body in bad_escapes:
            with self.subTest(case=label):
                with self.assertRaises(sync_skills.SkillSyncError):
                    sync_skills.parse_yaml_mapping(body, label)

        # CLI 経由でも未捕捉例外ではなくエラー終了すること
        _create_skill(
            self.source,
            "bad-unicode",
            '---\nname: bad-unicode\ndescription: "bad \\uD800 escape"\n---\n\n# Bad\n',
        )
        rc, _, err = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "bad-unicode",
            ]
        )
        self.assertNotEqual(rc, 0)
        self.assertIn("不正な Unicode コードポイント", err)

        # 正常な BMP / 非 BMP エスケープは通ること
        ok_parsed = sync_skills.parse_yaml_mapping(
            'description: "\\u3042\\U0001F600"\n', "ok"
        )
        self.assertEqual(ok_parsed["description"].value, "あ😀")

    def test_block_scalar_keep_chomp_at_eof_matches_pyyaml(self) -> None:
        """|+ / >+ 等のブロックスカラー末尾改行処理が EOF でも PyYAML と一致すること。"""
        cases = [
            ("literal_keep_eof_nl", "d: |+\n  hello\n", "hello\n"),
            ("literal_keep_eof_no_nl", "d: |+\n  hello", "hello"),
            ("literal_keep_eof_two_nl", "d: |+\n  hello\n\n", "hello\n\n"),
            ("literal_keep_eof_three_nl", "d: |+\n  hello\n\n\n", "hello\n\n\n"),
            ("folded_keep_eof_nl", "d: >+\n  hello\n  world\n", "hello world\n"),
            ("folded_keep_eof_no_nl", "d: >+\n  hello\n  world", "hello world"),
            ("folded_keep_eof_two_nl", "d: >+\n  hello\n  world\n\n", "hello world\n\n"),
            ("literal_clip_eof_nl", "d: |\n  hello\n", "hello\n"),
            ("literal_clip_eof_no_nl", "d: |\n  hello", "hello"),
            ("literal_strip_eof_nl", "d: |-\n  hello\n", "hello"),
            ("literal_keep_mid_doc", "d: |+\n  hello\nnext: 1\n", "hello\n"),
            ("literal_keep_mid_doc_blank", "d: |+\n  hello\n\nnext: 1\n", "hello\n\n"),
            ("literal_keep_empty_one_blank", "d: |+\n\n", "\n"),
            ("literal_keep_empty_no_blank", "d: |+\n", ""),
            ("literal_keep_empty_eof_no_nl", "d: |+", ""),
        ]
        try:
            import yaml as pyyaml  # type: ignore[import-not-found]
        except ImportError:
            pyyaml = None

        for label, body, expected in cases:
            with self.subTest(case=label):
                actual = sync_skills.parse_yaml_mapping(body, label)["d"].value
                self.assertEqual(actual, expected)
                if pyyaml is not None:
                    self.assertEqual(actual, pyyaml.safe_load(body)["d"])

        # SKILL.md frontmatter でも |+ / >+ の末尾改行が正しく扱われること
        _create_skill(
            self.source,
            "keep-fm",
            "---\nname: keep-fm\ndescription: |+\n  line1\n---\n\n# Keep\n",
        )
        _create_skill(
            self.source,
            "keep-fm-blank",
            "---\nname: keep-fm-blank\ndescription: >+\n  line1\n  line2\n\n---\n\n# KeepBlank\n",
        )
        rc, _, err = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(self.target),
                "--skill",
                "keep-fm",
                "--skill",
                "keep-fm-blank",
            ]
        )
        self.assertEqual(rc, 0, msg=err)
        self.assertEqual(
            sync_skills.parse_existing_skill_yaml(
                self.target / "keep-fm" / "skill.yaml"
            ).values["description"],
            "line1\n",
        )
        self.assertEqual(
            sync_skills.parse_existing_skill_yaml(
                self.target / "keep-fm-blank" / "skill.yaml"
            ).values["description"],
            "line1 line2\n\n",
        )

    def test_target_broken_symlink_and_file_ancestor_rejected_in_precheck(self) -> None:
        """--target が壊れた symlink や通常ファイル配下のとき事前検証で弾くこと。"""
        _create_skill(
            self.source,
            "precheck-skill",
            "---\nname: precheck-skill\ndescription: Target precheck test\n---\n\n# Precheck\n",
        )

        # 1) --target が broken symlink
        broken_target = self.base / "broken-target"
        os.symlink(str(self.base / "does-not-exist"), broken_target)
        for cmd in ("import", "check"):
            argv = [
                cmd,
                "--source",
                str(self.source),
                "--target",
                str(broken_target),
                "--skill",
                "precheck-skill",
            ]
            if cmd == "import":
                argv.append("--dry-run")
            rc, _, err = _run_cli(argv)
            self.assertNotEqual(rc, 0, msg=f"cmd={cmd}")
            self.assertIn("壊れた symlink", err)
            self.assertNotIn("途中で失敗", err)

        # 2) --target の親が通常ファイル
        reg_file = self.base / "not-a-dir"
        reg_file.write_text("file\n", encoding="utf-8")
        under_file_target = reg_file / "nested" / "target"
        for cmd in ("import", "check"):
            argv = [
                cmd,
                "--source",
                str(self.source),
                "--target",
                str(under_file_target),
                "--skill",
                "precheck-skill",
            ]
            rc, _, err = _run_cli(argv)
            self.assertNotEqual(rc, 0, msg=f"cmd={cmd}")
            self.assertIn("親パスがディレクトリではありません", err)
            self.assertNotIn("途中で失敗", err)

        # 3) --target の親が broken symlink
        under_broken_target = broken_target / "nested" / "target"
        rc_ub, _, err_ub = _run_cli(
            [
                "import",
                "--source",
                str(self.source),
                "--target",
                str(under_broken_target),
                "--skill",
                "precheck-skill",
            ]
        )
        self.assertNotEqual(rc_ub, 0)
        self.assertIn("親パスが壊れた symlink", err_ub)
        self.assertNotIn("途中で失敗", err_ub)

    def test_plain_null_literals_parsed_as_none_and_quoted_kept_as_string(self) -> None:
        """プレーン値 null/Null/NULL/~ は None として扱い、クォート時は文字列を保持する。"""
        for lit in ("null", "Null", "NULL", "~"):
            with self.subTest(literal=lit):
                parsed = sync_skills.parse_yaml_mapping(
                    f"plain: {lit}\n"
                    f"commented: {lit} # comment\n"
                    f'dquoted: "{lit}"\n'
                    f"squoted: '{lit}'\n",
                    f"null-{lit}",
                )
                self.assertIsNone(parsed["plain"].value)
                self.assertIsNone(parsed["commented"].value)
                self.assertEqual(parsed["dquoted"].value, lit)
                self.assertEqual(parsed["squoted"].value, lit)

        # SKILL.md の description: null / ~ は必須フィールド欠落として拒否される
        for idx, lit in enumerate(("null", "Null", "NULL", "~")):
            skill_name = f"null-desc-{idx}"
            _create_skill(
                self.source,
                skill_name,
                f"---\nname: {skill_name}\ndescription: {lit}\n---\n\n# Null\n",
            )
            rc, _, err = _run_cli(
                [
                    "import",
                    "--source",
                    str(self.source),
                    "--target",
                    str(self.target),
                    "--skill",
                    skill_name,
                ]
            )
            self.assertNotEqual(rc, 0, msg=f"lit={lit}")
            self.assertIn("description", err)

        # 既存 skill.yaml に非クォート null / ~ がある場合は文字列ではないエラーになる
        bad_yaml = self.base / "null-title.yaml"
        bad_yaml.write_text(
            "name: sample\n"
            "title: ~\n"
            "description: ok\n"
            "category: Productivity\n"
            "include_in_prompt: true\n",
            encoding="utf-8",
        )
        with self.assertRaises(sync_skills.SkillSyncError):
            sync_skills.parse_existing_skill_yaml(bad_yaml)

    def test_docs_and_readme_directory_tree_reflect_skill_sync(self) -> None:
        """README.md のディレクトリ構成ツリーと docs/skills.md の記述整合を確認する。"""
        readme_text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("├── skills.md", readme_text)
        self.assertIn("├── scripts/", readme_text)
        self.assertIn("sync_skills.py", readme_text)

        skills_doc = (REPO_ROOT / "docs" / "skills.md").read_text(encoding="utf-8")
        self.assertIn("正本ルート配下", skills_doc)


if __name__ == "__main__":
    unittest.main()
