# stiva, notes for people working on it

A CLI that takes weight off a folder synced with the cloud. The code lives in
`stiva.py`. It needs Python 3.11 or later, for `tomllib`. No third-party packages.

## Invariants you must not break

If a change breaks one of these, the change is wrong, not the test.

1. **Never delete before verifying.** Removal comes after the comparison of file
   count and bytes, inside the same branch of code. Do not move it somewhere else.
2. **The trail comes before the removal.** First `write_breadcrumb()` and the
   manifest, then `unlink`/`rmtree`. The reverse order leaves silent holes if the
   process dies.
3. **The token binds the plan.** `fingerprint()` hashes the source, the archive and
   the (path, reason) pairs. Adding fields to that computation is fine, removing
   them is not.
4. **The dry run is the default behavior.** `--execute` has to stay explicit.
5. **`restore` does not touch the copy in the archive.**
6. **In `claude_workspace.py` only the `cwd` field gets rewritten.** Message
   contents are history: rewriting them to match the new path would falsify what
   happened. The original session folder is never deleted.

## Measured, not inferred

- On APFS, a cloud-only file from Google Drive for Desktop has a real `st_size`
  and `st_blocks == 0`. That is how `is_placeholder()` recognizes them. Measured on a
  real mount: in a folder left to sync on its own, most files above 20 MB turn
  out to be shells.
- `git status` inside a Drive folder hangs on shells until it times out. That is
  why repositories do not live in Drive.
- Google native files take no space locally. They do take space in quota. Moving
  them frees nothing and breaks them. `CLOUD_NATIVE` exists to refuse them.
- The Drive trash holds the quota for 30 days. No message should promise freed
  space without saying that the trash has to be emptied.

## Why it does not use rclone

Research into the existing tools said to build on `rclone` for the copy and the
verification, and as an engine that advice is right. stiva does not do it, for a
practical reason. rclone has to be installed and configured through an OAuth round
trip in the browser before it can touch Google Drive. Copying with `shutil` works
right away on the local mount and asks for nothing.

If the remote API is ever needed (it would remove the shell problem and would
allow `--drive-use-trash=false`), the graft point is `verified_copy()`: change it
there and the rest holds.

## Tests

`python3 test_stiva.py`. The one that matters most is
`test_original_stays_if_the_copy_is_wrong`: it makes the destination unwritable
and demands that the original survive.
