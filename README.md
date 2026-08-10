# stiva

[Site](https://nerln.github.io/stiva/) · [agent manual](https://nerln.github.io/stiva/llms.txt)

Moves large files out of a cloud-synced folder onto another disk, and leaves a readable
breadcrumb saying where each one went.

## The problem

You have 20 GB in Google Drive, the paid plan is about to run out, and half of that
weight is material you have not opened in years. You move it to an external disk. Six
months later you no longer remember which disk, or why you moved it, and the file you
want is not where you go looking for it.

## What it adds

`rsync` and `rclone` do copy, verification and source deletion better than I could, and
`stiva` does not try to redo them. What it adds on top:

1. A declarative plan you read and approve before anything runs, with the reason written
   next to each item.
2. A readable breadcrumb left where the content was: `<name>.MOVED.md` next to a moved
   file, `WHERE-DID-THE-FILES-GO.md` inside a folder that was emptied. It says where the
   content went, on which disk, how big it is and why it was moved.
3. A cumulative manifest, with `find` and `restore`, so the move stays reversible a year
   later.
4. A preflight that knows the traps of synced folders.
5. A gate: breadcrumb and manifest are written before removal, never after.

On point 4, the things wired in here:

- Files in a Drive folder can be cloud-only shells: they report the real size and zero
  allocated blocks. Reading one triggers a download. `stiva inspect` tells you how many
  GB you have to download before you start, and checks that the local disk can hold them.
- Google native files (`.gdoc`, `.gsheet`, `.gslides`) are pointers with no content and no
  checksum. They cannot be verified, so `stiva` refuses to move them instead of moving
  them badly.
- Deleting does not free quota until the trash is emptied, and the trash keeps
  everything for 30 days. You get reminded every time.

## Installation

```bash
git clone https://github.com/nerln/stiva.git
ln -s "$PWD/stiva/stiva.py" ~/.local/bin/stiva
```

Python 3.11 or later. No third-party packages.

## Usage

```bash
# 1. look at what weighs and propose a plan
stiva plan ~/Drive --archive /Volumes/SSD/Archive --min 250MB --older-than 12m -o plan.toml

# 2. open plan.toml, write the reasons, drop the items you want to keep

# 3. preflight: touches nothing, tells you what it will download and how much space is needed
stiva inspect plan.toml

# 4. dry run (the default)
stiva run plan.toml

# 5. run for real, with the token printed by the inspection
stiva run plan.toml --execute --token 2319a599aefabc5a

# later on
stiva status
stiva find "2019 campaign"
stiva restore "big.zip"
```

The token is the fingerprint of the plan. If the plan changes after the inspection the
token is no longer valid and execution stops. It is there to stop someone, or an agent,
from editing the plan and deleting in the same move.

## Claude Code sessions follow the folder

Claude Code stores its history in `~/.claude/projects/<slugified-path>/`. If you move
the working folder, those sessions are left orphaned: they still exist, and nobody opens
them again, because nobody will ever go back to the old path.

`stiva` notices this on its own. When it moves a folder that had sessions, it re-points
them at the new location and says so:

```
   verified (153 files, 7.59 GB), removed, trace written
   6 Claude sessions re-pointed, 4340 cwd lines rewritten
```

It rewrites only the `cwd` field, which is what Claude Code uses to resume. Message
content is left alone, even where it mentions the old path: that is history, and
rewriting it would falsify what happened. The old session folder stays where it is, as a
safety net.

It can also be used on its own, for moves done by hand:

```bash
python3 claude_workspace.py --orphans
python3 claude_workspace.py /old/path /new/path --execute
```

To switch it off, in the plan: `claude_sessions = false` under `defaults`.

### Two registries, not one

Claude Code keeps its history in two places. The CLI uses
`~/.claude/projects/<slugified-path>/`. The desktop app keeps one JSON per session under
`~/Library/Application Support/Claude/claude-code-sessions/`, with `cwd` and `originCwd`
inside. Fixing the first one does not change the list you see in the app: those sessions
keep pointing at nothing.

```bash
python3 ccd_paths.py --list                      # what points at a folder that is gone
python3 ccd_paths.py /old/path /new/path --execute --wait
```

`--wait` holds off until the app is closed before writing. That matters: while it is
running, the app rewrites its own files from memory and takes your corrections back out.

## Invariants

These do not move. The tests exist to defend them.

- Nothing is deleted before verification has passed.
- If verification fails, the original stays and the command exits non-zero.
- The trace is written before removal. If it dies halfway you are left with a breadcrumb,
  a manifest entry and the original still in place: a state you can recognize.
- Running the same plan again does no damage: whatever was already moved is skipped.
- The archive copy is never touched by `restore`.

## Tests

```bash
python3 test_stiva.py
```

They cover the token gate, the dry run, the refusal of Google natives, the breadcrumb
for a file and for a folder, idempotence, and the case where the copy fails and the
original has to survive.

## Prior art, for honesty

Before writing this I looked for something that already did it. The closest is
[froster](https://github.com/dirkpetersen/froster): it copies, verifies, deletes on
condition, leaves a `Where-did-the-files-go.txt` and keeps a register. If your archive
can be an S3 bucket, use froster and ignore this project. `stiva` exists because froster
archives only to object storage, and I needed a folder on an external disk.

Others looked at and set aside: [ordne](https://github.com/ryanjdillon/ordne) (plan and
blake3 verification, no breadcrumb, stalled), HuskHoard (Linux only, sparse stubs in
place of readable notes), the family of video offloaders (they copy and verify. They
never delete the source, by trade culture).

## What it does not do

It is not a backup. It moves, so after the operation the content sits in one place only.
For irreplaceable material you need a second copy, and `stiva` does not make it for you:
it reminds you, and that is all.

It is not a sandbox. To stop an agent from deleting by hand inside the protected folder,
you need a separate hook.
