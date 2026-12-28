# 12. Change tracking, review & self-update

Three features that touch git and the filesystem directly: per-task **change tracking**
(`changes.py`, `diffutil.py`), the **Review tab** service (`review.py`) and **self-update**
(`update.py`).

```mermaid
flowchart TD
    A["task created"] --> B["init_baseline<br/>git tree via throwaway index OR snapshot manifest"]
    B --> C["agent edits: write_file · edit_file · shell"]
    C --> D["emit_files_changed → tracker.changes(task)"]
    D --> E["diff baseline → worktree<br/>untracked · deletions · renames"]
    E --> F["accepted_hunks filtered out"]
    F --> G["WS files.changed → Changes tab"]
    G -->|accept hunk / file| H["accepted_hunks row<br/>(hidden from pending review)"]
    G -->|reject hunk / file| I["reverse-apply hunk / restore file on disk"]
```

## 1. Per-task baselines and change tracking (`changes.py`)

Every normal task takes a **baseline** of its main working directory when it is created
(`ChangeTracker.init_baseline(task_id, workdir)`), stored on `tasks.baseline`:

- **git repository** (`git rev-parse --show-toplevel` from the workdir is a repo — note the
  baseline root is the **git root**, not the subdirectory):
  `git add -A` is executed against a **throwaway index** (`GIT_INDEX_FILE` in a temp dir) so
  the working tree's untracked and uncommitted files are captured exactly as they are, then
  `git write-tree` gives a tree hash → `baseline = {kind: "git", root, tree}`. Nothing in the
  user's real index or repo is modified.
- **plain directory** (no git): a snapshot under `<home>/snapshots/<task_id>/` — a manifest
  (`{files: {rel: {size, sha256, mtime}}}`) plus copies of the files that are later needed for
  hunk context/restore. Walking skips `.git`, `node_modules`, caches etc. and binary files
  are recorded without content copies.
- Failure to take a baseline is logged and leaves `baseline` empty (the Changes tab then
  reports “no baseline”).

`ChangeTracker.changes(task, include_accepted=False)` computes the **working directory now
vs. the baseline**:

- git: `git -c core.quotepath=false diff --raw --no-renames -z <tree> --` style plumbing (or
  `diff-index`) to get added/modified/deleted/renamed paths, then per-file unified diffs
  (`git diff --no-color -U3 <tree> -- <path>` / `--no-index` fallback for untracked); a
  `_git_changes_fallback` handles odd environments.
- snapshot: per-file compare of hashes, `difflib.unified_diff` for text files.
- The result per file: `{path, status: "modified"|"added"|"deleted"|"renamed", old_path?,
  additions, deletions, binary?, hunks: [...]}`; `summary {files, additions, deletions}`.
- **Hunks** (`diffutil.parse_hunks`): each `@@ -a,b +c,d @@` section is
  `{hash (short sha of the hunk text), header, old_start, old_lines, new_start, new_lines,
  lines: [{type: "ctx"|"add"|"del", text, old_no?, new_no?}]}`.
- **Accepted/rejected** hunks are stored by hash in `accepted_hunks(task_id, path, hunk_hash)`.
  With `include_accepted=False` (the API default) those hunks are filtered out of the
  response and the file is omitted if nothing is left; the hashes of currently accepted hunks
  on listed files are returned in `accepted` so the GUI can show/toggle them.

### Actions (`POST /api/tasks/{tid}/changes/hunk` and `/changes/file`)

| Action | Implementation |
| --- | --- |
| `accept` hunk(s) | `db.accept_hunks(task_id, path, hashes)` — marks them reviewed; **the working file is untouched**. |
| `reject` hunk(s) | reverse-applies the selected hunks to the working file (`diffutil.reverse_apply_hunk`, hunks processed bottom-up by `new_start` so earlier offsets stay valid): each hunk's added lines are replaced by its removed/context lines. A hunk that no longer matches the file produces an error entry; if the file was added and becomes empty it is deleted; the result reports `{ok, reverted, errors}`. |
| `accept` file | accepts all its current hunk hashes. |
| `reject` file | restores the file to its exact baseline content: git → `git show <tree>:<path>` written to the path (or delete if it didn't exist at baseline; renames restore `old_path` and remove the new path); snapshot → copy from `snapshots/<task_id>/` (or delete if added). |

`changed_paths(task)` returns the set of paths differing from the baseline — used by the
Files tab (changed marker) and `emit_files_changed` (after `write_file`/`edit_file`/`shell`,
the runtime emits `files.changed` so open tabs refresh).

GUI: `ChangesTab.tsx` (Accept/Reject per hunk/file, `DiffView`).

## 2. Review service (`review.py`)

Read-only git inspector for any directory, independent of a task:

- `status(path)` → `{path, is_git, repo_root, error?, branch, detached, head, head_subject,
  dirty, working_copy: [{path, status, additions, deletions}], branches: [names], stashes:
  [{ref, message, date}], commits: [{sha, short, subject, author, date}] (last ~25)}`.
  Uses `git -C <root> rev-parse --show-toplevel`, `status --porcelain=v1 -b`,
  `branch --format=%(refname:short)`, `stash list`, `log --format=… -n 25`,
  `diff --numstat HEAD` for counts.
- `diff(path, kind, file, base, compare, commit, stash)`:
  - `kind="working"` → `git diff HEAD -- <file>` (or the full `git diff HEAD` when no file);
  - `kind="compare"` → the file list comes from `git diff --name-status <range>` where
    `<range>` is `base...compare` when `git merge-base base compare` succeeds (three-dot:
    changes on `compare` since it diverged from `base`), else `base..compare`; per-file diff
    `git diff <range> -- <file>`;
  - `kind="commit"` → `git show --stat --format=… <sha>` / `git show --format= <sha> -- <file>`
    or `git show --format=… --name-status <sha>` for the file list;
  - `kind="stash"` → `git stash show -p [-- <file>] <ref>` (full/partial).
- Non-git paths return `is_git: false` and an `error` (“not a git repository”) — the tab
  stays disabled.
- Limits: diffs are clipped to a max size; huge files/binary handled with a note.
- Output is plain text diff consumed by `DiffView` (the API returns `{diff, files?}`).

GUI: `ReviewTab.tsx` (repo path picker + Browse, status cards, working copy list + diff,
branch compare selects, stashes, commits; `compare-run` testid).

## 3. Self-update (`update.py`)

Settings → Update (`update` section): `enabled` (default true), `repo_dir` (empty →
auto-detect the checkout Salfa runs from: walks up from the package file to a directory with
.git), `remote` (origin), `branch` (empty = current branch), `install_command` /
`build_command` (empty = auto), `restart` (default true), `last_update_at` (stamped on success).

### `check_status(repo, remote="origin", branch="", fetch=True)`

Runs `git -C <repo> fetch <remote> [branch]` (when fetch), resolves the upstream
(`<remote>/<branch>` or the configured tracking branch), and reports:

```
{available, enabled?, reason: ok | update_available | up_to_date | dirty | ahead | no_upstream | fetch_failed | not_a_repo,
 behind, ahead, dirty: bool, dirty_files: [..], can_update,
 sha: <HEAD short>, remote_sha: <upstream short>, branch, upstream, remote, repo, error?, checked_at}
```

Standalone binary releases (`sys.frozen`, PyInstaller) are not git checkouts:
`check_status` reports `reason: "binary_install"` with a message pointing at the GitHub
Releases page and `apply_update` refuses for the same reason (the Update page simply shows
that error). Updating a binary install means replacing the executable / re-running the
installer — `SALFA_HOME` data is untouched. `is_frozen()` also switches `spawn_restart` to
launch the executable itself instead of `sys.executable -c`.

Guards for `can_update`: clean tree, `behind > 0`, `ahead == 0` (fast-forward only),
upstream known.

### `apply_update(repo, cfg, fetch=True, run_install=True, run_build=True)`

Returns `{ok, error, status, before, after, steps: [{name, ok, output(≤ tail 4000)}, …]}`.
Never touches a dirty tree, never creates merge commits:

1. `check_status` — refuses if not available / fetch failed / **dirty** (“The working tree has
   uncommitted changes…”) / already up to date / `ahead > 0` (“fast-forward is not possible”).
2. `git merge --ff-only <upstream>` (step name `git merge --ff-only origin/main`). On failure
   stops.
3. **Install** — custom `install_command` (shell, cwd = repo, timeout 900 s, step
   `install: <cmd>`) or auto: `_install_argv(repo)` = `[sys.executable, "-m", "pip", "install",
   "-e", <repo>/backend]` (or `uv pip install -e …` if `uv` is available and pip isn't).
   Failure → `ok: false` with `after` still reported.
4. **Build** — custom `build_command` (shell, cwd = `repo/frontend` when it exists else repo,
   step `build: <cmd>`) or auto when `frontend/package.json` exists: `npm install --no-fund
   --no-audit --silent` then `npm run build --silent` in `frontend/` (steps `npm install
   (frontend)`, `npm run build (frontend)`). Missing npm → step marked failed but not fatal
   (“the existing dist still loads”).
5. Final `check_status(fetch=False)` → `after` commit; on success `update.last_update_at` is
   stamped by the API layer.

### Restart (`spawn_restart(home, host, port)`)

The API handler (`POST /api/update/apply {restart}`) runs `apply_update` in a thread; if it
succeeded and `restart` is allowed (`update.restart` and the request flag), it schedules
`spawn_restart` **after** the HTTP response: a detached launcher
(`python -c "import subprocess, sys, time; time.sleep(1.5); subprocess.Popen(sys.argv[1:], stdin=subprocess.DEVNULL)"`
with `cmd = [sys.executable, "-m", "salfa", "serve", "--host", host, "--port", port, "--home",
home, "--no-open"]`, `start_new_session=True`, stdout/stderr appended to
`<home>/logs/restart.log`), then the current process exits (`os._exit` after a short delay so
uvicorn releases the port). The host/port are the ones the server was started with
(`rt.serve_host_port`, remembered in `cmd_serve`). The GUI reconnects automatically; the
response carries `restarting: true` and a `restart_note`.

Tests (`test_update.py`) build scratch git repositories (`origin` bare + clones) and run
`check_status`/`apply_update` with `run_install=False/run_build=False` or trivial custom
commands, asserting the step list and the resulting HEAD.

## 4. Related GUI pieces

- `FilesTab` diff mode and `DiffView` show the same unified diffs for files changed by a task.
- `ApprovalCard` renders `write_file`/`edit_file` previews (diffs computed in
  `Runtime.build_preview`, not via `changes.py`).
- Settings → Update card: status badges, dirty file list, commits-to-pull list
  (`behind`), **Apply update** with the step result table, restart note.

Next: [Development guide →](13-development.md)
