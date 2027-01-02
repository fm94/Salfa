# Changelog

All notable changes to Salfa are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and releases use
[Semantic Versioning](https://semver.org/): `MAJOR.MINOR.PATCH`, with `-rc1`/`-beta.1` suffixes
for prereleases. The version has a single source of truth — `__version__` in
`backend/salfa/__init__.py` — bumped with `python3 scripts/bump_version.py` (see
[RELEASING.md](docs/RELEASING.md)).

## [Unreleased]

### Added

- **Trusted Tailscale HTTPS for phone/Mac dictation (no per-device TLS setup)** — when Salfa
  listens on a non-loopback host (`--host 0.0.0.0` / LAN IP) and the machine is on a tailnet
  with MagicDNS + HTTPS Certificates enabled, Salfa automatically publishes itself through
  Tailscale Serve at its trusted `https://<host>.<tailnet>.ts.net/` address (Tailscale
  issues/renews the certificate; nothing is installed on phones or Macs). If HTTPS is off for
  the tailnet, the banner prints the one-time Tailscale admin enable link and a background
  watcher publishes the URL within seconds of enabling; `/api/health` exposes
  `trusted_url`/`trusted_enable_url`; `server.tailscale_serve: false` disables the behavior.
  Plain HTTP remains the default listener for localhost/LAN/tailnet so the desktop app and
  agents keep working, and the Salfa desktop app's localhost window can dictate while
  driving a remote HTTP backend (same client-side recording model as Hermes Desktop).
- **Workflow planning is now opt-in per task** — new `workflow_enabled` column/toggle in the
  task header (default **off**). On: the workflow instructions, `workflow_plan` /
  `workflow_update` tools and `<workflow-status>` tail blocks are injected and the agent
  creates/maintains the plan. Off: none of them are sent, workflow tool calls are rejected and
  no workflow is generated. Toggling rebuilds the prompt epoch immediately; the Workflow tab
  explains the off state and disables *Ask agent to create plan*.
- **Local dictation (TinyASR English)** — a small microphone button in every task and quick-chat
  composer starts recording on the first click (nothing is inserted while you speak) and, on the
  second click, transcribes the recording and appends the text to the current draft so you can
  edit it before sending; dictating again appends another utterance. The engine is
  **TinyASR** (English model, 33.7 MiB, Apache-2.0) running fully offline as WebAssembly in a
  browser/Electron worker — audio never leaves the device, no API key or external provider is
  needed. The backend downloads/verifies the pinned model once to `<Salfa home>/stt/tinyasr/`
  (`/api/stt/status`, `/api/stt/install`, `/api/stt/asset/{name}`); the **Settings → Dictation**
  section (its own nav entry) turns dictation off to hide the mic and unload the worker/model
  memory (~120 MB). CSP adds `'wasm-unsafe-eval'`, `Permissions-Policy` allows same-origin
  microphone, and the Electron shell permits audio capture for the local app. The mic sits
  just left of Send; model/effort composer controls share the same font and color (`--text-2`)
  and the Send button is a plain round accent button (no gradient).
- **Per-chat skills picker** — a **Skills** dropdown in the task/quick-chat header lists every
  skill with a checkbox (`task.skills_enabled`, JSON list or `null`). Only selected skills
  enter the `# Skill index` (name + description, never full bodies) and `skill_view` enforces
  the selection. Tasks default to all globally enabled skills; quick chats default to none and
  can opt in, gaining `skill_view` without other tools. New tasks/quick chats start clean and
  changes rebuild the epoch immediately.
- **Chat turn metrics** — the collapsed `Thought · N rounds` header now shows total execution
  time for the turn (wall time across model rounds, tools and waits; ticking live while
  active), real token usage (input + output, with cached/input/output breakdown in the
  tooltip) and the number of tool calls, separated by the same middle dot (`·`) as the round
  count; the first-line reasoning preview was removed.
- **Debug JSON syntax highlighting** — request/response/stream-event JSON in the Debug tab is
  highlighted (keys, strings, numbers, booleans/null, punctuation) without new dependencies.

### Changed

- **Quick chats use the active server** — creating a quick chat (New → New quick chat or the
  Home button) now runs on the server currently selected in the status bar instead of always
  forcing the local backend. With a remote backend active it creates the quick chat there
  using that server's providers/models and stays on it, instead of switching back to local
  (and failing when the local backend has no providers).
- **Status-bar server menu cards** — each server row is now a single rounded card: status dot,
  name + `local`/`remote` tag, `this device` or the host/IP, the backend version, and the
  restart icon right-aligned inside the same box (with a subtle divider); the active row is
  highlighted as a whole.
- **Sidebar brand** — removed the gradient “S” icon from the sidebar header; only the script
  **Salfa** wordmark remains, slightly larger (29px).
- **Composer polish + own Dictation settings section** — the dictation mic moved next to the
  Send button (immediately left of it), model name and effort level now use the same font
  and color (brighter `--text-2`, hover `--text`), and the Send button is a simple round accent
  button without the old gradient. Dictation
  moved out of Agent & compaction into its own **Settings → Dictation** section, and the
  page no longer crashes when connected to an older backend that does not send `stt`
  settings (it hides the mic and shows a restart hint instead).
- **HTTPS guidance for network dictation** — the microphone error and tooltip fetch
  `/api/health` on plain-HTTP pages and show the backend's trusted Tailscale HTTPS URL (or
  the one-time tailnet enable link when HTTPS is still off) plus the desktop-app and keyboard
  microphone options; proxy headers (`x-forwarded-*`) block local token injection so Tailscale
  Serve traffic never receives the Salfa token, and WebSocket origin checks honor
  `X-Forwarded-Host` from loopback proxies.
- **Composer model/effort controls are plain text** — the model and effort pickers in the
  composer footer no longer look like bordered pills/buttons: they show only an icon + text
  (model icon + model name; light bulb + lowercase `default` / `off` / `low` / `high` /
  `max`, without the “effort:” prefix, no chevron). Clicking them still opens the pickers.
- **Restart backends from the server menu** — every backend row in the status-bar server
  dropdown now has a restart icon (⟳) that calls the same shared restart flow as Settings →
  Backend → Restart (POST `/api/system/restart`, wait for down→up health, reload/refresh).
- **Status bar layout** — the status bar spans the full width along the bottom and is split
  at the sidebar divider: the left generic cell under the sidebar holds the server switcher
  and the task status (Idle / …), while the right cell holds the task-specific segments
  (branches, model, context, tokens, cache, cost, latency) and ends with the bare software
  version (`vX.Y.Z`) instead of the prompt-epoch readout. The vertical sidebar/main line
  continues straight to the bottom edge.
- **Trimmed task header** — removed the agent name chip (the agent is already shown on each
  sidebar task row) and the *Reload context* button (*Compact* and *Learn now* remain; prompt
  epochs still rebuild on model switches, workflow/skills toggles and via the API). Settings,
  Memory and Agents help text no longer reference the removed button. The approval pill now
  has the same fully rounded (`999px`) shape as the task state and PR pills.
- **Sidebar wordmark font** — the `Salfa` wordmark next to the logo mark now uses a bundled
  calligraphic script font (Great Vibes subset, SIL OFL, ~4.7 KB woff2; `Salfa Script`) with
  local script fallbacks; no runtime web-font request and no other UI text changed.
- **Review tab folder dropdown** — lists only the folders loaded into the task (primary
  working directory + extra workspace folders), never recent locations; the arbitrary folder
  browser was removed from the Review tab.
- **Prompt audit** — confirmed (and documented in Debugging → Request view) that the system
  prompt embeds no tool schema definitions; tool schemas are sent only in the `tools` array.
  The system prompt now omits the skill index section/rules when no skills are selected, and
  the default task prompt is ~9.8 KB with workflow planning off.

### Fixed

- **Skills index now matches the selection in every path** — subagent prompts, epoch drift
  hashing and tool gating use the per-chat `skills_enabled` selection consistently.

## [0.15.0] - 2027-01-02

### Added

- **OpenCode-style parallel tool execution** — consecutive independent calls in one assistant
  step now run concurrently: read-only tools (`read_file`, `grep`, `glob`, `skill_view`,
  `web_search`, `web_extract`), `vision_analyze`, `subagent`, and `shell` calls that need no
  approval (`_is_parallel_call` + `asyncio.gather`). Tool rows are still persisted in the
  original call order, so the transcript stays deterministic. Writes/edits,
  `process_manage`, workflow/memory/`ask_user`/MCP/custom tools and approval-gated shells stay
  sequential barriers.
- **Foreground timeout → background (OpenCode semantics)** — a `shell` command still running
  at its timeout is no longer killed: `ProcessRegistry.adopt` keeps its process group and
  captured output alive in the tracked background log, returning `process_id`, partial output
  and a notice not to start another copy. The existing executor drain tasks keep appending
  through an append hook; the old kill-group fallback remains when no registry is present.
- **Background completion notices** — when a tracked background process exits (explicit
  `background: true` or timeout adoption), Salfa appends a user-role
  `<background-result kind="shell" …>` message (output capped head+tail, closing tag
  escaped). If the worker is running, the notice is queued and promoted at the next turn
  boundary; if the task is idle, it becomes active and resumes the worker automatically.
  `process_manage` poll/log/wait/kill results that already observed the exit suppress/remove
  the duplicate queued notice (`_on_process_awaited`).

### Changed

- **Leaner default system prompt** — compressed the operating rules and subagent prompt
  (OpenCode-style minimalism; default task prompt dropped from ~14.8 KB to ~10.3 KB) while
  keeping the safety, verification, canonical-API, input-read-only and repo rules. The shell
  guidance now documents parallel batches, timeout auto-background and `<background-result>`
  notices; `workflow.PROMPT_INSTRUCTIONS` was shortened; the tool schemas describe
  `background: true` as "DO NOT poll for completion". Shell schema JSON is ~13.3 KB.

### Fixed

- **False verification nudges after native builds** — `_looks_like_verify_command` now
  recognizes `g++`/`gcc`/`clang`/`c++`/`cmake`/`ninja`/`msbuild`/`rustc`/`zig`, `Rscript`/
  `R CMD check`/`julia`/`java`/`javac`/`kotlinc`/`swift` and `valgrind`, so C/C++/R/Rust/Java
  edits that were actually built/tested no longer get a redundant "no fresh verification"
  turn.
- **Background process completion notices keep the transcript clean** — queued notices are
  dropped when `process_manage` already delivered the result, and active notices are never
  deleted; completion callbacks are isolated so a notification failure cannot break process
  finalization.

## [0.14.0] - 2027-01-01

### Added

- **Background shell processes** — `shell` accepts `background: true` and returns immediately
  with a `process_id` (pid, command, workdir, `status: running`) so the model can keep working
  on other things while long builds, tests, watchers or servers run. A new `process_manage`
  built-in supports `list`, `poll` (new output since the last poll), `log`, `wait` (until exit
  or timeout) and `kill`; read actions are auto-approved in *auto* mode, `kill` asks, jobs are
  scoped per task, and a successful background verification wait counts toward the
  verification ledger. Output is logged under `<home>/cache/processes/<task_id>/<id>.log`,
  metadata is persisted in the new `processes` table (stale rows marked `lost` on startup,
  jobs stopped on task deletion/shutdown), and ephemeral `process.updated` events drive a
  compact running strip in the task view (status, command, live elapsed seconds, stop button)
  that stays visible while any job runs. New API routes: `GET /api/tasks/{tid}/processes` and
  `POST /api/tasks/{tid}/processes/{pid}/kill`; the prompt now directs long-running work to
  this tracked background mode instead of `setsid`/`nohup`/`&` detaching.

### Fixed

- **Collapsed thinking-section header styling** — restored the `.reasoning__head`,
  `.reasoning__label`, `.reasoning__preview` and `.reasoning__meta` rules that the dead-CSS
  cleanup removed (but `TurnThinking` still uses). The brain icon is now a flex item with its
  gap and violet tint, and the tag/preview/meta use the intended 11.5 px/10.5 px text with
  ellipsis truncation instead of gluing the SVG to “Thought” at body font size; the e2e suite
  asserts the computed layout while collapsed.

## [0.13.0] - 2027-01-01

### Added

- **Vision tool** — the new `vision_analyze` built-in inspects local images inside the
  workspace (PNG, JPEG, GIF, WebP and PPM/QEMU screendumps, with PPM converted to PNG by a
  stdlib-only encoder) through a new auxiliary **Vision** model purpose (defaults to the task
  model, reasoning effort `low`, configurable under Settings → Models & auxiliary or
  `auxiliary.vision`). Only the text analysis enters the conversation; usage is logged under
  purpose `vision`. Subagents do not receive the tool.
- **Shell Python fallback** — the shell tool appends Salfa's own interpreter directory to
  `PATH`, so `python3` helper scripts work even in minimal containers without a system Python;
  project interpreters on the existing `PATH` keep precedence.

### Changed

- **Adaptive workflow planning** — `workflow_plan` is now optional and recommended for
  multi-step tasks instead of being a mandatory first call on every task; milestone updates are
  batched and the plan is closed out before the final answer. This removes a forced extra turn
  and repeated bookkeeping calls from quick tasks while keeping the Workflow tab for planning.
- **Leaner agent guidance** — prompt rules now ask for proportionate effort (stop once the
  deliverable and its natural checks pass, avoid unrelated optional side-chases or extra
  diagnostic harnesses), canonical library/default APIs (including parser-based normalization
  over hand-rolled scanners), fully detached background services, treating task inputs as
  read-only until copied to scratch, and inspecting screenshots with `vision_analyze` instead
  of pixel heuristics.
- **Turn-budget prompt + bounded reasoning replay** — the prompt now leads with an economical
  turn rule (batch shell checks, prefer full-file writes, one focused verification, no extra
  harnesses or cleanup passes, honor literal ports/paths and the exact script interpreter,
  stop once the artifact works) and the verify nudge asks for a single focused check. On
  DeepSeek-style thinking providers, replayed `reasoning_content` is deterministically clipped
  to a head+tail window (`MAX_REASONING_REPLAY_CHARS = 1600`, never empty) instead of echoing
  each turn's full chain-of-thought; the full reasoning stays stored for the UI and wire bytes
  stay prefix-cache stable, cutting input tokens on long tool loops.
- **Concise vision analysis** — vision helper calls now default to a concise system prompt
  (`VISION_SYSTEM_PROMPT`, at most three short sentences / brief bullets) so repeated
  screenshot checks return actionable text instead of long descriptions.

### Fixed

- **Shell hanging on daemonized services** — `shell` now returns as soon as the direct
  command exits instead of waiting for background daemons (e.g. `nginx`) that inherited the
  stdout/stderr pipes to close them; a command that started a service no longer stalls until
  the shell timeout while the service keeps running. Detached readers are cancelled after a
  short drain grace, and timeout/cancel still kills the process group cleanly.

## [0.12.0] - 2026-12-31

### Fixed

- **Cross-platform line endings** — `write_file` and Changes hunk rejection now write exact
  bytes (LF files stay LF and CRLF files stay CRLF on Windows, Linux and macOS); diff parsing
  normalises CRLF diff output before matching hunks.
- **Attachment memory growth** — inline attachment blob URLs now use a bounded, ref-counted
  LRU cache (32 entries / 24 MB); evicted URLs are revoked, and popped-out image viewers use an
  ephemeral URL instead of retaining every attachment for the whole session.
- **Desktop shell hardening** — window-chrome IPC handlers reject senders outside the bundled
  app origin, the macOS DevTools menu entry exists only in dev builds, external open/log-path
  promises are handled, and a failing `server.log` stream can no longer crash the app.
- **Deleted-task cache retention** — `ChangeTracker.forget()` clears per-task caches/locks on
  delete; `git_root` cache growth is bounded.

### Changed

- **GZip responses** — JSON/JS/CSS/HTML responses above 1 KB are compressed (~71% less wire
  transfer for the initial app load; SSE/media types skipped).
- **Crash recovery** — the React root is wrapped in an `ErrorBoundary` that shows a reloadable
  crash screen with technical details instead of a blank window.
- **Stricter TypeScript** — `noUnusedLocals` and `noUnusedParameters` are enabled in
  `tsconfig.json`, so `npm run build`/`typecheck` catch dead locals; removed the unused direct
  `highlight.js` dependency (still installed transitively via `rehype-highlight`).
- **Shared helpers** — binary-file sniffing is centralised in `util.is_binary_bytes`, and
  `formatBytes` moved to `lib/format.ts` (composer/attachments use one implementation).

## [0.11.0] - 2026-12-31

### Added

- **Rename terminal tabs** — double-click a terminal tab title to rename it inline (Enter
  saves, Esc cancels, empty reverts to `Terminal N`), or right-click the tab and choose
  **Rename** (the menu also has **Close**). Custom names survive collapsing/reopening the
  panel.
- **Select / deselect all discovered models** — the provider editor's *Discover models*
  dialog now has **Select all** and **Deselect all** buttons next to the filter for the
  whole discovered list.
- **Collapsible providers in the model picker** — the composer's model picker now shows
  providers as collapsed rows (current model + model count); clicking one provider expands
  its models, opening another closes the previous one, and clicking the open provider again
  collapses all.

### Fixed

- **Windows desktop self-update** — the shell now spawns the downloaded NSIS installer
  directly with `--updated /S --force-run` instead of running a PowerShell helper script
  (which could be blocked by policy and left the app closed on the old version). The NSIS
  installer waits for the old app, installs silently and launches the new version. Download
  progress updates are throttled to ~1% steps (the bar no longer lags/freezes around 60%
  before the window closes), truncated downloads are rejected, a missing installer fails
  before the app quits, and the whole flow logs to `<userData>/logs/update.log`.

## [0.10.0] - 2026-12-31

### Added

- **Tabbed bottom terminal** — the task terminal now docks at the bottom across the full
  workspace width (long lines fit, drag the top edge to resize) and supports multiple
  independent shell tabs (`+`, switch, close, closing the last tab collapses the panel).
- **Instant Files tab** — directory listings return without waiting for the task's git diff
  (change markers refresh in the background), the tree and recently opened files are cached
  for the session (stale-while-revalidate on Chat ↔ Files switches), and a single `scandir`
  pass plus set-based change lookups speeds up large folders. One diff per task is shared
  between the Changes tab, `emit_files_changed` and listing refreshes.

### Changed

- **Compact task header** — one row with the title on the left; task state, PRs, agent name,
  approval, Reload context, Compact and Learn now on the right. The working-directory path
  was removed from the header.
- **Model and effort pickers moved into the composer footer** (right, before Stop/Send) for
  tasks and quick chats; the “Enter to send · @ references · Shift+Enter…” hint line was
  removed.
- **Sidebar brand** — the version is replaced by the **New** button aligned right on the
  brand row (same dropdown).
- **Older releases are kept** — the release workflow no longer deletes previous GitHub
  Releases automatically; releases are only removed when the maintainer explicitly asks.

## [0.9.0] - 2026-12-31

### Added

- **Restart any backend** — every server row in Settings → Backend (local and remote) has a
  **Restart** button backed by `POST /api/system/restart`; the backend respawns itself on the
  same host/port, the GUI waits for the health down→up cycle, then reloads (active server) or
  refreshes its status (other servers).
- **Whole-app desktop updates** — one installer per platform on the Releases page
  (`Salfa-Setup-<v>.exe`, `Salfa-<v>-arm64.dmg`, `Salfa-<v>-x86_64.AppImage`). The Electron
  shell downloads it from GitHub over HTTPS, verifies `SHA256SUMS.txt`, streams a real
  progress bar, installs and relaunches automatically; the Update page now shows only the
  current version, last-checked time, **Check for updates** and **Update**.

### Fixed

- **Windows terminal frozen on PowerShell** — Windows task terminals now use a real ConPTY
  pseudo-console via `pywinpty` (bundled in the binary) instead of a pipe shell, restoring
  prompt, PSReadLine editing, colours and Enter handling.
- **Frameless window on Windows and macOS** — `titleBarStyle: "hidden"` / no title-bar
  overlay on Windows/Linux and `setWindowButtonVisibility(false)` on macOS remove the native
  title bar and traffic lights; only the custom dark title strip with close/minimize/maximize
  remains.
- **PR titles for every host** — Bitbucket `/pull-requests/123`, Gitea `/pulls/123`,
  GitLab `/merge_requests/123` and Azure `/pullrequest/123` now infer `#123` (previously the
  domain name); existing wrongly titled PR links are repaired on startup.
- **Cleaner new-task empty state** — the task chat shows only the `@` reference hint, and the
  composer placeholder is `Type @ to reference a file or function…`.

### Changed

- **Releases are one download per platform** — standalone CLI binaries, `.deb`, `.zip`,
  wheel/sdist and install scripts are no longer attached to GitHub Releases; the update page
  dropped its settings card (config keys stay in `config.yaml`).
- **Lower idle backend memory** — provider clients (httpx), web access and the pricing
  catalogue are imported lazily so an idle backend stays lean at startup.
- **Cleanup** — removed obsolete update-page CSS and the unused `inline-ok` style, and
  deduplicated the SSE test helper into `conftest.py`.

## [0.8.0] - 2026-12-31

### Added

- **Subagents** — a new `subagent` tool lets the main agent delegate self-contained work to a
  fresh, isolated child conversation (no parent history; `description` / `prompt` / optional
  `context` only) that returns a single result (capped at 16 000 chars), keeping the main
  context lean. Several `subagent` calls in one step run concurrently via `asyncio.gather`;
  `Settings → Subagents` has **Enable subagents** (default on) and **Max parallel subagents**
  (default **3**, range **1–10**); calls over the limit return a clear `limit_reached` error.
  New tasks have an **Enable subagents** checkbox (checked by default, disabled while the
  global switch is off); the task flag is persisted as `tasks.subagents_enabled`. Subagents
  share the task's agent profile, workspace, provider/model and approval policy (child
  writes/shell approvals raise cards on the parent task), cannot ask the user, edit memory, own the
  workflow plan or spawn further subagents, and their token usage/cost is recorded under the
  **Subagents** purpose on the task without disturbing the parent's context meter.
- **Sidebar agent name** — task rows now show the agent used for the task next to the
  relative time (quick chats keep time + PR count only).
- **Notes tab** — per-task list of free-form notes (`tasks.notes`): add with **Add note** or
  `Ctrl/Cmd+Enter`, edit inline, delete, count badge on the tab; notes are stored with the
  task (`POST/PATCH/DELETE /api/tasks/{tid}/notes…`) and are never sent to the model.
- **PR titles inferred from URLs** — the PR dialog no longer asks for a label; `/pull/123`
  links are titled `#123` (also `/merge_requests/123`), and the backend ignores any label sent
  by older clients.
- **Self-update restart fixes** — respawned servers get a clean environment (PyInstaller
  `_PYI_*`/`_MEIPASS2` runtime variables and old extraction paths stripped; this was killing
  the replacement on Windows so the UI timed out) and wait for the old port to stop listening
  before binding; shutdown before exit is bounded to 5 s. The Update card applies directly
  without a confirmation dialog and shows a compact progress bar (`Updating…` → `Restarting…`
  → done/error).
- **Frameless desktop chrome on every platform** — `frame: false` for macOS as well as
  Windows/Linux; the app draws its own minimize / maximize / close buttons everywhere (no OS
  title bar, icon or frame).

### Security

- **Security audit hardening** — uploaded/workspace files that can execute script (HTML, SVG,
  JS, PDFs) are never served inline on the app origin: only sniffed raster images
  (`png/jpeg/gif/webp/bmp`) keep inline previews, everything else is a download with
  `Content-Security-Policy: default-src 'none'; sandbox`; extension-only image claims are
  rejected; Office attachment extraction caps decompressed XML (zip-bomb guard); generated
  images are size-checked before reading.
- Child processes (custom tools, MCP stdio servers, git for skills/review/changes/branches,
  updater, web worker, terminal) inherit a cleaned environment without `SALFA_TOKEN` or
  `SALFA_*_API_KEY/TOKEN/SECRET/PASSWORD`; the agent shell only gets its task token. `.env`
  values escape newlines/CR/tabs (no `.env` line injection) and round-trip quotes/backslashes.
- `web_extract` re-validates the connected peer IP after DNS resolution (DNS-rebinding
  defence) and caps HTML nesting depth; the terminal WebSocket caps input frame/payload size
  and ignores malformed resize frames; update branch/remote names and wheel asset names are
  validated; macOS release workflow tag input is passed via env (no shell injection).
- Workspace and attachment reads are bounded (no full-file slurp for huge files or previews);
  attachment paths are resolved inside the attachments directory.

### Changed

- **Cleanup + performance sweep** — removed dead database/review helpers and unused
  constants, deduplicated tool-call normalisation (`util.normalize_tool_calls`) and
  OpenAI-compatible request headers (`providers.base.openai_headers`), and added SQLite
  indexes for task ordering, usage statistics, pending approvals/questions and learnings so
  large histories stay snappy.
- **Settings cleanup** — About shows only the version card (four facts; removed the tagline
  and the *What makes it fast* block); Models & auxiliary dropped the
  *Why route auxiliary work separately?* card; Backend keeps only the Servers card — **Add
  backend** opens a modal (Escape closes without saving), existing servers can be **Modify**ed
  (prefilled modal, reconnects when default); removed the bind-address and *This connection* /
  *Disconnect* cards.

## [0.7.0] - 2026-12-30

### Added

- **Attachments on every message** — the composer paperclip opens a menu with **Insert image**
  (picker filtered to `image/*`) and **Insert file** (any file); paste and drag-and-drop also
  work (8 files, 25 MB each, 40 MB per message). Images become native multimodal content
  parts (OpenAI-compatible `image_url` data URLs, Anthropic base64 `image`, Responses
  `input_image`; newest 3 replayed); text/PDF/Office files are extracted into an
  `<attachments>` block, other binaries get a path note. New `attachments` table,
  `POST/DELETE /api/tasks/{id}/attachments`, authenticated inline `GET /api/attachments/{id}`,
  per-task storage under `<home>/attachments/<task>/` (0600), cleanup on conversation delete.
  Attachments work in quick chats and tasks, including queued/steered messages.
- **Inline images from the agent** — the operating rules teach `MEDIA:/absolute/path.png`;
  the runtime also harvests `MEDIA:` lines, local Markdown image links and tool-result
  `image_path`/`screenshot_path` values, copies them into attachment storage and records
  `meta.images`; the chat renders them under the answer or tool card and hides the raw
  `MEDIA:` lines.
- **Task terminal** — a collapsible right-side **Terminal** bar in every task opens a real
  **xterm.js** terminal wired to a PTY shell started in the task's main working directory.
  The cursor lives inside the terminal: type directly, use **Tab** completion, arrows,
  Ctrl+C, colours, interactive programs and resizing. Collapsing keeps the shell session
  alive; the header offers Clear, Restart and Collapse.
- **Files context menu** — right-click a file in the Files tree to **Rename…**, **Duplicate**,
  **Copy path**, **Copy contents** or **Delete** (with confirmation). Open tabs, unsaved
  drafts and the active file follow renames; deleting closes the tab. Backed by authenticated
  workspace-contained `file/rename`, `file/duplicate` and `DELETE /file` endpoints.
- **Inline image previews in Files** — image files render inline in the viewer (served via
  the authenticated raw-file route) instead of a binary placeholder.
- **Workflow sub-tabs** — the Workflow tab is split into **Execution plan**, **Planned vs
  executed** and **Timeline**, with a progress bar and an *Ask agent to create plan* empty
  state.
- **Prompt copy button** — every user prompt bubble has a copy icon that copies the clean
  prompt text (attachments/reference blocks excluded).
- **New folder in the folder picker** — the *Browse…* picker can create a directory inline
  and open it immediately, ready to be selected.
- **Sidebar / Home refresh** — one **New** dropdown with **New task** and **New quick chat**;
  task rows show only the status icon, relative time and PR count (no agent, model or status
  text); the phone home screen mirrors the same clean list.
- **Frameless desktop window** — macOS keeps the inset traffic lights (`hiddenInset`);
  Windows/Linux use a frameless window with custom minimize/maximize/close buttons in the
  app title bar via a sandboxed preload IPC bridge.
- **One live thinking section** — streaming thinking appears once and folds into the current
  turn section as rounds complete, instead of rendering separate stacked thinking blocks.

### Changed

- **Quick chats and tasks only** — the intermediate complex-chat mode and **Settings → Chats**
  are removed; quick chats are workspace-less conversations restricted to the web tools
  (`web_search` / `web_extract`). Existing rows with the legacy `kind="chat"` migrate to
  quick chats on startup and the obsolete `config.chat` section is dropped on load.
- **Workflow planning is mandatory first** — the prompt requires `workflow_plan` before
  other actions on regular tasks; the verify nudge no longer loops on files that do not need
  a test run; cache-rate tooltips and copy explain the session ceiling versus last-turn rate.
- **Faster task view load** — xterm.js and its CSS are loaded only when the terminal is first
  opened; opening a task no longer downloads the ~330 kB terminal bundle (TaskView chunk
  shrinks from ~768 kB to ~437 kB raw, ~218 kB to ~134 kB gzipped).
- **Documentation** — README, user guide and architecture docs updated for the new terminal,
  file actions, attachments, desktop window, workflow tabs and two-mode model.

### Fixed

- **Deleting a task could leave the screen dimmed** — deleting now applies the same local
  state removal as the WebSocket event right after the API succeeds and always closes the
  confirmation dialog, so a missed event cannot leave a stuck modal/overlay.
- **Sidebar server chip stuck on “Reconnecting…” after switching servers** — `connectWs`
  detaches the old socket handlers and ignores late events; the chip shows **Live** when the
  WebSocket is open, **Connected** when REST is reachable but the socket is connecting, and
  **Reconnecting…** only when REST is unreachable.
- **E2E server ignores inherited `PYTHONPATH`** — `e2e/start-server.sh` unsets it so the
  backend always uses the project venv's dependencies.

## [0.6.0] - 2026-12-30

### Added

- **Settings → Statistics** — period selector (7/30/90/365 days or all time), KPI cards (total
  tokens, cache hit rate, cost, calls + average latency, tasks created, token/cost per task),
  stacked daily token chart (cached input / uncached input / output), breakdowns by model and
  purpose, task lifecycle/status/learning summary and clickable top tasks. Backed by
  `GET /api/stats?days=…` aggregated from `usage_log` and tasks.
- **Task lifecycle states** — Active / Done / Abandoned via a header state pill
  (`PATCH /api/tasks/{id}` `lifecycle`), shown in the sidebar with distinct icons, colours,
  tags and classes (green check for Done, red X / dimmed strikethrough for Abandoned, plus
  Running/Waiting/Error status indicators). Persisted in `tasks.lifecycle`.
- **PR links per task** — header PRs button opens a dialog listing pull requests per workspace
  folder (primary or extra folders); add a URL + optional title, remove links, click to open.
  Stored in `tasks.prs`, validated http/https URLs, shown as a sidebar badge and count.
- **Workspace branch dropdown** — new `branches` status-bar segment for regular tasks lists
  every opened workspace folder with repo name, current git branch, detached/dirty state,
  remote and GitHub branch link; refresh button; 4 s cached `GET /api/tasks/{id}/branches`.
  Added to existing configs once via the `branches-status-segment` migration.
- **Live task workflow plan** — replaced the old global stage-graph workflow store with a
  per-task plan the agent creates with `workflow_plan(goal, steps)` and updates with
  `workflow_update(step_id, status, note, add_steps, insert_after)`. Steps auto-advance, have
  origins `planned` / `added`, statuses `pending/in_progress/done/skipped/blocked`, notes,
  timestamps and a history timeline; per-message `<workflow-status>` block keeps the model
  current without rebuilding the prompt epoch. WorkflowTab is now a read-only live diagram
  with progress bar, planned-vs-added breakdown and timeline; updates arrive via
  `task.updated` / `workflow.updated`.
- **Mock provider directives** for workflow tests: `mock:wfplan`, `mock:wfupdate`, `mock:wfadd`.

### Changed

- **Learning is manual-only** — removed the background reflection scheduler
  (`schedule_reflection` / `_reflections`) and the `learning.trigger` setting; reflection runs
  only via **Learn now** / `salfa learn`. `learning.mode` (`auto` / `suggest` / `off`) still
  controls whether a manual run applies or queues proposals. Configs with `trigger` are
  migrated by `learning-manual-only`.
- **Status bar defaults** now include `branches` after `status`; the old `backend` segment
  remains removed by migration.

### Removed

- Old workflow architecture: `salfa/workflows.py` (`WorkflowStore`, builtin stages/workflows,
  topological plan text), `/api/workflows*` endpoints, `workflow_complete` tool, task
  `workflow_id` / `workflow_state` fields on new tasks, `workflows.updated` events, the
  WorkflowTab canvas/stage/node editor and its CSS. Existing `workflows.json` files and legacy
  database columns are ignored.

## [0.4.0] - 2026-12-29

### Added

- **One-click GitHub Copilot onboarding** — in **Settings → Providers → Add provider →
  GitHub Copilot**, **Connect GitHub account** now works immediately on the new provider:
  it saves the provider automatically, starts the device flow, switches the panel to
  **Connected as …** the moment GitHub confirms (no reopen/remount and no manual
  status refresh needed), then automatically discovers your subscription's model catalog
  and imports every model in one step. Polling survives transient errors; the GitHub user
  lookup is cached per token. (No more add → save → reopen → authenticate → discover →
  save loop.)
- **Full GitHub Copilot model catalog + multi-endpoint routing** — Copilot model discovery
  now requests the catalog with `X-GitHub-Api-Version: 2026-08-01` and the Copilot CLI
  identity (`copilot-developer-cli`), falling back to the VS Code identity if rejected,
  and no longer drops models whose `supported_endpoints` lack `/chat/completions`. Newer
  GPT/Astra Responses-only models and Claude Messages models are discovered with their
  limits; each model stores its endpoint family (`ModelSpec.api`: `chat` / `responses` /
  `messages`). `CopilotClient` routes requests to Chat Completions, a new
  `providers/responses.py` OpenAI Responses streaming client (`/responses`, stateless
  `store: false`, instructions/tools/reasoning effort, text + reasoning summary + function
  call events, cached/reasoning usage), or the Anthropic Messages client with Copilot auth.
  Legacy/manual GPT-5+-like specs still work via chat-first with a Responses fallback.
- **Background task baseline + change/file/Review performance** — `POST /api/tasks` now
  returns immediately and builds the git/snapshot baseline in a background thread (large
  two-folder tasks used to block ~10 s on Windows); the Changes tab shows *Preparing change
  tracking…* while pending. Snapshot diffs skip reading unchanged files via `size` +
  `mtime_ns` + `ctime_ns` manifest metadata, the raw change diff is cached per task
  (invalidated on Salfa edits; Files listings reuse the cached changed-path set;
  `?refresh=1`/Refresh forces a rescan), `git_root` is cached, and review status/diff
  results are cached (6 s). Review git probes run concurrently in one process-spawn wave
  instead of sequentially, and blocking filesystem/git API work runs in worker threads so
  the server event loop stops stalling other requests.

### Changed

- **Task tab loading** — lazy tab chunks (Files, Changes, Review, Workflow, Debug) are
  preloaded on hover/focus and in the background once a task is open, so switching tabs on
  Windows no longer waits on dynamic-import/code-split latency. Changes and Review Refresh
  buttons now force a fresh backend scan.

### Security

- **Local API hardening (DNS rebinding, CORS, headers)**: the local token is now injected into
  `index.html` only when the TCP peer **and** the `Host` header are both loopback, closing the
  DNS-rebinding path where a malicious site resolved to 127.0.0.1 received the token. The
  injected script uses a per-response CSP nonce; every response carries `X-Content-Type-Options:
  nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy` and a
  restrictive CSP. CORS is limited to loopback origins (Vite/localhost; optional exact
  `SALFA_CORS_ORIGINS`, never `*`) with a limited method/header set.
- **Token transport**: REST accepts the token only via `x-salfa-token` or `Authorization:
  Bearer` (query-string tokens rejected); the browser WebSocket authenticates with
  `Sec-WebSocket-Protocol: salfa, <token>` so the token stays out of URLs/logs (query/header
  kept for non-browser clients), and WebSocket `Origin` headers are validated against the Host
  (loopback requires loopback origin). Desktop logs no longer receive the token banner when
  `SALFA_DESKTOP=1` (or `SALFA_HIDE_TOKEN=1`).
- **Fail-closed updates and installers**: self-update and `install.sh`/`install.ps1` previously
  skipped verification when `SHA256SUMS.txt` was missing, unreachable or lacked the asset. They
  now refuse to install unless an expected SHA-256 matches (constant-time compare), with the
  GitHub API asset `digest` accepted as a self-update fallback; downloads are capped at 512 MB
  and the update repository slug is validated.
- **Skill installation**: zip imports reject path traversal, symlinks, encrypted entries and
  oversized archives (1000 entries / 50 MB expanded) and extract with an explicit byte cap;
  folder/tree imports ignore and re-check symlinks (no more local file reads through a
  symlinked reference) and cap skill size; git imports accept only remote `http(s)://`,
  `ssh://`, `git://` and `git@host:repo` URLs (option injection, `ext::`/`file::` helpers and
  local paths rejected) and clone with protocol helpers disabled and prompts disabled.
- **Approval bypasses**: “Always allow” shell rules are now exact-command matches
  (`exact: true`), and hand-written shell prefix rules no longer match commands that append
  shell control/expansion operators (`;`, `&&`, `|`, redirections, `$()`, backticks, newlines).
  MCP server `readOnlyHint` annotations are ignored for approval (MCP tools always ask in Auto
  mode, including through the CLI bridge). The settings UI preserves and displays the exact flag.
- **Path and symlink safety**: agent and custom-tool stores validate ids/names and refuse
  traversal when reading/saving/deleting; `grep`/`glob` and change snapshots skip symlinked
  files/dirs that could point outside the workspace (a symlink can no longer copy a local file
  into the snapshot store or leak it through diffs).
- **Secret scoping and permissions**: `.env` secrets are resolved on demand instead of being
  copied into `os.environ`, and custom tools/MCP stdio servers no longer inherit
  `SALFA_TOKEN`; the Salfa home and subdirectories are `0700` on POSIX and `.env`, `token` and
  `state.db` are `0600`. `.env` is also re-chmodded on load.
- **Desktop shell**: navigation and `window.open` use exact URL-origin checks (instead of
  `startsWith`, which accepted `http://127.0.0.1:<port>@evil.example`), redirects are guarded,
  `shell.openExternal` allows only `http`/`https`/`mailto`, `webviewTag`/insecure content are
  disabled, all permissions except clipboard writes are denied, and log files are `0600` in a
  `0700` directory.
- **CI/CD**: `ci.yml` and `release.yml` use top-level `permissions: contents: read`,
  `persist-credentials: false` on every checkout, and grant `contents: write` only to the
  publishing `release` job.
- **Dependency audit**: `npm audit --omit=dev` for the frontend/desktop is clean, `npm audit`
  for the frontend is clean, and `pip-audit` on the backend environment reports no known
  vulnerabilities. `desktop/` still carries dev-only `electron-builder` tool-chain advisories
  (`tar` added to the lockfile by `npm audit fix`); they are not shipped in the app and require
  an upstream electron-builder release.

- **macOS artifacts moved to a separate, non-blocking workflow** — GitHub's hosted arm64
  runners can queue for 15+ minutes and then fail with `The job was not acquired by Runner of
  type hosted`, which used to hold back the whole release. The macOS CLI binary + desktop app
  are now built by `.github/workflows/release-macos.yml` on tag pushes (or manually via
  `workflow_dispatch` with a tag). It waits for the main Release workflow to publish and then
  attaches `salfa-macos-arm64`, the `.dmg`/`.zip` and a refreshed `SHA256SUMS.txt` to the same
  release. The Linux/Windows release finishes in ~5 minutes even when the macOS runner queue
  stalls; re-running the Release macOS workflow later attaches the assets.

### Fixed

- **Windows/work-PC TLS error when adding or testing providers** (`Could not reach Command
  Code: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer
  certificate (_ssl.c:1006)`) — Salfa's httpx clients defaulted to certifi's fixed public-CA
  bundle, so corporate root CAs installed in the Windows/macOS certificate store (TLS-inspecting
  proxies on work machines) were rejected. All outbound HTTP clients (OpenAI-compatible,
  Anthropic, Copilot, model discovery, update checks/downloads, web extraction/SearXNG, pricing
  refresh, CLI bridge) now use `salfa.tls.httpx_verify()`: the OS trust store via `truststore`
  by default, an optional extra CA PEM via `SALFA_CA_BUNDLE` / `SSL_CERT_FILE` /
  `REQUESTS_CA_BUNDLE`, and an explicit `SALFA_INSECURE_TLS=1` last resort. Certificate
  verification errors now include an actionable hint, `packaging/salfa.spec` bundles
  truststore's platform backends in the frozen binaries, and `tests/test_tls.py` guards that
  every `httpx` call passes `verify=` (including a real private-CA HTTPS handshake test).
  **Note:** existing 0.3.0 installs need the next release (or a source run) to get the fix.

## [0.3.0] - 2026-12-29

### Added

- **Multiple servers (local + remote backends)** — Settings → Backend now has a *Servers* list
  with the local server always present; adding a remote server (name, URL, token) verifies it
  immediately and stores it in localStorage with live online/offline status and version. The
  status bar (server dropdown with every server + status dots) and the sidebar `Live · <name>`
  chip show the active/default server and switch it; `switchServer` reconnects the WebSocket and
  reloads tasks/settings from the chosen backend. The **New task** dialog has a **Server** field:
  picking another server loads its agents, providers/models, recent folders and the *Browse…*
  directory picker from that machine, and creating the task switches the default server and
  opens it. **Quick chats** always use the local server (no picker) — starting one while a
  remote server is default creates it locally and switches back. `api.ts` gained an `apiFor()`
  client factory bound to arbitrary `{baseUrl, token}` targets.

### Changed

- **Lighter task payloads** — `system_prompt`, `tools_hash`, `baseline`, `last_reflection_seq` and
  `learned_writes` are server-only columns now: they stay in SQLite for the agent loop but are
  stripped from task API responses and from WebSocket/persisted task events
  (`runtime.public_task`), and `GET /api/tasks` uses a slim SQL projection. Previously every
  `task.updated` event and task list response carried the whole frozen system prompt (tens of
  KB). API consumers that read `system_prompt` from a task response should read it from the
  database/runtime instead; the GUI only uses the remaining fields.
- **Faster, leaner backend** — the official MCP SDK is imported lazily inside `MCPManager`
  instead of at module import (it pulled ~450 ms and ~20 MB RSS of protocol models even with no
  MCP servers configured). Measured on Linux: `import salfa.server.app` 846 → 390 ms,
  `salfa serve` ready 0.91 → 0.48 s (‑47%), idle RSS 90 → 60 MB (‑33%). Finished worker
  sessions are evicted from `Runtime.sessions`, snapshot change tracking reads/hashes each file
  once, and `/api/tasks` no longer copies its result list. A regression test asserts the MCP
  SDK is not imported at startup.
- **Faster initial UI load** — `TaskView` (chat transcript, markdown + highlight.js, composer,
  model/effort pickers) is now lazy-loaded, and CodeMirror language grammars are fetched on
  demand per file extension (`loadLanguageFor` + a `Compartment` in `CodeView`). The initial
  shell bundle drops from 705 KB to 303 KB raw (217 → 95 KB gzip); the Files tab chunk drops
  from 937 KB to 363 KB raw (327 → 118 KB gzip), with only the opened file's grammar chunk
  loaded. The landing/home screen no longer downloads the markdown/highlight stack.
- **Streaming no longer re-renders the whole chat** — live stream text moved out of the task
  detail store into a dedicated `useLiveStore`; `LiveSlot`/`LiveMessage` subscribes per task
  and only that slot re-renders on 20 ms token flushes, instead of TaskView + ChatTab + the
  whole transcript (~50×/s). Markdown plugin/component constants are hoisted so memoised
  blocks stay stable. The client keeps at most 6 task transcripts/changes in memory (active +
  5 most recently opened), and live buffers/debounce timers are cleared on disconnect, server
  switch and run completion.
- **Duplicate code consolidated** — shared `util.parse_frontmatter` (agents + skills), shared
  `providers.base.collect_completion` (OpenAI-compatible, Anthropic, mock and Copilot
  non-streaming calls), shared release checksum/step/failure helpers in `update.py`, shared
  page navigation (`lib/nav.ts`) and settings web draft helper.

### Fixed

- **Changes tab shows the entire file on every server** — when a connected backend doesn't send
  `content` in its `/changes` payload (older Salfa versions), the GUI now fetches the current
  file text through the Files API and renders it with the hunks inline; previously only the
  hunks/sections were visible there.
- **Connection chip / status bar no longer always says “Local”** — both show the active
  server's name (e.g. `Live · Remote Box`) and the status bar exposes a server dropdown listing
  all configured servers.

## [0.2.0] - 2026-12-29

### Added

- **Desktop app (Electron)** — `desktop/` wraps the bundled standalone binary in a native
  window: Windows NSIS installer (`Salfa-Setup-<version>.exe`, Start menu + desktop shortcut),
  macOS arm64 `.dmg`/`.zip`, Linux `.deb` and `.AppImage`. `main.js` starts the backend on a
  free local port, waits for `/api/health`, opens the web UI with the local token injected and
  stops the backend process tree on exit. The CLI (`salfa serve`) and browser UI are unchanged
  and share `~/.salfa`. App icon (`.png`/`.ico`/`.icns`), `scripts/build-desktop.sh`,
  `scripts/smoke-desktop.mjs` (Xvfb + Playwright `_electron` smoke run in CI), Electron
  packaging + smoke jobs in `release.yml`/`ci.yml`; `bump_version.py` now also syncs the
  desktop package metadata.
- **Release-based self-update for every install** — Settings → Update is always connected to
  the GitHub repository (`update.repository`, default `fm94/Salfa`). Standalone binaries check
  `/releases/latest`, download the platform asset, verify `SHA256SUMS.txt`, replace the running
  executable (staging file beside the exe, Windows rename-swap fallback) and restart via
  `SALFA_RESTART_DELAY`; wheel installs pip-upgrade the release wheel; the desktop app installs
  the update and asks for an app restart. The Update page shows the repository, version and
  latest-release badges, release notes and platform asset, and auto-checks on open.
- **`install.cmd`** — ExecutionPolicy-Bypass wrapper for the Windows installer added to the
  release assets; `install.ps1` documents the bypass command and forces TLS 1.2 on Windows
  PowerShell 5.1.

### Changed

- **Changes tab redesigned** — like the Files tab, a changed-file list sits on the left (status,
  `+/-` counts, pending-hunk badge) and selecting a file shows the **whole current file** on the
  right with every pending hunk embedded inline (VS Code style, sticky hunk headers with
  explicit **Accept hunk / Reject hunk** buttons) plus per-file *Accept file* / *Reject file* in
  the header. The backend now returns the current file text (`content`, capped at 600 KB, only
  when requested via `include_content=True`) alongside the hunks.
- **README trimmed** to a short overview with screenshots, per-platform install (desktop app,
  CLI one-liner, Python wheel, source), development commands and links; the detailed feature,
  settings, self-update, data-layout and troubleshooting material moved into the user guide and
  architecture docs.
- **macOS signing** — the CLI binary is ad-hoc signed (`codesign --force --sign -`) after
  PyInstaller and the desktop app uses `mac.identity: "-"` with `hardenedRuntime: false`; the
  release workflow verifies the signature of the zipped `Salfa.app`. Builds no longer fail with
  “app is damaged” on Apple Silicon; Gatekeeper still asks once for browser downloads (cleared by
  `install.sh`, `xattr -dr com.apple.quarantine /Applications/Salfa.app`, or System Settings →
  Privacy & Security → *Open Anyway*). Notarization steps for an Apple Developer ID are documented
  in `docs/RELEASING.md`.

### Fixed

- Settings → Update on Windows binaries no longer shows “not a git checkout” — it reports the
  connected repository and installs new releases.
- PowerShell refusing a downloaded `install.ps1` (“not digitally signed” / scripts disabled):
  use `install.cmd`, `irm … | iex`, or `powershell -ExecutionPolicy Bypass -File .\install.ps1`.

## [0.1.0] - 2026-12-28

First public release.

### Added

- **Cache-first agent framework** with a from-scratch agent loop: frozen prompt epoch
  (system prompt + tool schemas reused byte-for-byte), append-only history, structured
  checkpoint compaction, parallel read-only tool batches, repeated-call guardrail, verify
  nudge, graceful step-budget wrap-up, structured-output repair, head+tail output spill.
- **Tools**: `shell`, `read_file`, `write_file`, `edit_file`, `grep`, `glob`, `ask_user`,
  `memory`, `skill_view`, `web_search`, `web_extract`; custom YAML tools and MCP servers via
  the `salfa tool` CLI bridge; multi-root workspace folders reachable from every file tool.
- **Web GUI** (React 19 + Vite): chat with one collapsible thinking section per turn, live
  streaming, approvals, steering/queueing, quick chats; Files tab (CodeMirror editor, search,
  quick open), Changes tab (per-hunk accept/reject), Review tab (branches/stashes/history),
  Workflow editor, Debug capture, Agents/Tools/MCP/Skills/Memory/Settings pages, phone-ready
  layout.
- **Providers**: OpenAI-compatible endpoints, Anthropic, GitHub Copilot (device-flow sign-in),
  mock; reasoning-effort switching mid-chat; zero-data-retention header for CommandCode;
  per-purpose models for title/compaction/reflection; session cost tracking (provider-reported
  → model pricing → models.dev catalog).
- **Agents, workflows, memory, skills & learning**: agent profiles, stage-graph workflows,
  Hermes-compatible `MEMORY.md`/`USER.md`, `SKILL.md` skills (built-in pack + install from
  git/zip/folder), background reflection with auto/suggest/off modes and undo.
- **Persistence & self-update**: SQLite + YAML/Markdown under `~/.salfa`, token auth, remote
  GUI access, git-checkout self-update.
- **Distribution**: standalone binaries for Linux x86_64, macOS arm64 (Apple Silicon) and
  Windows x86_64; Python wheel + sdist bundling the web UI (works on Intel macOS, Linux arm64
  and any Python ≥ 3.11 platform); one-line installers
  (`install.sh` / `install.ps1`); GitHub Actions CI and release workflows.

[Unreleased]: https://github.com/fm94/Salfa/compare/v0.12.0...HEAD
[0.12.0]: https://github.com/fm94/Salfa/releases/tag/v0.12.0
[0.11.0]: https://github.com/fm94/Salfa/releases/tag/v0.11.0
[0.10.0]: https://github.com/fm94/Salfa/releases/tag/v0.10.0
[0.9.0]: https://github.com/fm94/Salfa/releases/tag/v0.9.0
[0.8.0]: https://github.com/fm94/Salfa/releases/tag/v0.8.0
[0.7.0]: https://github.com/fm94/Salfa/releases/tag/v0.7.0
[0.6.0]: https://github.com/fm94/Salfa/releases/tag/v0.6.0
[0.4.0]: https://github.com/fm94/Salfa/releases/tag/v0.4.0
[0.3.0]: https://github.com/fm94/Salfa/releases/tag/v0.3.0
[0.2.0]: https://github.com/fm94/Salfa/releases/tag/v0.2.0
[0.1.0]: https://github.com/fm94/Salfa/releases/tag/v0.1.0
