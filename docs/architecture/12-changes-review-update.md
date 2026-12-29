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

GUI: `ChangesTab.tsx` — file list on the left + full-file view on the right (`DiffView.tsx::FileWithHunks`) with Accept/Reject per hunk (hunk header pinned) and per-file buttons. The GET response and hunk/file action responses include the current file text (`include_content=True`) so the whole file renders around each hunk; lightweight event callers omit it. Accepted hunks are hidden from the pending list, so their lines show up as normal context lines in the full file.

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

Settings → Update (`update` section): `enabled` (default true), `repository`
(`fm94/Salfa`, GitHub `<owner>/<repo>` used for release-based updates), `repo_dir`
(empty → auto-detect the checkout Salfa runs from: walks up from the package file to a
directory with .git), `remote` (origin), `branch` (empty = current branch),
`install_command` / `build_command` (empty = auto), `restart` (default true),
`last_update_at` (stamped on success).

Every install stays **connected to the repository**: a git checkout tracks its remote branch;
a standalone binary (`sys.frozen`) or a pip wheel install (no `.git`) tracks the GitHub
Releases of `repository`. `check_status` returns `mode: "git" | "binary" | "package"` and the
API/UI pick the matching view.

### Git mode — `check_status(repo, remote="origin", branch="", fetch=True, repository="")`

Runs `git -C <repo> fetch <remote> [branch]` (when fetch), resolves the upstream
(`<remote>/<branch>` or the configured tracking branch), and reports:

```
{mode: "git", repository, repo_url, available, reason: ok | update_available | up_to_date | dirty | ahead |
 no_remote | no_branch | fetch_failed, behind, ahead, dirty: bool, dirty_files: [..], can_update,
 sha: <HEAD short>, remote_sha: <upstream short>, branch, upstream, remote, repo, error?, checked_at}
```

Guards for `can_update`: clean tree, `behind > 0`, `ahead == 0` (fast-forward only),
upstream known.

### Release mode — `check_release_status(mode="binary"|"package", repository, fetch=True)`

Calls `GET https://api.github.com/repos/<repository>/releases/latest` (cached per repo for
`RELEASE_CACHE_TTL` = 120 s so `fetch=False` / apply-time checks do not re-hit GitHub) and
reports the same status shape plus release fields:

```
{mode, repository, repo_url, version (__version__), latest_version, latest_tag, release_url,
 published_at, release_notes, asset, asset_url, asset_kind, sha256_url, executable,
 behind (1 if newer), can_update, reason: not_checked | up_to_date | update_available |
 unsupported_platform | fetch_failed, error?, checked_at}
```

- `asset` for `binary` = `release_asset_for_platform()` (`salfa-windows-x86_64.exe`,
  `salfa-linux-x86_64` on x86_64, `salfa-macos-arm64` on Apple Silicon; empty elsewhere);
  for `package` = `salfa-<latest_version>-py3-none-any.whl`.
- Version comparison is semver-ish (`_version_key`: numeric triple, stable > prerelease).
- Up to date when `latest <= __version__`; a missing asset for a newer release yields
  `unsupported_platform` with a pointer to the wheel/source install.
- Metadata (package name, installer scripts) stays server-side; credentials are never stored.

### `apply_update(repo, cfg, fetch=True, run_install=True, run_build=True, repository="")`

Returns `{ok, error, status, before, after, steps: [{name, ok, output(≤ tail 4000)}, …]}`.
Routes by install kind: a directory with `.git` → git path below; `sys.frozen` →
`apply_release_update`; otherwise → `apply_package_update`.

Git path — never touches a dirty tree, never creates merge commits:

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

Binary path (`apply_release_update`):

1. `check_release_status(mode="binary", fetch=True)`; refuses on fetch failure / up to date /
   missing platform asset.
2. Stream the asset into a staging file **next to the installed executable**
   (`.<exe>.new-<ts>`, so the final `os.replace` is atomic on the same filesystem).
3. Download `SHA256SUMS.txt` and verify the SHA-256 (mismatch → abort, nothing replaced).
4. Replace the executable: `os.replace(staging, exe)`. If the OS refuses (Windows locks a
   running executable), rename the old file to `<exe>.old-<ts>` first, move the new one in,
   restore the backup if that fails; stale `.old-*` backups are pruned on the next update.
   Read-only locations (e.g. an AppImage mount) fail with the release URL + manual
   instructions.
5. Return `before = __version__`, `after = latest_version`; the API restarts the server so the
   new binary serves the next request.

Package path (`apply_package_update`): same download + SHA-256 verification in a temp dir,
then `[sys.executable, "-m", "pip", "install", "-q", "--upgrade", <wheel>]` (step
`pip install --upgrade <wheel>`), temp dir removed afterwards.

### Restart (`spawn_restart(home, host, port)`)

The API handler (`POST /api/update/apply {restart}`) runs `apply_update` in a thread; if it
succeeded and `restart` is allowed (`update.restart` and the request flag) it schedules
`spawn_restart`: a detached process (`DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP` on Windows,
`start_new_session=True` on POSIX) running either the frozen binary directly or
`[sys.executable, "-m", "salfa", "serve", "--host", host, "--port", port, "--home", home,
"--no-open"]`, with `SALFA_RESTART_DELAY=2.0` and stdout/stderr appended to
`<home>/logs/restart.log`. `cli.main()` sleeps for `SALFA_RESTART_DELAY` seconds before doing
anything, so the fresh process (binary included — no Python launcher) waits for the old server
to exit; the current process is signalled (`SIGTERM`) 0.8 s after the HTTP response so uvicorn
releases the port. The host/port are the ones the server was started with
(`rt.serve_host_port`, remembered in `cmd_serve`). The GUI reconnects automatically; the
response carries `restarting: true` and a `restart_note`.

**Desktop app (`SALFA_DESKTOP=1`)**: the Electron shell owns the server child process, so the
API installs the update but does **not** restart/kill the backend — `restart_note` tells the
user to restart the Salfa app, which then launches the new binary.

Tests (`test_update.py`) build scratch git repositories (`origin` bare + clones) and run
`check_status`/`apply_update` with `run_install=False/run_build=False` or trivial custom
commands; release tests monkeypatch `_http_get_json` / `_download_asset` / `_http_get_text` /
`_run` to cover up-to-date, update-available, unsupported-platform, fetch failure, binary
replacement, checksum mismatch, pip upgrade and the desktop restart note.

## 4. Related GUI pieces

- `FilesTab` diff mode and `DiffView` show the same unified diffs for files changed by a task.
- `ApprovalCard` renders `write_file`/`edit_file` previews (diffs computed in
  `Runtime.build_preview`, not via `changes.py`).
- Settings → Update (`frontend/src/pages/settings/UpdateSection.tsx`): git mode shows commit
  badges, dirty files, commits-to-pull list and step results; release mode shows the connected
  repository, current version, latest release tag, platform asset and release notes, and
  auto-checks GitHub Releases on open. Both share the apply result table, restart note and
  update-settings card (release mode swaps the git remote/branch/custom-command fields for
  `repository` + the read-only `GitHub Releases · latest` channel).

Next: [Development guide →](13-development.md)
