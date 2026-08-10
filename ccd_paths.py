#!/usr/bin/env python3
"""Fix the working paths in the Claude desktop app session registry.

Why this exists next to claude_workspace.py: Claude Code keeps TWO registries.
The CLI stores transcripts in ~/.claude/projects/<slugified-path>/. The desktop
app keeps one JSON file per session under
~/Library/Application Support/Claude/claude-code-sessions/**/local_*.json,
holding `cwd` and `originCwd`. Fixing only the first changes nothing in the
session list you see in the app: those keep pointing at nothing, and the app
offers to archive them.

Trap paid for in the field: while the app runs it rewrites its own files from
memory and takes your corrections back. With --when-closed the script acts only
once the app is closed, so the fix holds.

Usage:
    python3 ccd_paths.py --list
    python3 ccd_paths.py <old> <new> [--execute] [--wait]
    python3 ccd_paths.py --when-closed        # one pass, for the LaunchAgent
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

APP = Path.home() / "Library/Application Support/Claude"
SESSIONS = APP / "claude-code-sessions"
CONFIG = APP / "claude_desktop_config.json"
WORKTREES = APP / "git-worktrees.json"
MAP = Path.home() / ".config/stiva/ccd-paths.json"
MAP_OLD = Path.home() / ".config/stiva/ccd-percorsi.json"  # written by 0.1.x
CLI_PROJECTS = Path.home() / ".claude/projects"


def app_is_running() -> bool:
    """True when the Claude desktop app is open.

    Trap paid for: `pgrep -f 'Claude.app/Contents/MacOS/Claude'` returns zero
    even with the app open, and getting this wrong is worse than having no
    guard at all, because it writes exactly while the app can overwrite. The
    executable path read from `ps` is always visible. The CLI is excluded on
    purpose: it runs from Application Support and has a near identical name.
    """
    r = subprocess.run(["ps", "-Ao", "pid,comm"], capture_output=True, text=True)
    for line in r.stdout.splitlines():
        if "/Applications/Claude.app/Contents/MacOS/Claude" in line:
            return True
    return False


def session_files() -> list[Path]:
    return sorted(SESSIONS.rglob("local_*.json")) if SESSIONS.is_dir() else []


def cmd_list() -> int:
    broken = []
    for f in session_files():
        try:
            d = json.loads(f.read_text())
        except Exception:
            continue
        cwd = d.get("cwd", "")
        if cwd and not Path(cwd).exists():
            broken.append((d.get("title", "?"), cwd, f))
    if not broken:
        print("  no app session points at a missing folder")
        return 0
    print(f"  {len(broken)} sessions whose working folder is gone:")
    for title, cwd, _ in broken:
        print(f"    {title[:50]}")
        print(f"      {cwd}")
    return 0


def replace_in(o, old: str, new: str):
    """Replaces inside keys too: the app stores paths as dictionary keys."""
    if isinstance(o, str):
        return o.replace(old, new)
    if isinstance(o, dict):
        return {
            (k.replace(old, new) if isinstance(k, str) else k): replace_in(v, old, new)
            for k, v in o.items()
        }
    if isinstance(o, list):
        return [replace_in(v, old, new) for v in o]
    return o


def apply(old: str, new: str, stamp: str) -> int:
    touched = 0
    for f in session_files() + [CONFIG, WORKTREES]:
        if not f.is_file():
            continue
        text = f.read_text()
        if old not in text:
            continue
        try:
            data = json.loads(text)
        except Exception:
            continue
        updated = replace_in(data, old, new)
        if updated == data:
            continue
        shutil.copy2(f, f.with_suffix(f.suffix + f".bak-{stamp}"))
        f.write_text(json.dumps(updated, ensure_ascii=False, indent=2))
        json.loads(f.read_text())  # revalidate
        touched += 1
        print(f"  fixed: {f.name}", flush=True)
    return touched


def _slug(path: str) -> str:
    return re.sub(r"[^A-Za-z0-9-]", "-", path)


def _retire_old_history(old: str, new: str) -> None:
    """Take away the transcript folder of the path that no longer exists.

    Only after the bridge is gone, and only when every session it holds is
    already under the new path: otherwise history is lost. It does not delete,
    it moves the folder into a holding area.
    """
    old_dir = CLI_PROJECTS / _slug(old)
    new_dir = CLI_PROJECTS / _slug(new)
    if not old_dir.is_dir() or not new_dir.is_dir():
        return
    missing = [f.name for f in old_dir.glob("*.jsonl") if not (new_dir / f.name).exists()]
    if missing:
        print(f"[{time.strftime('%F %T')}] NOT retiring {old_dir.name}: "
              f"{len(missing)} sessions are not in the new folder", flush=True)
        return
    holding = Path.home() / ".claude" / "projects-superseded"
    holding.mkdir(exist_ok=True)
    destination = holding / old_dir.name
    if destination.exists():
        shutil.rmtree(old_dir)
    else:
        shutil.move(str(old_dir), str(destination))
    print(f"[{time.strftime('%F %T')}] old path history retired "
          f"(complete copy present in {new_dir.name})", flush=True)


def saved_pairs() -> list[tuple[str, str]]:
    """old -> new pairs, reapplied for as long as they are needed."""
    for path, italian in ((MAP, False), (MAP_OLD, True)):
        if not path.is_file():
            continue
        try:
            raw = json.loads(path.read_text())
        except Exception:
            continue
        if italian:
            return [(c["vecchio"], c["nuovo"]) for c in raw]
        return [(c["old"], c["new"]) for c in raw]
    return []


def remember(old: str, new: str) -> None:
    MAP.parent.mkdir(parents=True, exist_ok=True)
    pairs = [{"old": o, "new": n} for o, n in saved_pairs()]
    if not any(c["old"] == old for c in pairs):
        pairs.append({"old": old, "new": new})
    MAP.write_text(json.dumps(pairs, ensure_ascii=False, indent=2))


def pass_when_closed() -> int:
    """One pass, acting only when the app is closed. For the LaunchAgent.

    While the app runs it rewrites its files from memory, so fixing anything
    then is pointless. Here we wait for the right moment.
    """
    if app_is_running():
        return 0
    pairs = saved_pairs()
    if not pairs:
        return 0
    stamp = time.strftime("%Y%m%d-%H%M%S")
    total = 0
    for old, new in pairs:
        if not Path(new).is_dir():
            continue
        total += apply(old, new, stamp)

    # The bridge is needed only while the app holds the old path in memory.
    # Once the app is closed the fix holds for real, so the bridge goes: it
    # would otherwise stay as a dead link in the synced folder.
    for old, new in pairs:
        p = Path(old)
        if p.is_symlink() and str(Path(p.resolve())) == str(Path(new).resolve()):
            p.unlink()
            print(f"[{time.strftime('%F %T')}] temporary bridge removed: {old}", flush=True)
            _retire_old_history(old, new)

    if total:
        print(f"[{time.strftime('%F %T')}] app closed: {total} files fixed", flush=True)
    return 0


def main() -> int:
    argv = sys.argv[1:]
    if "--when-closed" in argv:
        return pass_when_closed()
    if "--list" in argv:
        return cmd_list()

    positional = [a for a in argv if not a.startswith("--")]
    if len(positional) != 2:
        print(__doc__)
        return 1
    old, new = positional
    if not Path(new).is_dir():
        print(f"  the new folder does not exist: {new}")
        return 1

    if "--execute" not in argv:
        n = sum(1 for f in session_files() + [CONFIG, WORKTREES]
                if f.is_file() and old in f.read_text())
        print(f"  dry run: {n} files would be fixed. Add --execute.")
        return 0

    if "--wait" in argv:
        print("  waiting for the Claude app to be closed ...", flush=True)
        while app_is_running():
            time.sleep(20)
        time.sleep(5)  # let the closing write finish
        print("  app closed, applying", flush=True)
    elif app_is_running():
        print("  WARNING: the app is running and can rewrite its own files.")
        print("  For a fix that holds, use --wait.")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    n = apply(old, new, stamp)
    remember(old, new)
    print(f"  {n} files fixed, backups with suffix .bak-{stamp}")

    left = [f.name for f in session_files() + [CONFIG, WORKTREES]
            if f.is_file() and ".bak-" not in f.name and old in f.read_text()]
    print(f"  files still pointing at the old path: {len(left)}")
    for r in left:
        print(f"    {r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
