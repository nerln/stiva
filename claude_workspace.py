#!/usr/bin/env python3
"""Make Claude Code sessions follow a folder that moved.

Claude Code stores transcripts in ~/.claude/projects/<slugified-path>/ and keeps
a map keyed by absolute path in ~/.claude.json. Move the working folder and the
sessions are orphaned: they still exist, nobody finds them again, because nobody
will ever open a session from the old path.

This re-points them at the new location.

What it touches and what it does not:
  - copies the session folder under the new slug, leaving the old one alone
  - inside the transcripts it rewrites ONLY the top level `cwd` field, which is
    what Claude Code uses to resume
  - it does not touch message content: that is history, and rewriting it would
    falsify what actually happened
  - it updates the key in ~/.claude.json, with a backup next to it

Usage:
    python3 claude_workspace.py <old-path> <new-path> [--execute]
    python3 claude_workspace.py --orphans        # session folders with no home
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

PROJECTS = Path.home() / ".claude" / "projects"
CONFIG = Path.home() / ".claude.json"


def slug(path: str | Path) -> str:
    """The folder name Claude Code uses for a working directory.

    Rule derived and checked against the folders already on the machine: every
    character that is not a letter, a digit or a hyphen becomes a hyphen. So
    '/Users/x/My Drive/VIDEO_EDIT' becomes '-Users-x-My-Drive-VIDEO-EDIT'.
    """
    return re.sub(r"[^A-Za-z0-9-]", "-", str(path))


def verify_rule() -> tuple[int, int]:
    """Check the slug rule against the real folders. (correct, total)"""
    if not CONFIG.exists():
        return (0, 0)
    try:
        paths = list(json.load(open(CONFIG)).get("projects", {}))
    except Exception:
        return (0, 0)
    correct = sum(1 for p in paths if (PROJECTS / slug(p)).is_dir())
    return correct, len(paths)


def rewrite_cwd(jsonl_file: Path, old: str, new: str) -> int:
    """Replace the cwd field only. Returns how many lines changed."""
    out = []
    changed = 0
    with open(jsonl_file, encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if not stripped:
                out.append(line)
                continue
            try:
                d = json.loads(stripped)
            except json.JSONDecodeError:
                out.append(line)  # unreadable line: leave it as it is
                continue
            if isinstance(d, dict) and d.get("cwd") == old:
                d["cwd"] = new
                changed += 1
                out.append(json.dumps(d, ensure_ascii=False) + "\n")
            elif isinstance(d, dict) and isinstance(d.get("cwd"), str) \
                    and d["cwd"].startswith(old + os.sep):
                d["cwd"] = new + d["cwd"][len(old):]
                changed += 1
                out.append(json.dumps(d, ensure_ascii=False) + "\n")
            else:
                out.append(line)
    if changed:
        jsonl_file.write_text("".join(out), encoding="utf-8")
    return changed


def update_config(old: str, new: str) -> bool:
    """Move the project key in ~/.claude.json. True when something changed."""
    if not CONFIG.exists():
        return False
    try:
        data = json.load(open(CONFIG))
    except Exception:
        return False
    projects = data.get("projects")
    if not isinstance(projects, dict) or old not in projects:
        return False
    shutil.copy(CONFIG, CONFIG.with_suffix(f".json.bak-{time.strftime('%Y%m%d-%H%M%S')}"))
    projects[new] = projects.pop(old)
    tmp = CONFIG.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(CONFIG)
    return True


def migrate(old: str, new: str, apply: bool = False) -> dict:
    """Re-point the sessions of the old path at the new location."""
    old = os.path.abspath(os.path.expanduser(old))
    new = os.path.abspath(os.path.expanduser(new))
    source = PROJECTS / slug(old)
    destination = PROJECTS / slug(new)

    result = {
        "old": old,
        "new": new,
        "session_folder": str(source),
        "new_folder": str(destination),
        "sessions": 0,
        "cwd_lines": 0,
        "config": False,
        "status": "",
    }

    if not source.is_dir():
        result["status"] = "no sessions to move"
        return result

    result["sessions"] = len(list(source.glob("*.jsonl")))

    if destination.exists():
        result["status"] = "the destination already exists, nothing touched"
        return result

    if not apply:
        result["status"] = "dry run: would copy the sessions and rewrite the cwd field"
        return result

    shutil.copytree(source, destination)
    total = 0
    for f in destination.glob("*.jsonl"):
        total += rewrite_cwd(f, old, new)
    result["cwd_lines"] = total
    result["config"] = update_config(old, new)
    result["status"] = "done, the old folder stays where it is"
    return result


def orphans() -> list[tuple[Path, str, int]]:
    """Session folders whose working directory is gone.

    Reads the real cwd from the first transcript line instead of guessing it
    back from the folder name: guessing fails on paths holding spaces or dots.
    """
    out = []
    if not PROJECTS.is_dir():
        return out
    for d in sorted(PROJECTS.iterdir()):
        if not d.is_dir():
            continue
        files = sorted(d.glob("*.jsonl"))
        if not files:
            continue
        cwd = ""
        for f in files:
            try:
                with open(f, encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        if '"cwd"' not in line:
                            continue
                        try:
                            cwd = json.loads(line).get("cwd", "")
                        except json.JSONDecodeError:
                            cwd = ""
                        break
            except OSError:
                continue
            if cwd:
                break
        if cwd and not Path(cwd).exists():
            out.append((d, cwd, len(files)))
    return out


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    correct, total = verify_rule()
    if total:
        print(f"  slug rule checked against {correct}/{total} known paths")

    if "--orphans" in argv:
        found = orphans()
        if not found:
            print("  no orphaned session folders")
            return 0
        print(f"  {len(found)} session folders with no home:")
        for d, real, n in found:
            print(f"    {n:>3} sessions  {d.name}")
            print(f"                path gone: {real}")
        return 0

    apply = "--execute" in argv
    positional = [a for a in argv if not a.startswith("--")]
    if len(positional) != 2:
        print(__doc__)
        return 1

    result = migrate(positional[0], positional[1], apply)
    print(f"  {result['sessions']} sessions in {Path(result['session_folder']).name}")
    print(f"  towards {Path(result['new_folder']).name}")
    if result["cwd_lines"]:
        print(f"  cwd field rewritten on {result['cwd_lines']} lines")
    if result["config"]:
        print("  key updated in ~/.claude.json (backup next to it)")
    print(f"  {result['status']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
