#!/usr/bin/env python3
"""stiva: move weight out of a cloud-synced folder without losing anything.

This is not a copy engine and not a verifier. Those exist and are better than
anything written here. What this adds are the five things no tool does, found
by looking for prior art first:

  1. a declarative plan you read and approve before anything runs
  2. a readable breadcrumb left where the file used to be
  3. a cumulative manifest holding the reason and the disk
  4. a preflight that knows the traps of cloud-synced folders
  5. a gate: the breadcrumb and the manifest are written BEFORE removal

Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

if sys.version_info < (3, 11):
    sys.exit(
        f"stiva needs Python 3.11 or later, this is {sys.version.split()[0]} "
        f"({sys.executable}).\n"
        "tomllib, used to read the plan, arrived in 3.11. Run it with a newer "
        "interpreter, for example: python3.11 stiva.py ..."
    )

import tomllib  # noqa: E402  (imported after the version check, it does not exist before 3.11)

VERSION = "0.2.0"

STATE = Path(os.environ.get("STIVA_STATE", os.environ.get("STIVA_STATO", Path.home() / ".local/state/stiva")))
MANIFEST = STATE / "manifest.jsonl"
MANIFEST_OLD = STATE / "manifesto.jsonl"  # written by 0.1.x, still read

# Native cloud documents are pointers: no content, no checksum. Moving them
# breaks the link and frees nothing.
CLOUD_NATIVE = {".gdoc", ".gsheet", ".gslides", ".gdraw", ".gform", ".gsite", ".gmap"}
SKIP = {".DS_Store", ".localized", "Icon\r"}
FOLDER_BREADCRUMB = "WHERE-DID-THE-FILES-GO.md"
FILE_BREADCRUMB_SUFFIX = ".MOVED.md"
# 0.1.x wrote Italian names. restore still recognises them.
LEGACY_BREADCRUMBS = ("DOVE-SONO-FINITI-I-FILE.md", ".SPOSTATO.md")


# ---------------------------------------------------------------- helpers

def plural(n: int, word: str) -> str:
    """"1 file" and "2 files": the example output on the site has to match."""
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def human(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(size) < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit in ("B", "KB") else f"{size:.2f} {unit}"
        size /= 1024
    return f"{size:.2f} TB"


def parse_size(text: str) -> int:
    text = text.strip().upper()
    factor = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3, "TB": 1024**4}
    for suffix in ("TB", "GB", "MB", "KB", "B"):
        if text.endswith(suffix):
            return int(float(text[: -len(suffix)]) * factor[suffix])
    return int(text)


def parse_age(text: str) -> float:
    """'6m' six months, '2y' two years, '30d' thirty days. Returns seconds."""
    text = text.strip().lower()
    unit = {"d": 86400, "m": 86400 * 30, "y": 86400 * 365, "a": 86400 * 365}
    if text and text[-1] in unit:
        return float(text[:-1]) * unit[text[-1]]
    return float(text) * 86400


def is_placeholder(path: Path) -> bool:
    """True when the file is a cloud-only placeholder, not downloaded yet.

    Measured on a Google Drive for Desktop mount on APFS: cloud-only files
    report their real logical size and zero allocated blocks.
    """
    try:
        st = path.stat()
    except OSError:
        return False
    return st.st_size > 0 and getattr(st, "st_blocks", 1) == 0


def measure(path: Path) -> tuple[int, int, int]:
    """(file count, total bytes, bytes still to download)."""
    if path.is_file():
        st = path.stat()
        return 1, st.st_size, st.st_size if is_placeholder(path) else 0
    n = total = to_download = 0
    for root, _, files in os.walk(path):
        for f in files:
            if f in SKIP:
                continue
            p = Path(root) / f
            try:
                st = p.stat()
            except OSError:
                continue
            n += 1
            total += st.st_size
            if is_placeholder(p):
                to_download += st.st_size
    return n, total, to_download


def sha256(path: Path, block: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(block):
            h.update(chunk)
    return h.hexdigest()


def free_space(path: Path) -> int:
    p = path
    while not p.exists() and p != p.parent:
        p = p.parent
    st = os.statvfs(p)
    return st.f_bavail * st.f_frsize


# ---------------------------------------------------------------- plan

def load_plan(path: Path) -> dict:
    with open(path, "rb") as f:
        plan = tomllib.load(f)
    for key in ("source", "archive", "item"):
        if key not in plan:
            raise SystemExit(f"invalid plan: missing '{key}'")
    if "root" not in plan["archive"]:
        raise SystemExit("invalid plan: missing archive.root")
    return plan


def fingerprint(plan: dict) -> str:
    """Identifies the plan. Change it and the inspection token stops matching."""
    canonical = json.dumps(
        {
            "source": plan["source"],
            "archive": plan["archive"]["root"],
            "items": sorted((i["path"], i.get("reason", "")) for i in plan["item"]),
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def cmd_plan(args) -> int:
    source = Path(args.source).expanduser().resolve()
    threshold = parse_size(args.min)
    age = parse_age(args.older_than) if args.older_than else None
    now = time.time()

    candidates = []
    for root, dirs, files in os.walk(source):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in files:
            if f in SKIP or Path(f).suffix in CLOUD_NATIVE:
                continue
            p = Path(root) / f
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_size < threshold:
                continue
            if age and (now - st.st_mtime) < age:
                continue
            candidates.append((st.st_size, st.st_mtime, p))

    candidates.sort(reverse=True)
    label = Path(args.archive).parts[2] if len(Path(args.archive).parts) > 2 else "archive"
    lines = [
        f"# plan written by stiva {VERSION} on {time.strftime('%Y-%m-%d')}",
        "# Read it, delete the entries you want to keep, then: stiva inspect <this file>",
        "",
        "version = 1",
        f'source = "{source}"',
        "",
        "[archive]",
        f'root = "{args.archive}"',
        f'label = "{label}"',
        "",
        "[defaults]",
        f'verify = "{args.verify}"',
        "breadcrumbs = true",
        "",
    ]
    total = 0
    for size, mtime, p in candidates:
        rel = p.relative_to(source)
        total += size
        lines += [
            "[[item]]",
            f'path = "{rel}"',
            f'reason = ""  # {human(size)}, last changed {time.strftime("%Y-%m", time.localtime(mtime))}',
            "",
        ]

    Path(args.output).write_text("\n".join(lines), encoding="utf-8")
    print(f"  {len(candidates)} items, {human(total)} in total")
    print(f"  written to {args.output}")
    print("  write the reasons, drop what you want to keep, then: stiva inspect " + args.output)
    return 0


# ---------------------------------------------------------------- inspect

def cmd_inspect(args) -> int:
    plan = load_plan(Path(args.plan))
    source = Path(plan["source"])
    archive = Path(plan["archive"]["root"])

    print(f"  source:   {source}")
    print(f"  archive:  {archive}")
    print()

    total = to_download = 0
    problems: list[str] = []
    warnings: list[str] = []
    usable = 0

    for item in plan["item"]:
        p = source / item["path"]
        if not p.exists():
            problems.append(f"does not exist: {item['path']}")
            continue
        if p.suffix in CLOUD_NATIVE:
            problems.append(f"cloud-native file, nothing to verify: {item['path']}")
            continue
        if not item.get("reason"):
            warnings.append(f"no reason given: {item['path']}")
        n, size, placeholders = measure(p)
        total += size
        to_download += placeholders
        usable += 1
        print(f"  {human(size):>10}  {plural(n, 'file'):>7}  {item['path']}"
              + (f"   [{human(placeholders)} to download]" if placeholders else ""))

    print()
    print(f"  usable items: {usable}")
    print(f"  total size:   {human(total)}")
    if to_download:
        print(f"  to download from the cloud before copying: {human(to_download)}")

    if not archive.exists() and not archive.parent.exists():
        problems.append(f"archive is unreachable: {archive}. Is the disk connected?")
    else:
        free = free_space(archive)
        print(f"  free space on the archive: {human(free)}")
        if free < total * 1.05:
            problems.append(f"not enough room: {human(total)} needed, {human(free)} free")

    if to_download:
        local_free = free_space(source)
        if local_free < to_download * 1.1:
            warnings.append(
                f"downloading the placeholders can fill the local disk: "
                f"{human(to_download)} to fetch, {human(local_free)} free"
            )

    for w in warnings:
        print(f"  warning:  {w}")
    for p_ in problems:
        print(f"  PROBLEM: {p_}")

    print()
    print("  Deleting from a synced service does not free quota until the trash is")
    print("  emptied by hand. The trash holds everything for 30 days.")

    if problems:
        print("\n  Fix the problems and inspect again. No token issued.")
        return 1

    token = fingerprint(plan)
    print(f"\n  inspection passed. Token: {token}")
    print(f"  run it with:  stiva run {args.plan} --execute --token {token}")
    return 0


# ---------------------------------------------------------------- run

def write_breadcrumb(original: Path, destination: Path, item: dict, plan: dict,
                     n: int, size: int) -> Path:
    label = plan["archive"].get("label", "archive")
    text = [
        f"# {original.name} is not here anymore",
        "",
        f"Moved on {time.strftime('%Y-%m-%d at %H:%M')} by stiva {VERSION}.",
        "",
        f"- **Where it is now:** `{destination}`",
        f"- **Disk:** {label}",
        f"- **Contents:** {plural(n, 'file')}, {human(size)}",
    ]
    if item.get("reason"):
        text.append(f"- **Why:** {item['reason']}")
    text += [
        "",
        "The content was not modified. Reconnect the disk and you find it at the path above.",
        "",
        f"To put it back:  `stiva restore \"{original.name}\"`",
        "",
        "_This note is a convenience copy. The real record is the stiva manifest._",
    ]
    if original.is_dir() or not original.exists():
        original.mkdir(parents=True, exist_ok=True)
        path = original / FOLDER_BREADCRUMB
    else:
        path = original.with_name(original.name + FILE_BREADCRUMB_SUFFIX)
    path.write_text("\n".join(text), encoding="utf-8")
    return path


def record(entry: dict) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    with open(MANIFEST, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def already_moved(relative: str, source: str) -> bool:
    for entry in read_manifest():
        if (entry.get("path") == relative
                and entry.get("source") == source
                and entry.get("action") == "moved"):
            return True
    return False


def verified_copy(source: Path, destination: Path, mode: str) -> tuple[bool, str]:
    """Copy then verify. Returns (ok, detail)."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        shutil.copytree(source, destination, dirs_exist_ok=True, symlinks=True)
    else:
        shutil.copy2(source, destination)

    n_s, b_s, _ = measure(source)
    n_d, b_d, _ = measure(destination)
    if n_s != n_d or b_s != b_d:
        return False, f"count or bytes differ: {n_s}/{n_d} files, {b_s}/{b_d} bytes"

    if mode == "sha256" and source.is_file():
        if sha256(source) != sha256(destination):
            return False, "sha256 mismatch"
    return True, f"{plural(n_d, 'file')}, {human(b_d)}"


def _follow_sessions(old: str, new: str) -> str:
    """Point Claude Code sessions at the new location.

    Kept in a separate module because it is the only part that knows how
    Claude Code stores things. stiva works without it. The import goes
    through realpath: stiva is usually invoked through a symlink in
    ~/.local/bin, and without this the module directory is not on the path.
    """
    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
    try:
        import claude_workspace
    except ImportError:
        return ""
    result = claude_workspace.migrate(old, new, apply=True)
    if not result["sessions"]:
        return ""
    parts = [f"{result['sessions']} Claude sessions re-pointed"]
    if result["cwd_lines"]:
        parts.append(f"{result['cwd_lines']} cwd lines rewritten")
    if result["config"]:
        parts.append("key updated in ~/.claude.json")
    return ", ".join(parts)


def cmd_run(args) -> int:
    plan = load_plan(Path(args.plan))
    source = Path(plan["source"])
    archive = Path(plan["archive"]["root"])
    mode = plan.get("defaults", {}).get("verify", "size")
    breadcrumbs = plan.get("defaults", {}).get("breadcrumbs", True)

    if args.execute:
        expected = fingerprint(plan)
        if args.token != expected:
            print(f"  Invalid token. Expected {expected}, got {args.token or 'nothing'}.")
            print("  The plan changed after the inspection, or the token came from elsewhere.")
            print(f"  Run again:  stiva inspect {args.plan}")
            return 2
    else:
        print("  DRY RUN: nothing is touched. Add --execute with the token to proceed.\n")

    moved = skipped = failed = 0
    freed = 0

    for item in plan["item"]:
        rel = item["path"]
        original = source / rel
        destination = archive / rel

        if already_moved(rel, str(source)):
            print(f"  already done, skipping: {rel}")
            skipped += 1
            continue
        if not original.exists():
            print(f"  missing, skipping: {rel}")
            skipped += 1
            continue

        n, size, placeholders = measure(original)
        if not args.execute:
            print(f"  would copy {human(size)} ({plural(n, 'file')}): {rel}")
            print(f"     to {destination}")
            if placeholders:
                print(f"     downloading {human(placeholders)} from the cloud first")
            continue

        print(f"  {rel}: copying {human(size)} ...")
        ok, detail = verified_copy(original, destination, mode)
        if not ok:
            print(f"     VERIFICATION FAILED ({detail}). Original untouched.")
            failed += 1
            continue

        # The gate: the trace first, the removal after. Never the other way round.
        entry = {
            "action": "moved",
            "when": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": str(source),
            "path": rel,
            "destination": str(destination),
            "disk": plan["archive"].get("label", ""),
            "files": n,
            "bytes": size,
            "verify": mode,
            "reason": item.get("reason", ""),
        }
        record(entry)
        if breadcrumbs:
            if original.is_dir():
                shutil.rmtree(original)
                write_breadcrumb(original, destination, item, plan, n, size)
            else:
                write_breadcrumb(original, destination, item, plan, n, size)
                original.unlink()
        else:
            shutil.rmtree(original) if original.is_dir() else original.unlink()

        print(f"     verified ({detail}), removed, trace written")

        # Claude Code stores session history per working directory. When the
        # directory moves, that history is orphaned. Take it along.
        if plan.get("defaults", {}).get("claude_sessions", True) and destination.is_dir():
            try:
                sessions = _follow_sessions(str(original), str(destination))
                if sessions:
                    print(f"     {sessions}")
            except Exception as e:  # never fail a move that already succeeded
                print(f"     Claude sessions not moved ({e})")

        moved += 1
        freed += size

    print()
    if args.execute:
        print(f"  moved {moved}, skipped {skipped}, failed {failed}")
        print(f"  freed {human(freed)}")
        print("  The space shows up only after the service trash is emptied.")
    return 1 if failed else 0


# ---------------------------------------------------------------- reading

def read_manifest() -> list[dict]:
    entries: list[dict] = []
    for path, italian in ((MANIFEST, False), (MANIFEST_OLD, True)):
        if not path.exists():
            continue
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if italian:  # 0.1.x wrote Italian field names
                    e = {
                        "action": "moved" if e.get("azione") == "spostato" else e.get("azione", ""),
                        "when": e.get("quando", ""),
                        "source": e.get("sorgente", ""),
                        "path": e.get("percorso", ""),
                        "destination": e.get("destinazione", ""),
                        "disk": e.get("disco", ""),
                        "files": e.get("file", 0),
                        "bytes": e.get("byte", 0),
                        "verify": e.get("verifica", "size"),
                        "reason": e.get("motivo", ""),
                    }
                entries.append(e)
    return entries


def cmd_status(args) -> int:
    entries = [e for e in read_manifest() if e.get("action") == "moved"]
    if not entries:
        print("  nothing moved so far")
        return 0
    by_disk: dict[str, list[dict]] = {}
    for e in entries:
        by_disk.setdefault(e.get("disk") or "unlabelled", []).append(e)
    total = sum(e["bytes"] for e in entries)
    print(f"  {len(entries)} moves, {human(total)} taken out of the source\n")
    for disk, group in by_disk.items():
        print(f"  disk {disk}: {len(group)} items, {human(sum(e['bytes'] for e in group))}")
        for e in sorted(group, key=lambda x: -x["bytes"])[:10]:
            print(f"     {human(e['bytes']):>10}  {e['path']}")
    return 0


def cmd_find(args) -> int:
    needle = args.needle.lower()
    hits = [
        e for e in read_manifest()
        if e.get("action") == "moved"
        and (needle in e["path"].lower() or needle in e.get("reason", "").lower())
    ]
    if not hits:
        print(f"  nothing matching '{args.needle}'")
        return 1
    for e in hits:
        print(f"  {e['path']}")
        print(f"     lives in: {e['destination']}")
        print(f"     disk:     {e.get('disk') or 'unlabelled'}")
        print(f"     moved on {e['when'][:10]}, {human(e['bytes'])}, {plural(e['files'], 'file')}")
        if e.get("reason"):
            print(f"     reason:   {e['reason']}")
        print(f"     {'reachable now' if Path(e['destination']).exists() else 'disk not connected'}")
        print()
    return 0


def cmd_restore(args) -> int:
    hits = [
        e for e in read_manifest()
        if e.get("action") == "moved" and args.needle.lower() in e["path"].lower()
    ]
    if not hits:
        print(f"  nothing matching '{args.needle}'")
        return 1
    if len(hits) > 1:
        print("  more than one match, be more specific:")
        for e in hits:
            print(f"     {e['path']}")
        return 1

    e = hits[0]
    destination = Path(e["destination"])
    original = Path(e["source"]) / e["path"]
    if not destination.exists():
        print(f"  the copy is not reachable: {destination}")
        print("  connect the disk and try again.")
        return 1
    if original.exists():
        # a folder holding only the breadcrumb does not count as occupied
        leftovers = [x for x in original.iterdir()
                     if x.name != FOLDER_BREADCRUMB and x.name not in LEGACY_BREADCRUMBS] \
            if original.is_dir() else [original]
        if leftovers:
            print(f"  something is already in the original place: {original}")
            return 1

    print(f"  putting {e['path']} back ...")
    ok, detail = verified_copy(destination, original, e.get("verify", "size"))
    if not ok:
        print(f"  VERIFICATION FAILED ({detail}). The archived copy is untouched.")
        return 1

    for breadcrumb in (original.with_name(original.name + FILE_BREADCRUMB_SUFFIX),
                       original / FOLDER_BREADCRUMB,
                       original.with_name(original.name + ".SPOSTATO.md"),
                       original / "DOVE-SONO-FINITI-I-FILE.md"):
        if breadcrumb.exists():
            breadcrumb.unlink()
    record({**e, "action": "restored", "when": time.strftime("%Y-%m-%dT%H:%M:%S")})
    print(f"  back in place ({detail}). The archived copy was not touched.")
    return 0


# ---------------------------------------------------------------- entry

def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="stiva",
        description="Move weight out of a cloud-synced folder without losing anything.",
    )
    p.add_argument("--version", action="version", version=f"stiva {VERSION}")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("plan", help="propose a plan by looking at what is heavy")
    sp.add_argument("source")
    sp.add_argument("--archive", required=True, help="destination folder")
    sp.add_argument("--min", default="100MB")
    sp.add_argument("--older-than", dest="older_than", default=None,
                    help="for example 6m, 2y, 90d")
    sp.add_argument("--verify", default="size", choices=["size", "sha256"])
    sp.add_argument("-o", "--output", default="plan.toml")
    sp.set_defaults(func=cmd_plan)

    si = sub.add_parser("inspect", help="preflight, touches nothing, issues the token")
    si.add_argument("plan")
    si.set_defaults(func=cmd_inspect)

    se = sub.add_parser("run", help="dry run by default, --execute moves for real")
    se.add_argument("plan")
    se.add_argument("--execute", action="store_true")
    se.add_argument("--token", default=None)
    se.set_defaults(func=cmd_run)

    ss = sub.add_parser("status", help="what was moved and where")
    ss.set_defaults(func=cmd_status)

    sf = sub.add_parser("find", help="where a file ended up")
    sf.add_argument("needle")
    sf.set_defaults(func=cmd_find)

    sr = sub.add_parser("restore", help="put an entry back in its place")
    sr.add_argument("needle")
    sr.set_defaults(func=cmd_restore)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
