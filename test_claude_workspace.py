#!/usr/bin/env python3
"""Tests for re-pointing Claude Code sessions.

The invariant they defend: ONLY the cwd field gets rewritten. Message content
is history and must not be falsified, not even when it names the old path.
"""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import claude_workspace as cw


class TestSlug(unittest.TestCase):
    def test_rule_on_real_cases(self):
        cases = [
            ("/Users/x/My Drive/VIDEO_EDIT", "-Users-x-My-Drive-VIDEO-EDIT"),
            ("/Users/x/Library/CloudStorage/GoogleDrive-tizio.caio99@gmail.com/My Drive",
             "-Users-x-Library-CloudStorage-GoogleDrive-tizio-caio99-gmail-com-My-Drive"),
            ("/Volumes/SSD/Archivio/Video/VIDEO_EDIT",
             "-Volumes-SSD-Archivio-Video-VIDEO-EDIT"),
        ]
        for path, expected in cases:
            self.assertEqual(cw.slug(path), expected, path)

    def test_rule_checked_against_the_machine(self):
        """If the rule were wrong, the real folders would not line up."""
        correct, total = cw.verify_rule()
        if total == 0:
            self.skipTest("no projects registered on this machine")
        self.assertGreaterEqual(correct / total, 0.8,
                                f"the slug rule matches only {correct}/{total}")


class TestMigration(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cw-test-"))
        self.real_projects = cw.PROJECTS
        cw.PROJECTS = self.tmp / "projects"
        cw.PROJECTS.mkdir(parents=True)
        self.real_config = cw.CONFIG
        cw.CONFIG = self.tmp / "claude.json"

        self.old = "/tmp/fake/old-home"
        self.new = "/tmp/fake/new-home"
        d = cw.PROJECTS / cw.slug(self.old)
        d.mkdir()
        rows = [
            {"type": "user", "cwd": self.old, "message": {"text": "hello"}},
            {"type": "assistant", "cwd": self.old, "message": {"text": "I read /tmp/fake/old-home/x.py"}},
            {"type": "assistant", "cwd": "/elsewhere", "message": {"text": "session elsewhere"}},
            {"type": "queue-operation", "content": "no cwd"},
        ]
        (d / "session-1.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"
        )
        cw.CONFIG.write_text(json.dumps({"projects": {self.old: {"note": "stuff"}}}))

    def tearDown(self):
        cw.PROJECTS = self.real_projects
        cw.CONFIG = self.real_config
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_dry_run_touches_nothing(self):
        result = cw.migrate(self.old, self.new, apply=False)
        self.assertEqual(result["sessions"], 1)
        self.assertFalse((cw.PROJECTS / cw.slug(self.new)).exists())

    def test_copies_and_rewrites_only_cwd(self):
        result = cw.migrate(self.old, self.new, apply=True)
        self.assertEqual(result["cwd_lines"], 2)

        new_file = cw.PROJECTS / cw.slug(self.new) / "session-1.jsonl"
        rows = [json.loads(r) for r in new_file.read_text().splitlines() if r.strip()]

        self.assertEqual(rows[0]["cwd"], self.new)
        self.assertEqual(rows[1]["cwd"], self.new)
        self.assertEqual(rows[2]["cwd"], "/elsewhere", "it touched a line from another session")
        self.assertNotIn("cwd", rows[3])

        # historic content is untouched, even when it names the old path
        self.assertIn("/tmp/fake/old-home/x.py", rows[1]["message"]["text"])

    def test_the_old_one_stays_intact(self):
        cw.migrate(self.old, self.new, apply=True)
        old_file = cw.PROJECTS / cw.slug(self.old) / "session-1.jsonl"
        self.assertTrue(old_file.exists())
        rows = [json.loads(r) for r in old_file.read_text().splitlines() if r.strip()]
        self.assertEqual(rows[0]["cwd"], self.old, "it modified the original")

    def test_updates_the_configuration(self):
        result = cw.migrate(self.old, self.new, apply=True)
        self.assertTrue(result["config"])
        data = json.loads(cw.CONFIG.read_text())
        self.assertIn(self.new, data["projects"])
        self.assertNotIn(self.old, data["projects"])
        self.assertTrue(list(self.tmp.glob("claude.json.bak-*")), "the backup is missing")

    def test_does_not_overwrite_an_existing_destination(self):
        (cw.PROJECTS / cw.slug(self.new)).mkdir()
        result = cw.migrate(self.old, self.new, apply=True)
        self.assertIn("already exists", result["status"])
        self.assertEqual(result["cwd_lines"], 0)

    def test_no_sessions_no_action(self):
        result = cw.migrate("/tmp/fake/never-used", "/tmp/fake/other", apply=True)
        self.assertEqual(result["sessions"], 0)
        self.assertIn("no sessions", result["status"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
