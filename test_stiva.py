#!/usr/bin/env python3
"""Tests for stiva. No dependencies: python3 test_stiva.py

The invariants they defend, worst first:
  1. nothing is deleted before the verification passes
  2. the trace (breadcrumb + manifest) is written BEFORE the removal
  3. running the same plan again does no harm
  4. without a valid token nothing runs
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).parent
STIVA = HERE / "stiva.py"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stiva-test-"))
        self.source = self.tmp / "drive"
        self.archive = self.tmp / "ssd"
        self.state = self.tmp / "state"
        (self.source / "Personal" / "Backup").mkdir(parents=True)
        (self.source / "Work").mkdir(parents=True)
        self.archive.mkdir()

        self.big = self.source / "Personal" / "Backup" / "big.zip"
        self.big.write_bytes(b"x" * 2_000_000)
        self.small = self.source / "Work" / "small.txt"
        self.small.write_text("hello")
        self.folder = self.source / "Work" / "material"
        self.folder.mkdir()
        (self.folder / "a.bin").write_bytes(b"a" * 500_000)
        (self.folder / "b.bin").write_bytes(b"b" * 300_000)
        self.native = self.source / "Work" / "document.gdoc"
        self.native.write_text('{"url": "https://docs.example.com/..."}')

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def stiva(self, *arguments):
        env = dict(os.environ, STIVA_STATE=str(self.state))
        env.pop("STIVA_STATO", None)
        return subprocess.run(
            [sys.executable, str(STIVA), *arguments],
            capture_output=True, text=True, env=env,
        )

    def write_plan(self, items, verify="size", name="plan.toml"):
        lines = [
            "version = 1",
            f'source = "{self.source}"',
            "[archive]",
            f'root = "{self.archive}"',
            'label = "testdisk"',
            "[defaults]",
            f'verify = "{verify}"',
            "breadcrumbs = true",
        ]
        for path, reason in items:
            lines += ["[[item]]", f'path = "{path}"', f'reason = "{reason}"']
        p = self.tmp / name
        p.write_text("\n".join(lines))
        return p

    def token_for(self, plan):
        r = self.stiva("inspect", str(plan))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for line in r.stdout.splitlines():
            if "Token:" in line:
                return line.split("Token:")[1].strip()
        self.fail("no token issued")


class TestInspect(Base):
    def test_clean_inspection_issues_a_token(self):
        plan = self.write_plan([("Personal/Backup/big.zip", "old")])
        r = self.stiva("inspect", str(plan))
        self.assertEqual(r.returncode, 0)
        self.assertIn("Token:", r.stdout)

    def test_missing_path_blocks(self):
        plan = self.write_plan([("Personal/Backup/ghost.zip", "x")])
        r = self.stiva("inspect", str(plan))
        self.assertEqual(r.returncode, 1)
        self.assertIn("does not exist", r.stdout)
        self.assertNotIn("Token:", r.stdout)

    def test_cloud_native_refused(self):
        plan = self.write_plan([("Work/document.gdoc", "x")])
        r = self.stiva("inspect", str(plan))
        self.assertEqual(r.returncode, 1)
        self.assertIn("cloud-native", r.stdout)

    def test_warns_about_the_trash(self):
        plan = self.write_plan([("Personal/Backup/big.zip", "old")])
        r = self.stiva("inspect", str(plan))
        self.assertIn("trash", r.stdout.lower())


class TestGate(Base):
    def test_dry_run_touches_nothing(self):
        plan = self.write_plan([("Personal/Backup/big.zip", "old")])
        r = self.stiva("run", str(plan))
        self.assertEqual(r.returncode, 0)
        self.assertTrue(self.big.exists(), "the dry run deleted the original")
        self.assertEqual(list(self.archive.rglob("*.zip")), [])

    def test_no_token_no_run(self):
        plan = self.write_plan([("Personal/Backup/big.zip", "old")])
        r = self.stiva("run", str(plan), "--execute")
        self.assertEqual(r.returncode, 2)
        self.assertTrue(self.big.exists())

    def test_wrong_token_no_run(self):
        plan = self.write_plan([("Personal/Backup/big.zip", "old")])
        r = self.stiva("run", str(plan), "--execute", "--token", "wrong")
        self.assertEqual(r.returncode, 2)
        self.assertTrue(self.big.exists())

    def test_changing_the_plan_invalidates_the_token(self):
        plan = self.write_plan([("Personal/Backup/big.zip", "old")])
        token = self.token_for(plan)
        # change the plan after the inspection: this is the attack the token stops
        self.write_plan(
            [("Personal/Backup/big.zip", "old"), ("Work/small.txt", "added")]
        )
        r = self.stiva("run", str(plan), "--execute", "--token", token)
        self.assertEqual(r.returncode, 2)
        self.assertTrue(self.small.exists(), "it moved an item added behind your back")


class TestMoving(Base):
    def test_file_moved_verified_with_breadcrumb(self):
        plan = self.write_plan([("Personal/Backup/big.zip", "old backup")])
        token = self.token_for(plan)
        r = self.stiva("run", str(plan), "--execute", "--token", token)
        self.assertEqual(r.returncode, 0, r.stdout)

        copy = self.archive / "Personal/Backup/big.zip"
        self.assertTrue(copy.exists(), "the copy is not there")
        self.assertEqual(copy.stat().st_size, 2_000_000)
        self.assertFalse(self.big.exists(), "the original was not removed")

        breadcrumb = self.big.with_name("big.zip.MOVED.md")
        self.assertTrue(breadcrumb.exists(), "the breadcrumb is missing")
        text = breadcrumb.read_text()
        self.assertIn(str(copy), text)
        self.assertIn("old backup", text)
        self.assertIn("testdisk", text)

    def test_moved_folder_leaves_a_note_inside(self):
        plan = self.write_plan([("Work/material", "cold material")])
        token = self.token_for(plan)
        r = self.stiva("run", str(plan), "--execute", "--token", token)
        self.assertEqual(r.returncode, 0, r.stdout)

        self.assertTrue((self.archive / "Work/material/a.bin").exists())
        self.assertTrue(self.folder.exists(), "the folder had to stay")
        self.assertFalse((self.folder / "a.bin").exists())
        self.assertTrue((self.folder / "WHERE-DID-THE-FILES-GO.md").exists())

    def test_manifest_written(self):
        plan = self.write_plan([("Personal/Backup/big.zip", "my reason")])
        token = self.token_for(plan)
        self.stiva("run", str(plan), "--execute", "--token", token)

        manifest = self.state / "manifest.jsonl"
        self.assertTrue(manifest.exists())
        entries = [json.loads(r) for r in manifest.read_text().splitlines() if r.strip()]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["path"], "Personal/Backup/big.zip")
        self.assertEqual(entries[0]["bytes"], 2_000_000)
        self.assertEqual(entries[0]["reason"], "my reason")
        self.assertEqual(entries[0]["disk"], "testdisk")

    def test_running_again_does_no_harm(self):
        plan = self.write_plan([("Personal/Backup/big.zip", "x")])
        token = self.token_for(plan)
        self.stiva("run", str(plan), "--execute", "--token", token)
        r = self.stiva("run", str(plan), "--execute", "--token", token)
        self.assertEqual(r.returncode, 0)
        self.assertIn("already done", r.stdout)
        entries = [json.loads(x) for x in (self.state / "manifest.jsonl").read_text().splitlines() if x.strip()]
        self.assertEqual(len(entries), 1, "it recorded the same move twice")

    def test_sha256_verification(self):
        plan = self.write_plan([("Personal/Backup/big.zip", "x")], verify="sha256")
        token = self.token_for(plan)
        r = self.stiva("run", str(plan), "--execute", "--token", token)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertFalse(self.big.exists())


class TestFindAndRestore(Base):
    def move_big(self):
        plan = self.write_plan([("Personal/Backup/big.zip", "backup from 2022")])
        token = self.token_for(plan)
        self.stiva("run", str(plan), "--execute", "--token", token)

    def test_find_by_part_of_the_name(self):
        self.move_big()
        r = self.stiva("find", "big")
        self.assertEqual(r.returncode, 0)
        self.assertIn(str(self.archive), r.stdout)
        self.assertIn("reachable now", r.stdout)

    def test_find_by_reason(self):
        self.move_big()
        r = self.stiva("find", "2022")
        self.assertEqual(r.returncode, 0)
        self.assertIn("big.zip", r.stdout)

    def test_status_summarises(self):
        self.move_big()
        r = self.stiva("status")
        self.assertEqual(r.returncode, 0)
        self.assertIn("testdisk", r.stdout)
        self.assertIn("big.zip", r.stdout)

    def test_restore_puts_it_back(self):
        self.move_big()
        self.assertFalse(self.big.exists())
        r = self.stiva("restore", "big")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertTrue(self.big.exists(), "it did not put the file back")
        self.assertEqual(self.big.stat().st_size, 2_000_000)
        self.assertFalse(self.big.with_name("big.zip.MOVED.md").exists(),
                         "the breadcrumb had to go")
        self.assertTrue((self.archive / "Personal/Backup/big.zip").exists(),
                        "the archived copy must not be touched")


class TestFailedVerification(Base):
    def test_original_stays_if_the_copy_is_wrong(self):
        """When the destination already holds a different file with the same
        name, the verification has to notice and the original stays put."""
        fake = self.archive / "Personal/Backup/big.zip"
        fake.parent.mkdir(parents=True)
        fake.write_bytes(b"y" * 999)
        fake.chmod(0o444)
        os.chmod(fake.parent, 0o555)  # makes overwriting impossible

        plan = self.write_plan([("Personal/Backup/big.zip", "x")])
        token = self.token_for(plan)
        r = self.stiva("run", str(plan), "--execute", "--token", token)

        os.chmod(fake.parent, 0o755)
        self.assertTrue(self.big.exists(),
                        "it deleted the original even though the copy was not good")
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
