# 12. Change tracking, review & self-update

Three features that touch git and the filesystem directly: per-task **change tracking**
(`changes.py`, `diffutil.py`), the **Review tab** service (`review.py`) and **self-update**
(`update.py`).

```mermaid
flowchart TD
    A["POST /api/tasks"] --> B["task row returned immediately<br/>baseline = {kind: pending}"]
    B --> B2["background thread: init_baseline<br/>git tree via throwaway index OR snapshot manifest"]
    B2 --> B3["baseline stored · empty change cache primed<br/>task.updated + files.changed"]
    B3 --> C["agent edits: write_file · edit_file · shell"]
    C --> D["emit_files_changed → invalidate cache → tracker.changes(task)"]
    D --> E["diff baseline → worktree<br/>untracked · deletions · renames"]
    E --> F["accepted_hunks filtered out"]
    F --> G["WS files.changed → Changes tab"]
    G -->|accept hunk / file| H["accepted_hunks row<br/>(hidden from pending review)"]
    G -->|reject hunk / file| I["reverse-apply hunk / restore file on disk"]
```

## 1. Per-task baselines and change tracking (`changes.py`)

Every normal task takes a **baseline** of its main working directory when it is created
(`ChangeTracker.init_baseline(task_id, workdir)`), stored on `tasks.baseline`. The HTTP
`POST /api/tasks` path calls `Runtime.create_task(..., defer_baseline=True)`: the task row is
created with `baseline = {kind: "pending", root}` and returned immediately, while a daemon
thread builds the real baseline. When it finishes, the runtime updates the row, primes the
change cache with “no changes” (nothing changed between the two), and emits `task.updated` +
`files.changed`; `ChangeTracker.wait_baseline(task_id)` unblocks any diff/action that needs the
baseline meanwhile. `GET /api/tasks/{tid}/changes` answers `{baseline_pending: true, files: []}`
immediately while pending (the Changes tab shows *Preparing change tracking…*), and
`Runtime.list_dir` skips changed-path lookup until the baseline is ready, then uses
`ChangeTracker.changed_paths_cached`: fresh cache if available, otherwise the stale cached
set (or empty) immediately while a daemon thread recomputes the diff. Directory entries are
read with one `os.scandir` pass (no repeated `is_dir`/`stat` per child) and changed-flag
lookups are set membership (no per-file scan over the changed list). Direct
`Runtime.create_task()` calls (tests/scripts) still build the baseline synchronously unless
`defer_baseline=True` is passed inside a running event loop.

- **git repository** (`git rev-parse --show-toplevel` from the workdir is a repo — note the
  baseline root is the **git root**, not the subdirectory):
  `git add -A` is executed against a **throwaway index** (`GIT_INDEX_FILE` in a temp dir) so
  the working tree's untracked and uncommitted files are captured exactly as they are, then
  `git write-tree` gives a tree hash → `baseline = {kind: "git", root, tree}`. Nothing in the
  user's real index or repo is modified.
- **plain directory** (no git): a snapshot under `<home>/snapshots/<task_id>/` — a manifest
  (`{rel: {hash, size, mtime_ns, ctime_ns}}`; legacy string-hash manifests are still read)
  plus copies of the files that are later needed for hunk context/restore. Walking skips
  `.git`, `node_modules`, caches etc. (dir names matched case-insensitively for Windows) and
  binary/large files are not copied. Symlinked files/directories are skipped (they could point
  outside the workspace); the manifest lives `0600` inside the private `0700` home.
- Failure to take a baseline is logged and recorded as `{kind: "none", root}` (the Changes tab
  then reports no changes).

`ChangeTracker.changes(task, include_accepted=False)` computes the **working directory now
vs. the baseline**:

- git: `git -c core.quotepath=false diff --raw --no-renames -z <tree> --` style plumbing (or
  `diff-index`) to get added/modified/deleted/renamed paths, then per-file unified diffs
  (`git diff --no-color -U3 <tree> -- <path>` / `--no-index` fallback for untracked); a
  `_git_changes_fallback` handles odd environments.
- snapshot: scan once; when an entry's `size` + `mtime_ns` + `ctime_ns` still match the
  baseline manifest the file is **not read at all** (stat fast path — a big win on Windows
  where Defender scans every file open). Only changed files are read/hashed; changed text is
  decoded once and reused for `difflib.unified_diff`.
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

`changed_paths(task)` returns the set of paths differing from the baseline (derived from the
same raw diff list, not a second full `changes()` computation) — used by the Files tab
(changed marker) and `emit_files_changed` (after `write_file`/`edit_file`/`shell`, the runtime
invalidates caches and emits `files.changed` so open tabs refresh).

**Caching & concurrency:** `ChangeTracker` caches the raw diff list per task for
`CACHE_TTL_S` (10 s) when callers pass `use_cache=True` (the API endpoints, `Runtime.list_dir`,
`emit_files_changed`); direct `tracker.changes(task)` calls stay uncached for tests and
internal correctness. One full diff per task runs at a time: `_raw_files` takes a per-task
lock and re-checks the cache after waiting, so a directory-listing background refresh, the
Changes tab and `emit_files_changed` share a single git scan instead of running duplicates.
Any mutation through Salfa invalidates the task cache explicitly
(`emit_files_changed`, `reject`, `reject_file`), the deferred baseline primes an empty cache,
and `GET /changes?refresh=1` (the Changes/Files **Refresh** buttons) bypasses the cache.
In-flight background refreshes from before an invalidation are discarded via a cache epoch
counter. `git_root()` is cached per workdir for 30 s. The blocking filesystem/git work in the API
(`/changes`, `/files`, `/file`, hunk/file actions, review endpoints) runs in
`asyncio.to_thread` so a slow scan never stalls the single event loop and the UI stays
responsive. The frontend store also coalesces concurrent `fetchChanges(id)` calls per task,
and the Files tab keeps its tree + recently opened files in a session cache (stale-while-
revalidate) so revisiting the tab paints instantly.

GUI: `ChangesTab.tsx` — file list on the left + full-file view on the right (`DiffView.tsx::FileWithHunks`) with Accept/Reject per hunk (hunk header pinned) and per-file buttons. The GET response and hunk/file action responses include the current file text (`include_content=True`) so the whole file renders around each hunk; lightweight event callers omit it. Accepted hunks are hidden from the pending list, so their lines show up as normal context lines in the full file.

## 2. Review service (`review.py`)

Read-only git inspector for any directory, independent of a task:

- `status(path, refresh=False)` → `{path, is_git, repo_root, error?, branch, detached, head,
  head_subject, dirty, working_copy: [...], branches: [...], stashes: [...], commits: [...]}`.
  `_repo_root` resolves the toplevel once (cached 15 s); the seven independent probes
  (symbolic-ref, `rev-parse --short HEAD`, `log -1 --format=%s`, `status --porcelain=v1 -z
  --untracked-files=all`, `for-each-ref refs/heads`, `stash list`, `log -n 60`) run
  **concurrently** in one `ThreadPoolExecutor` wave (`_git_many`) instead of seven sequential
  git process spawns (each spawn costs a few hundred ms on Windows).
- `diff(path, mode, base=…, head=…, ref=…, refresh=False)`:
  - `mode="working"` → `git diff HEAD --` + `git status` in parallel (falling back to Git's
    empty tree for an unborn HEAD), untracked files rendered as new-file diffs;
  - `mode="branch"` → `git diff <base>...<head> --` (or `base..head` if no merge-base) +
    `git rev-list --count`;
  - `mode="commit"` → `git show` patch + metadata;
  - `mode="stash"` → `git stash show -p [--include-untracked]`.
- **Cache:** status and diff results are cached in `ReviewService` for 6 s
  (`ReviewService.invalidate()` clears them, called by `emit_files_changed` after Salfa edits);
  the API accepts `refresh=true` (the Review tab's **Refresh** button passes it) to bypass the
  cache. Endpoints run in `asyncio.to_thread`.
- Non-git paths return `is_git: false` and an `error` (“not a git repository”) — the tab
  stays disabled.
- Limits: diffs are clipped to a max size; huge files/binary handled with a note.
- Output is plain text diff consumed by `DiffView` (the API returns `{diff, files?}`).

GUI: `ReviewTab.tsx` (repo path picker + Browse, status cards, working copy list + diff,
branch compare selects, stashes, commits; `compare-run` testid); explicit Refresh requests
fresh status + diff, initial tab opens reuse the short-lived cache.

## 3. Self-update (`update.py`)

Settings → Update (`update` section): `enabled` (default true), `repository`
(`fm94/Salfa`, GitHub `<owner>/<repo>` used for release-based updates), `repo_dir`
(empty → auto-detect the checkout Salfa runs from: walks up from the package file to a
directory with .git), `remote` (origin), `branch` (empty = current branch),
`install_command` / `build_command` (empty = auto), `restart` (default true),
`auto_check` (default true: background check at most once a day),
`last_update_at` (stamped on success).

### Checking & caching

`Runtime.get_update_status(fetch)` wraps `update_mod.check_status` under a lock. A check with
`fetch=true` persists the result to `<home>/cache/update_status.json` (`0600`); `fetch=false`
serves that cache when its `version` matches `__version__` and its repository/remote still
match the config (so a result from an older build or different repo is ignored). Opening
Settings → Update paints the cached status then **always** requests `fetch=true`, so a cached
"up to date" can never hide a newer release. `Runtime.start_auto_update()` (started from the
FastAPI lifespan) wakes every 5 minutes but runs `maybe_auto_check_update()` only when
`enabled && auto_check` and the cached `checked_at` is older than 24 h (1 h retry after
`fetch_failed`). Background checks emit an ephemeral `update.status` WebSocket event; the SPA
shows a sidebar update badge (next to the version) and a one-time toast. Manual/failed checks
behave the same way and update the same cache.

Every install stays **connected to the repository**: a git checkout tracks its remote branch;
the installed desktop shell (`SALFA_DESKTOP=1` + `SALFA_DESKTOP_PACKAGED=1`) tracks the
single desktop installer for its platform; legacy standalone binaries (`sys.frozen`) or a pip
install (no `.git`) track the legacy release assets. `check_status` returns
`mode: "git" | "desktop" | "binary" | "package"` and the API/UI pick the matching view.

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

### Release mode — `check_release_status(mode="desktop"|"binary"|"package", repository, fetch=True)`

Calls `GET https://api.github.com/repos/<repository>/releases/latest` (cached per repo for
`RELEASE_CACHE_TTL` = 120 s so `fetch=False` / apply-time checks do not re-hit GitHub) and
reports the same status shape plus release fields:

```
{mode, repository, repo_url, version (__version__), latest_version, latest_tag, release_url,
 published_at, release_notes, asset, asset_url, asset_kind, sha256_url, executable,
 behind (1 if newer), can_update, reason: not_checked | up_to_date | update_available |
 unsupported_platform | fetch_failed, error?, checked_at}
```

- `asset` for `desktop` = `desktop_asset_for_platform(latest)` — one installer per platform:
  `Salfa-Setup-<v>.exe` (Windows x64), `Salfa-<v>-arm64.dmg` (macOS Apple Silicon),
  `Salfa-<v>-x86_64.AppImage` (Linux x86_64); empty on other platforms;
  for legacy `binary` = `release_asset_for_platform()` (`salfa-windows-x86_64.exe`,
  `salfa-linux-x86_64` on x86_64, `salfa-macos-arm64` on Apple Silicon; empty elsewhere);
  for `package` = `salfa-<latest_version>-py3-none-any.whl`.
- Version comparison is semver-ish (`_version_key`: numeric triple, stable > prerelease).
- Up to date when `latest <= __version__`; a missing asset for a newer release yields
  `unsupported_platform` with a pointer to the desktop/source install.
- Metadata (package name, installer scripts) stays server-side; credentials are never stored.
- `POST /api/update/apply` returns **409** in desktop mode: the Electron shell owns the
  install. The web UI calls the shell's `installUpdate` IPC with the status fields
  (`asset`, `asset_url`, `sha256_url`, `asset_digest`, `latest_version`) instead.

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
   missing platform asset / **missing checksum** (`reason="missing_checksum"` when the release
   has neither `SHA256SUMS.txt` nor a GitHub API `digest: "sha256:…"` for the asset).
2. Stream the asset into a staging file **next to the installed executable**
   (`.<exe>.new-<ts>`, so the final `os.replace` is atomic on the same filesystem); downloads
   larger than `MAX_ASSET_BYTES` (512 MB) are refused.
3. Verify the SHA-256 **fail-closed** (`_verify_asset_checksum`): fetch `SHA256SUMS.txt` and
   find the asset entry, or fall back to the GitHub API asset digest; any mismatch, missing
   file, fetch error or unlisted asset aborts and nothing is replaced (the hash is compared
   with `secrets.compare_digest`).
4. Replace the executable: `os.replace(staging, exe)`. If the OS refuses (Windows locks a
   running executable), rename the old file to `<exe>.old-<ts>` first, move the new one in,
   restore the backup if that fails; stale `.old-*` backups are pruned on the next update.
   Read-only locations (e.g. an AppImage mount) fail with the release URL + manual
   instructions.
5. Return `before = __version__`, `after = latest_version`; the API restarts the server so the
   new binary serves the next request.

Package path (`apply_package_update`): same fail-closed download + SHA-256 verification in a
temp dir, then `[sys.executable, "-m", "pip", "install", "-q", "--upgrade", <wheel>]` (step
`pip install --upgrade <wheel>`), temp dir removed afterwards.

The repository slug in `update.repository` is validated as `owner/name` before calling the
GitHub API.

### Desktop whole-app update (`desktop/updater.js`)

Installed Electron shell (`SALFA_DESKTOP_PACKAGED=1`) updates itself, not just its backend:

1. The Update page gets the desktop-mode status (`mode: "desktop"`, single installer asset)
   and calls `window.salfaDesktop.installUpdate(statusInfo)` — an IPC handler in
   `desktop/main.js` (`update:install`, same-origin check, one update at a time).
2. `updater.prepareUpdate()` accepts only `https` URLs on `github.com`,
   `api.github.com` or `*.githubusercontent.com`, and only an installer name matching the
   running platform (`Salfa-Setup-*.exe` / `Salfa-*.AppImage` / `Salfa-*.dmg`). It downloads
   to a temp dir (600 MB cap), throttles progress events to ~1% steps (so the bar stays in
   sync instead of lagging behind the close), rejects truncated downloads (`received !=
   Content-Length`), fetches `SHA256SUMS.txt` (or the GitHub asset digest), and verifies
   SHA-256 before staging. Phases are appended to `<userData>/logs/update.log`.
3. Platform staging:
   - **Windows** — spawns the downloaded `Salfa-Setup-<v>.exe` directly (detached) with
     `--updated /S --force-run` (the same contract as electron-updater): the NSIS installer
     waits for / takes over the running Salfa.exe, installs silently without a PowerShell
     helper, and starts the new version itself when finished. The main process awaits the
     `spawn` event before scheduling `app.quit()` 450 ms later, so a spawn failure keeps the
     window open and shows the error. Stale `%TEMP%\salfa-update-*` dirs older than 10 min are
     removed on the next launch.
   - **Linux AppImage** — copies the new AppImage beside the current `$APPIMAGE`
     (`.<name>.update-<pid>`, 0755), spawns a detached `/bin/sh` helper that waits for the
     PID to exit, atomically `mv -f`s it over the original AppImage and relaunches it.
   - **macOS** — mounts the `.dmg` with `hdiutil`, copies `Salfa.app` with `ditto`, detaches;
     the detached helper waits for the PID, moves the old bundle aside, `ditto`s the staged
     bundle into place (restoring the old one on failure), clears the quarantine flag and
     runs `open -n`. The old app directory must be writable.
4. `main.js` sets `SALFA_DESKTOP_PACKAGED=1` (packaged) or `0` (dev `npm start`) for the
   backend; then schedules `app.quit()` 450 ms after the installer was spawned. The POSIX
   helper (or the Windows NSIS installer with `--force-run`) outlives the old process and
   relaunches the new version. Errors before launch are returned inline and shown in the
   progress row; the app never quits on a failed download/checksum/spawn.
5. The Update page renders one progress bar driven by `update:progress` events
   (`downloading` percentage, `verifying`, `installing`) and no step log, confirmation window
   or settings card. `desktop/updater.test.cjs` unit-tests URL/asset allowlists, checksum
   parsing and hashing; `scripts/smoke-desktop.mjs` asserts the preload bridge exposes
   `installUpdate` / `onUpdateProgress`.

### Restart (`spawn_restart(home, host, port, *, desktop=False, watch_parent_pid=None)`)

The API handler (`POST /api/update/apply {restart}`) runs `apply_update` in a thread; if it
succeeded and `restart` is allowed (`update.restart` and the request flag) it schedules
`spawn_restart`: a detached process (`DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP` on Windows,
`start_new_session=True` on POSIX) running either the frozen binary directly or
`[sys.executable, "-m", "salfa", "serve", "--host", host, "--port", port, "--home", home,
"--no-open"]`, with stdout/stderr appended to `<home>/logs/restart.log` (plus a timestamped
`--- restart … ---` marker per attempt).

**Clean environment for the replacement:** `clean_restart_env()` strips PyInstaller's
one-file runtime variables (`_PYI_*`, `_MEIPASS2`, `PYINSTALLER_RESET_ENVIRONMENT`) and removes
entries pointing at the old extraction directory from `PATH`, `LD_LIBRARY_PATH`,
`DYLD_LIBRARY_PATH` and `DYLD_FRAMEWORK_PATH`. Inheriting those made a respawned binary reuse
the old process's temporary extraction directory — which the exiting bootloader deletes —
so the replacement died on Windows (leaving the UI waiting forever) and could load stale
libraries on POSIX. The child also inherits `SALFA_RESTART_DELAY=2.0`,
`SALFA_RESTART_WAIT_HOST=<host>` and `SALFA_RESTART_WAIT_PORT=<port>`; `cli.main()` sleeps for
the delay, then `_wait_for_port_release()` probes the port until the old server stops accepting
connections (bounded to 25 s; handles slow shutdowns and Windows socket quirks) before uvicorn
binds. The API then runs `_finish_update_restart(rt)`: after 0.8 s (response flushed) it awaits
`rt.shutdown()` with a 5 s timeout and exits with `os._exit(0)`. Host/port are the ones the
server was started with (`rt.serve_host_port`, remembered in `cmd_serve`). The GUI polls
`/api/health` and reloads automatically; the response carries `restarting: true` and a
`restart_note`. The Update UI starts the update immediately (no confirmation modal) and shows
a compact progress bar (`Updating…` → `Restarting…` → done/error).

**Desktop app (`SALFA_DESKTOP=1`)**: whole-app updates no longer restart the backend; the
Electron shell replaces its own installer and relaunches (above). The same in-place restart
machinery is used by **Settings → Backend → Restart** (`POST /api/system/restart`, one
button per server, local or remote): it calls `spawn_restart()` for the target backend on its
own host/port, schedules `_finish_update_restart(rt)`, and the GUI waits for the health
endpoint to drop and come back before reloading (active server) or refreshing its status
(other servers). When the backend runs inside the desktop shell, the replacement gets
`SALFA_DESKTOP=1` and `SALFA_WATCH_PARENT_PID` (from `SALFA_ELECTRON_PID` or ancestry
discovery) so the parent watchdog started in `Runtime.startup()` exits it when Electron is
gone; a clean exit (code 0) keeps the window open while the page reconnects.

Tests (`test_update.py`) build scratch git repositories (`origin` bare + clones) and run
`check_status`/`apply_update` with `run_install=False/run_build=False` or trivial custom
commands; release tests monkeypatch `_http_get_json` / `_download_asset` / `_http_get_text` /
`_run` to cover up-to-date, update-available, unsupported-platform, fetch failure, binary
replacement, checksum mismatch, pip upgrade, desktop mode (`mode="desktop"` asset selection,
`/api/update/apply` 409, `/api/system/restart` spawning with desktop watchdog), the daily
check cache, and the restart env (spawn + PID detection).

## 4. Related GUI pieces

- `FilesTab` diff mode and `DiffView` show the same unified diffs for files changed by a task.
- `ApprovalCard` renders `write_file`/`edit_file` previews (diffs computed in
  `Runtime.build_preview`, not via `changes.py`).
- Settings → Update (`frontend/src/pages/settings/UpdateSection.tsx`): only the current
  version, the last-checked timestamp, **Check for updates**, and (when available) **Update**.
  Opening it paints the cached result and refreshes in the background. Desktop mode uses
  `desktopApi().installUpdate()` + `onUpdateProgress` (one progress bar, then the app closes
  and reopens); git mode calls `/api/update/apply` and shows an indeterminate bar until the
  backend restarts. No update settings card — config keys stay in `config.yaml`.

Next: [Development guide →](13-development.md)
