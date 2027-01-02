# 13. Development guide

## 1. Repository layout

```
/                     README.md, CHANGELOG.md, AGENTS.md, .gitignore, docs/ (incl. RELEASING.md)
├── scripts/          install.sh / run.sh (Linux, macOS), install.ps1 / run.ps1 (Windows),
│                     build-release.sh (wheel/sdist/binary), build-desktop.sh, smoke-desktop.mjs,
│                     bump_version.py
├── packaging/        PyInstaller entry.py + salfa.spec (standalone binaries)
├── desktop/          Electron shell (main.js) + electron-builder config + build/ icons;
│                     bundles the standalone binary as an extraResource (resources/bin)
├── .github/workflows/  ci.yml (tests + Linux desktop build check), release.yml (tag v* → assets → GitHub Release)
├── backend/          pyproject.toml (dynamic version from salfa.__version__), .venv/, salfa/, tests/
├── frontend/         package.json, vite.config.ts, tsconfig*.json, index.html, src/, dist/ (build output)
├── e2e/              package.json, playwright.config.ts, start-server.sh, tests/app.spec.ts
└── docs/             README.md, RELEASING.md, user/, architecture/
```

Backend package layout: `salfa/{cli,cli_boot,config,paths,db,runtime,attachments,tool_sets,events,approval,auxiliary,agents,workflow,branches,client_servers,changes,review,update,presets,web,web_worker,util}.py`,
`salfa/agent/{prompt,context,compact,learning,refs,think}.py`,
`salfa/providers/{base,openai_compat,anthropic,copilot,mock,registry}.py`,
`salfa/tools/{schemas,executor,custom}.py`, `salfa/server/{app,api}.py`,
`salfa/skills/{store,assist}.py`, `salfa/memory/store.py`, `salfa/mcp/manager.py`,
`salfa/builtin_skills/`.

Code style: type hints everywhere, `from __future__ import annotations`, small functions,
docstrings on modules that explain *why*, no comments that restate the code. Lint config lives
in `backend/pyproject.toml` (`[tool.ruff]`: `E4,E7,E9,F,B`, ignore `B008`, line-length 200) —
`ruff check backend` must stay clean.

## 2. Testing

### Backend (`pytest`)

```sh
cd backend
env -u PYTHONPATH .venv/bin/python -m pytest tests -q          # 339 tests, ~37 s
env -u PYTHONPATH .venv/bin/python -m pytest tests/test_api.py -q -k "task"   # subsets
```

(`env -u PYTHONPATH` avoids the global PYTHONPATH leaking another checkout; the venv has
`pytest`, `pytest-asyncio` from `pip install -e "backend[dev]"`.)

`tests/conftest.py` fixtures & helpers:

| Helper | What it gives you |
| --- | --- |
| `home(tmp_path, monkeypatch)` | a fresh `SALFA_HOME` (monkeypatches `SALFA_HOME`) |
| `repo(tmp_path)` | a tiny git fixture repo (`README.md`, `src/math.js` with `add`, a commit) |
| `build_runtime(home, extra=…, with_mock=True)` | a real `Runtime` with a `mock` provider (model `mock`) and optional extra config (`{"agent": {...}}`) |
| `mock_runtime(home)` | shorthand for the above with the mock provider |
| `wait_until(predicate)`, `wait_idle(rt, task_id)` | async polling helpers (defaults 6 s / 8 s) |
| `active_contents(rt, task_id, role)` | list of active message contents (assert what the model would see) |

Tests cover: config/settings & secrets, db, memory store (budgets/history), skills store,
diffutil, changes (accept/reject), review, providers (httpx `MockTransport`, error
classification, effort mapping, SSE parsing), agent loop (steering, queue, approvals,
questions, stop/resume, retries, compaction, `@refs`, workflows, quick chats,
attachments/multimodal wire parts, inline generated images, context toggles,
streaming/think splitter), API endpoints (FastAPI `TestClient`/httpx ASGI), MCP manager
(fake stdio/http server objects), update (scratch git repos), workspace tools (list/read/
write/search/symbols), learning (reflection parsing, apply/undo), cost (gateway `usage.cost`
and Copilot `copilot_usage` parsing, pricing estimates, models.dev catalog compaction/TTL —
the catalog fetch is mocked, no network). Provider tests never hit the
network — use `httpx.MockTransport` or a tiny fake SSE server.

Typical async test:

```python
@pytest.mark.asyncio
async def test_something(home, repo):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    await rt.send_message(task["id"], "mock:shell echo hi")
    task = await wait_idle(rt, task["id"])
    assert task["status"] == "idle"
```

Runtime quirks to remember in tests: `save_message` returns immediately (the worker runs in
the background — always `wait_idle`); approvals/questions need `rt.resolve_approval(…)` /
`rt.answer_question(…)` from the test or a background task; `rt.shutdown()` at the end is good
practice (`try/finally`) for tests that start workers.

### End-to-end (`Playwright`)

```sh
cd e2e
npx playwright test                  # 66 specs, ~2.8 min (serial, 1 worker)
npx playwright test -g "streaming"   # single spec by title
npx playwright show-trace test-results/…   # failure artifacts
```

`e2e/playwright.config.ts`: `testDir tests`, `fullyParallel: false`, `workers: 1`, baseURL
`http://127.0.0.1:8792`, viewport 1440×900, `webServer: bash start-server.sh` (fresh every
run). `start-server.sh`:

1. recreates `e2e/.home` (`SALFA_HOME`) with a `config.yaml` holding the **mock** provider and
   model, and `e2e/.repo` — a git fixture (branch `main` with commit “Initial commit” +
   “Add subtract helper”, branch `feature/calc` with `mul`, a stash, `.gitignore`).
2. `unset PYTHONPATH` (so an inherited Hermes/other venv on `PYTHONPATH` cannot shadow the
   project's dependencies), then starts `SALFA_HOME=e2e/.home backend/.venv/bin/python -m salfa serve --port 8792
   --no-open --home e2e/.home --log-level warning` (`exec`'d as the Playwright `webServer`
   command; its output is captured by Playwright, and `SALFA_NO_OPEN=1` prevents a browser
   window).

`tests/app.spec.ts` helpers: `boot(page)` (goto baseURL, wait for the token-injected app,
clear the previous `SALFA_HOME`'s active task if needed), `createTask(page, title)`,
`send(page, text)`. Specs are stateful (serial): later specs assume earlier ones created
tasks/skills/etc. Test hooks are `data-testid` attributes in the components (search
`data-testid` in `frontend/src`). Because the app's timers run at full speed in the headless
page, streaming specs sample `data-revealed`/`data-total` with `page.evaluate` intervals and
assert several distinct intermediate values.

## 3. Running during development

```sh
# backend with auto-reload (optional): uvicorn --reload on the app factory is not provided;
# restart `salfa serve` after backend changes (the e2e server restarts per run).
cd backend && .venv/bin/python -m salfa serve --port 8788 --no-open --log-level info

# frontend hot reload against the running backend (vite proxies /api and /ws → 127.0.0.1:8788)
cd frontend && npm run dev            # http://127.0.0.1:5173
npm run build                         # production build into frontend/dist (served by the backend)
npx tsc --noEmit                                  # type check (strict + noUnusedLocals/noUnusedParameters in tsconfig)
```

The backend serves `frontend/dist`; after `npm run build` a plain browser reload picks up the
new bundle (index.html is `no-store`, assets are immutable/hashed).

## 4. Where to change what — checklists

### Add a setting

1. `config.py`: add the field to the right `*Settings` model with a default.
2. Consume it where it belongs (runtime / prompt / provider / …); defaults must keep existing
   behaviour unchanged.
3. `frontend/src/lib/types.ts`: mirror the type; `SettingsPage.tsx` (or a sub-page): input
   bound to `settings…` → `api.patchSettings({section: {key: value}})`.
4. `docs/user/10-settings-reference.md` (+ relevant user guide) and this docs folder.
5. Backend test in `test_config.py`. For a capture hook see [14 §8](14-debugging.md#8-tests--extending)
   (e.g. adding `capture=` to a provider client).

### Add a builtin tool

See [05 §7](05-tools.md#7-adding-a-builtin-tool-checklist): schema (+ `BUILTIN_TOOL_NAMES`),
executor function + `execute_builtin` branch, approval classification & `build_preview`
branch, rules text if needed, tests, docs.

### Add a provider type

See [06 §9](06-providers.md#9-adding-a-provider-type-checklist).

### Add an event

1. `Runtime.emit(task_id, "my.event", payload, persist=False)` at the source.
2. `frontend/src/lib/store.ts` → `handleEvent` `case 'my.event'` (update details/tasks or bump
   a version counter).
3. Document it in [09 §4](09-server-api-realtime.md#event-types) and add an e2e/DOM check if
   it changes visible state.

### Add a page or tab

- Tab: add to `TabId` (`lib/types.ts`), render in `TaskView.tsx` (tab button + content
  switch), style in the matching stylesheet, account for quick chats (no extra tabs).
- Page: `PageId` type, sidebar nav entry, `pages/Pages.tsx` switch, a `XxxPage.tsx`, API
  calls through `lib/api.ts`.

### Change the system prompt

The prompt is the cache baseline: any change is an epoch change for *new* epochs. Edit
`agent/prompt.py` (`build_system_prompt` sections), keep determinism (no timestamps other than
the stamped `Date` line, no unstable ordering), update [03](03-prompt-and-context.md) and
`test_features_batch2.py` prompt assertions.

## 5. Non-negotiable invariants (the things that break silently)

1. **Epoch stability**: `task.system_prompt` and the tool list never change between bumps;
   per-request data goes into the new message tail, and per-request parameters (reasoning
   effort, approval mode, model limits) stay out of the prompt. (Tests: context/quick-chat/
   workflow tests assert prompt content; e2e status bar shows cache rate; the Debug tab shows
   the exact request for manual verification — see [14](14-debugging.md).)
2. **Append-only transcript**: promotion = new active row at the tail + delete shadow row;
   compaction = deactivate prefix + append summary row. Never reorder active rows.
3. **Secrets never leave the server**: `api_key` is write-only; never log `.env` values,
   never include keys in events/settings responses; `salfa` CLI passes tokens via env only.
4. **Provider errors are `ProviderError`** with the right `code`/`retryable`; the loop's retry
   and compaction logic keys on `context_length` and `retryable`.
5. **All state in `SALFA_HOME`** (no writes to the repo during normal operation; tests use
   temp homes).
6. **The mock provider stays deterministic and offline** (directives documented in
   [06 §6](06-providers.md#6-mock-provider-mockpy)); new backend and e2e tests rely on it.
7. **DB migrations are additive**: new columns via `ALTER TABLE` with defaults; never drop or
   rewrite existing columns silently.
8. **Docs are part of the change**: new user-visible behaviour updates the matching
   `docs/user/*.md`; new server/architecture pieces update `docs/architecture/*.md`; the README
   bullet/test counts stay current.

## 6. Known pitfalls (learned the hard way)

- **Mock provider branch order**: `[reflection]` / `[compaction]` / `[skill-creator]` system
  checks, then `purpose == "title"`, then `last.role == "tool"`, then the `mock:` directives as
  `elif`s on the last user message. A new directive placed *above* the tool-result check
  re-fires after its own tool result and loops until the step-budget wrap-up. Loop-test
  directives that must survive a synthetic nudge (`mock:always_shell`, `mock:always_read`,
  `mock:always_length`, `mock:always_empty`) are computed over *all* user messages in the
  transcript (`shell_dirs`, `always_length`, …) because the newest user message becomes the
  nudge text.
- **Mock provider compaction**: a `[compaction]` marker in the system prompt makes the mock
  return a valid template summary, so `compact_task` validation/retry paths are only exercised
  by monkeypatching `aux_complete` in `tests/test_compact_v2.py`.
- **Shell tests and approval**: in the `auto` mode used by the e2e server, every shell call
  needs an approval click (verified in the `mock:verifyflow` spec), and the shell's PATH is the
  server process env — use `python3 -m ...` instead of relying on the backend venv's pytest
  binary in tests.
- **Mock workflow directives**: `<workflow-status>` is stripped from the message tail before
  parsing `mock:wfplan` / `mock:wfupdate` / `mock:wfadd`; the e2e server's mock config uses
  `agent.verify_nudge: false` (other server) and test tasks start clean after `start-server.sh`.
- **WorkflowTab updates**: the tab reads `task.workflow` straight from the store; both
  `task.updated` and `workflow.updated` replace the full task, so there is no separate reload
  race or draft state anymore. Keep plans out of the prompt epoch (only static instructions
  belong there).
- **`message.completed` vs the 20 ms delta buffer**: the final message already contains the
  text — `clearPendingLive(tid)` on completion; the live→finished reveal hand-off relies on
  `meta.stream_id` being stored on assistant messages (runtime sets it) and on `revealRef`
  being cleared in `onDone`.
- **Smooth reveal timers**: `setInterval(16ms)` is throttled to ~1 Hz in occluded/background
  tabs — fine for the real UI, but browser QA of time-sensitive visuals must bring the tab to
  the front (`Page.bringToFront`); Playwright's headless page is foreground.
- **`@mentions`**: after accepting a file mention insert `@path` *without* a trailing space
  when the caret is at the end, otherwise typing `#` cannot chain `@path#symbol`.
- **Search/goto timing in FilesTab**: `CodeView` refs are null while `fileLoading` — gate
  `gotoLine` / search-focus effects on the file having finished loading.
- **FilesTab tabs vs the search panel**: clicking a search result (`openFileAt`) opens a tab
  but must keep the search panel open — never call `setPanel('tree')` inside `openTab`; only
  tree clicks and tab activation switch back to the tree. The active file's root lives in
  `detail.fileRoot` (use `activeRoot` for `api.file` / `writeFile`), while the local `root`
  state is what the tree shows.
- **Clarify the task header controls (skills, workflow toggle)** — `skills-pill` /
  `skills-menu` (`skill-option` rows) edits the per-chat `skills_enabled` selection and
  `workflow-toggle` / `workflow-toggle-state` edits `workflow_enabled` (off by default) via
  `PATCH /api/tasks/{tid}`; both rebuild the epoch server-side. Quick chats show only the
  Skills dropdown. The header carries no agent chip (agent name lives on sidebar task rows),
  no *Reload context* button (Compact + Learn remain), and the approval pill uses
  `border-radius: 999px` like the state/PR pills. When removing a header control, grep the
  copy (Settings/Memory/Agents help text + docs) for “Reload context” so nothing points at a
  removed button; the backend `POST /api/tasks/{tid}/reload-context` endpoint stays.
- **Clarify the shell layout (split full-width status bar)** — `.app` grid areas are
  `"sidebar main"` / `"status status"`. The status bar spans the full width; `.statusbar__side`
  is `flex: 0 0 var(--sidebar-w)` with `border-right` so the sidebar/main divider runs straight
  to the bottom edge, and holds the server switcher + task status pill (generic info);
  `.statusbar__main` holds the task-dependent segments (branches/model/context/…) and the
  version (`app-version`) last. e2e asserts sidebar-bottom == status-top, side.right ==
  sidebar.right, side.bottom == app.bottom, main.left == side.right, the server/status vs
  branch placement and the first-child order.
- **Brand wordmark font is bundled, not fetched** — `.brand__name` uses the `Salfa Script`
  @font-face (Great Vibes subset woff2 covering only `S,a,l,f`, 4.7 KB, SIL OFL license in
  `frontend/src/assets/fonts/`). Only the sidebar wordmark uses it; fallbacks are local
  script fonts (`Brush Script MT`, `Segoe Script`, `cursive`). e2e asserts the computed
  `fontFamily` and `document.fonts.check`.
- **Composer model/effort controls are flat text, not buttons** — `ModelPicker` and
  `EffortPicker` render `button.composer-textpick` (`--model` / `--effort`) with no border,
  radius, background or box-shadow, no chevron, one icon + label (`mock`; `default` / `off` /
  `low` / `high` / `max`, no `effort:` prefix). They still open the picker popovers via
  `data-testid="model-picker"` / `"effort-picker"`; e2e asserts computed border 0 /
  transparent background / no shadow / one svg and the exact labels.
- **Server restart lives in one store action** — `restartServer(id)` in `store.ts` performs
  POST `/api/system/restart`, waits for the down→up health cycle, reloads for the active
  server or calls `refreshServerStatuses()` for others, and toasts success/error. Both
  Settings → Backend and every row of the status-bar `server-menu` (`server-option` pick
  button + sibling `server-restart` icon, no nested buttons) call it. e2e mocks the remote
  restart/health routes and asserts both entry points.
- **Dictation is TinyASR WebAssembly in the renderer, model served by the backend** —
  its own Settings section (`settings-nav-dictation`, `DictationSection`), not part of Agent
  & compaction; `SettingsData.stt` is optional so older backends without `stt` show a
  restart hint, disable the switch and hide the composer mic instead of crashing.
  `backend/salfa/stt.py` pins revision `8fe38eb` (Apache-2.0): downloads `en.tzf.gz` + `silero_vad.onnx.gz`
  once to `<home>/stt/tinyasr/`, verifies SHA-256/size after gunzip, serves `/api/stt/status`
  (enabled/installed/downloading/bytes/error/download_mb), `/api/stt/install` (background) and
  `/api/stt/asset/{en.tzf|silero_vad.onnx}` (403 when `stt.enabled` is off, 404 unknown, 503
  download failure; `httpx_verify()` required by the TLS test). Frontend `lib/stt.ts` +
  `public/stt/tinyasr-worker.js` run the full-context `tinyasr_file_*` pass in a worker (single
  thread, relaxed-SIMD wasm when `WebAssembly.validate` accepts it, plain fallback) and
  `pcm-worklet.js` resamples the device-rate mic to 16 kHz mono. `Composer.tsx` mic first click
  starts capture + prewarms worker/model, second click stops and appends transcript to the
  draft; never auto-sends. `applySettingsPatch` and a Composer effect terminate the worker on
  `stt.enabled: false`. The mic needs a secure context: desktop app / localhost or HTTPS.
  Salfa keeps plain HTTP as the listener (localhost, LAN, tailnet IP) so the desktop app and
  agents keep working. `salfa/tailscale.py` detects the local Tailscale client
  (`tailscale status --json`); when bound to a non-loopback host and the tailnet has MagicDNS
  + HTTPS Certificates enabled for the node FQDN, it configures
  `tailscale serve --bg --yes --https=<443|8443|9443> http://127.0.0.1:<port>` (reusing an
  existing mapping for our target, skipping occupied ports) and returns the trusted
  `https://<host>.<tailnet>.ts.net/` URL; when HTTPS is off it returns the one-time
  `/f/serve?node=<id>` link. `cmd_serve` stores `rt.tailscale_url`/`rt.tailscale_enable_url`
  and prints them; a daemon watcher retries (15 s → 120 s) so enabling HTTPS publishes the
  URL without a restart. `/api/health` returns `trusted_url`/`trusted_enable_url`; on insecure
  pages Composer fetches health and shows the trusted URL / enable link in the error and
  tooltip. `server.tailscale_serve` defaults to true (non-loopback only). Proxy headers
  (`x-forwarded-*`, `forwarded`, `x-real-ip`) block `_can_inject_local_token` so Tailscale
  Serve requests (which arrive from 127.0.0.1) never get the local token; WebSocket origin
  checks accept a loopback proxy's `X-Forwarded-Host`. No local CA/certificate installs.
  Required security plumbing: CSP `script-src 'self' 'wasm-unsafe-eval'`
  (plus nonce), `Permissions-Policy: camera=(), microphone=(self), geolocation=()`, Electron
  permission handlers allow `media` only with audio mediaTypes. e2e stubs
  `**/stt/tinyasr-worker.js` + `**/api/stt/asset/**` (page.route intercepts the worker script
  fetch in Chromium; the stub speaks the init/load/transcribe protocol) and uses Chromium
  launch flags `--use-fake-ui-for-media-stream --use-fake-device-for-media-stream`; real-model
  verification uses a fake WAV capture and the installed model (4.5 s speech → ~0.9 s on
  N100).
- **Never hide tool token costs in the prompt** — the system prompt only names tools in
  prose; tool schema JSON lives exclusively in the request `tools` array (see
  [05](05-tools.md)); debug captures confirm `body.system` contains no schema definitions.
- **Review folder menu is task-scoped** — `ReviewTab` builds `[primary, ...extra_dirs]` and
  never calls `api.recentDirs()`; do not reintroduce a recent-locations dropdown there.
- **Auto-title with reasoning gateways**: a 40-token budget is spent on hidden reasoning
  (CommandCode + DeepSeek ignores `thinking: disabled`), leaving `text` empty → always give
  the title call room (512 tokens) and retry with 1 536 when `finish_reason == "length"` and
  no text arrived; strip typographic quotes (`“”‘’`) as well as ASCII ones. The title system
  prompt must stay channel-agnostic (a coding-task-only prompt made the model answer *“No
  coding task provided”* for a quick-chat greeting); refusal-like titles are rejected via
  `Runtime._BAD_TITLE_RE` so the first-message fallback is used instead.
- **`mock:` directives in the transcript-detail tests**: `mock:memory` (a SAFE tool) gives a
  tool step without an approval card; `mock:burst mock:reason …` gives the turn's thinking
  section its reasoning. `mock:slow <s> mock:reason <text>` yields slow reasoning followed by
  slow text — used by the e2e spec that samples the live DOM every 20 ms and asserts there is
  only one thinking section/one "Thinking" header, no `reasoning-block`/`thinking-line`, and
  the live round is appended with `data-rounds` incremented after completion. Tool cards only
  exist in the DOM while the turn's thinking section is expanded in `everything` mode
  (`turn-thinking` toggle → `tool-card`), and `ui.chat_detail` is read live from the settings
  store, so the effect is instant.
- **Terminal tests are POSIX-first, with a Windows ConPTY mock**: `backend/tests/test_ui_features.py` skips the live `TerminalSession`/WS tests on Windows and includes a fake-`winpty` test asserting PowerShell spawns with `-NoLogo -NoProfile` (no `-Command -`), input/resize map to the pty, and close terminates it. The WS test uses `starlette.testclient.TestClient` with `subprotocols=["salfa", token]`; the e2e spec opens the terminal rail, checks `PWD:<repo>`, collapses/reopens and restarts.
- **DirBrowser async guard**: the initial `GET /api/fs/browse` must not clobber a path the
  user typed while it was in flight — `DirBrowser` keeps `loadSeqRef` (ignore superseded
  responses) and `pathEditedRef` (initial load only fills the input while untouched). The
  e2e folder-creation test fills the path and clicks **Go** immediately after opening.
- **Image preview blob lifecycle**: `FilesTab` fetches `/file-raw` via `api.fileBlob` and
  revokes the object URL in the effect cleanup; e2e writes a 1×1 PNG into the fixture repo
  and removes it in `finally` so untracked files never leak into changes-tab specs.
- **Verify nudge false positives**: the ledger must accept ad-hoc verification commands, not
  only named runners — a real task's post-edit `python3 - <<'EOF' … import tictactoe …`
  property test was not matched by `VERIFY_CMD_RE`, so the verify nudge fired after an
  already-verified "Done" and cost four extra model calls. `_looks_like_verify_command(cmd,
  edited_paths)` now also accepts interpreter invocations that mention an edited file/module
  stem (`python3 script.py`, inline heredocs, `node -e …`) and recognises `py_compile` /
  `node --check`; tests in `test_agent_loop_v2.py` cover both accepted and rejected commands.
- **Workflow tab empty on a real task**: workflow planning is **off by default** — the task
  header's `workflow-toggle` controls whether the static execution-plan prompt section and
  `workflow_plan`/`workflow_update` schemas enter the epoch (toggling rebuilds it). When on
  and no plan exists, the agent is instructed to call `workflow_plan` first; the empty
  Workflow tab offers **Ask agent to create plan** (`wf-ask-plan`) only while the toggle is
  on. Quick chats have no toggle or tab. Skills per chat follow the same pattern: the
  `skills-pill` dropdown patches `skills_enabled` (epoch rebuild), empty selection removes
  the `# Skill index` section and blocks `skill_view` via `ToolContext.skills_enabled`.
- **Workflow sub-tabs in e2e**: content is conditionally mounted, so `wf-breakdown-panel` and
  `wf-timeline-panel` assert `toHaveCount(0)` on the default plan tab, then click
  `wf-tab-compare` / `wf-tab-timeline`; returning to the workflow task tab remounts
  WorkflowTab at the plan tab.
- **Multi-root file tools**: `_resolve` accepts workdir-relative paths, `<folder>/…` paths
  for extra workspace folders and absolute paths inside any workspace root; always display
  paths with `_display_path` (never `path.relative_to(ctx.workdir)`, which raises for extra
  folders). `grep`/`glob` without `path` search every workspace folder. `Runtime.tool_context`
  fills `ToolContext.extra_roots` from `Runtime.workspace(task)`.
- **Approval rule derivation**: “Always allow” on a shell tool records the exact command with
  `exact: true` — tests expecting a second call to be auto-approved must send the same command
  text. Hand-written prefix rules match extra arguments but reject appended shell control
  operators; MCP server `readOnlyHint` annotations are never trusted for approval.
- **Secret scoping**: `.env` values are resolved on demand (`resolve_secret`/`sm.env()`) and are
  not copied into `os.environ`; custom tools and MCP stdio servers do not inherit `SALFA_TOKEN`
  (the shell tool still gets it for the CLI bridge).
- **Security tests**: `backend/tests/test_security.py` covers approval-prefix bypasses,
  traversal-safe custom-tool/agent stores, grep symlink filtering, token isolation and POSIX
  permissions; `test_api.py` covers Host/DNS-rebinding token injection, CORS, security headers
  and WebSocket Origin/subprotocol auth; `test_update.py` covers fail-closed checksums.
- **SQLite + `asyncio.to_thread`**: never hold the DB lock across awaits; all DB calls are
  short synchronous functions.
- **Windows**: shell tool runs PowerShell (`powershell -NoProfile -NonInteractive -Command`);
  `.cmd` shims need `shell=True`; paths use `Path`.
- **Copilot tests**: registry calls `copilot_models(api_key)` without a transport — set
  `copilot._transport_override` (or pass `transport=`) so unit tests never reach GitHub.
- **Vite bundle and code-splitting**: the entry chunk holds the app shell + Chat/Markdown
  (~700 kB, ~217 kB gzip); heavy tabs load on demand via `React.lazy` — `FilesTab` (CodeMirror 6
  + all language modes, ~936 kB), `Pages` (settings/tools/agents/…, ~118 kB), `WorkflowTab`,
  `ReviewTab`, `DebugTab`, `ChangesTab`. Keep new heavy imports inside lazy modules; Chat must
  stay in the entry chunk. `chunkSizeWarningLimit` is raised in `vite.config.ts`, so judge
  bundle changes by the printed chunk sizes, not the absence of a warning.
- **Backend lint**: `ruff` is configured in `backend/pyproject.toml` (`select = ["E4","E7","E9","F","B"]`,
  `ignore = ["B008"]` for FastAPI `Body(...)` defaults, line-length 200). Run
  `uvx ruff check backend` — the tree must stay clean (correctness rules only; no formatter).
- **Don't run blanket cleanup scripts on a live home**: scratch QA homes live under the
  session scratch dir; the e2e harness only wipes `e2e/.home` and `e2e/.repo`.

## 7. Releasing, packaging & binaries

The maintainer walkthrough (step-by-step release checklist, verification, troubleshooting) is
in [docs/RELEASING.md](../RELEASING.md). The implementation facts:

- **Version** — single source: `__version__` in `backend/salfa/__init__.py`;
  `backend/pyproject.toml` uses `dynamic = ["version"]` +
  `[tool.setuptools.dynamic] version = {attr = "salfa.__version__"}`; `frontend/package.json`
  is synced by `scripts/bump_version.py` (`patch|minor|major|X.Y.Z`, `--dry-run`).
  `/api/health`, `/api/meta`, WS `hello`, `salfa --version`, the status bar and About show it.
- **Git tag = version** — `v<version>`. `.github/workflows/release.yml` triggers only on
  `push: tags: v*`; its `check` job fails immediately if `GITHUB_REF_NAME != "v" + __version__`
  and derives `prerelease=true` when the version contains `-` (`v0.2.0-rc1` → GitHub
  pre-release, ignored by `releases/latest`).
- **Wheel / sdist (CI verification only)** — the built frontend is copied to
  `backend/salfa/web_dist` before `python -m build backend`; `package-data` lists
  `web_dist/*`, `web_dist/assets/*` and `builtin_skills/**/*.md`/`builtin_skills/*/*`, so the
  wheel (`py3-none-any`, ~0.8 MB) serves the GUI out of the box. The `check` job asserts both
  directories are in the wheel; the wheel is not attached to the GitHub Release.
- **Standalone binaries (internal build step)** — `packaging/entry.py` (imports
  `salfa.cli:main`) + `packaging/salfa.spec` (PyInstaller 6, one-file, console): `datas`
  bundle `salfa/builtin_skills` and `salfa/web_dist`; hidden imports collect `salfa`,
  `uvicorn`, `ddgs` (tolerating import failures such as `mcp.cli` calling `sys.exit`) plus
  explicit `mcp`, `mcp.client.streamable_http`; on Windows `collect_all("winpty")` adds
  `pywinpty`'s DLLs/EXEs/`.pyd` for ConPTY terminals. Built by the `binaries` matrix
  (`ubuntu-22.04` → `salfa-linux-x86_64`, `windows-2022` → `salfa-windows-x86_64.exe`) and
  embedded into the desktop installers. A separate `release-macos.yml` workflow (same tag
  trigger, non-blocking) builds the macOS backend binary + desktop dmg on `macos-15` (arm64):
  ad-hoc signed (`codesign --force --sign -`, `mac.identity: "-"`), smoke tested, then
  attaches **only** `Salfa-<version>-arm64.dmg` plus a refreshed `SHA256SUMS.txt` to the
  published release. Each binary job smoke tests `--version`, `doctor`, boots `serve --no-open`
  and checks `/api/health` + the bundled UI (`id="root"`).
- **Frozen-mode code paths** (`sys.frozen`):
  - `cli.ensure_cli_shim` writes `<home>/bin/salfa` + `salfa.cmd` pointing at the executable
    itself (`.cmd` written with explicit `\r\n` via `write_text(..., newline="")`).
  - `cli.main` intercepts the hidden `web-worker` argv **before argparse** (keeps it out of
    `--help`); `web.py::_run_ddgs_subprocess` runs `[sys.executable, "web-worker"]` when frozen
    and `[sys.executable, "-m", "salfa.web_worker"]` otherwise.
  - `update.py::is_frozen()` switches legacy standalone binaries to the GitHub Releases
    binary path (`check_release_status` / `apply_release_update`: download the platform
    asset, verify SHA256SUMS.txt fail-closed or the GitHub asset digest, replace the
    executable in place, restart with `SALFA_RESTART_DELAY`); `cli doctor` prints a
    `binary:` line instead of `python:`. A non-git pip install uses `apply_package_update`.
    The installed Electron shell sets `SALFA_DESKTOP=1` + `SALFA_DESKTOP_PACKAGED=1`:
    `check_status` returns `mode: "desktop"` with the single platform installer asset and
    `/api/update/apply` returns 409; the shell installs the update itself (see next section).
    Dev shells (`SALFA_DESKTOP_PACKAGED=0`) keep the normal checkout/package mode. The CLI
    banner hides the token so desktop logs never contain it. Details in
    [12-changes-review-update.md](12-changes-review-update.md#3-self-update-updatepy).
  - Covered by `backend/tests/test_distribution.py` and `backend/tests/test_update.py` (shim
    content in both modes, hidden command, stdin/stdout worker protocol, release status/apply,
    checksum mismatch, pip upgrade, desktop mode + `/api/system/restart`, desktop shell static
    checks).
- **Desktop shell (`desktop/`)** — Electron wrapper around the bundled binary:
  - `main.js` picks a free `127.0.0.1` port, spawns `resources/bin/salfa[.exe] serve --host
    127.0.0.1 --port <p> --no-open` with `SALFA_NO_OPEN=1` + `SALFA_DESKTOP=1` (dev:
    `SALFA_BIN` or `../dist-bin/salfa`), waits for `/api/health` (45 s), opens a
    `BrowserWindow` on `http://127.0.0.1:<p>/` (the server injects the local token), external
    links open in the system browser via an `http/https/mailto` allowlist, navigation and
    window-open targets are checked by exact URL origin (`will-navigate`, `will-redirect`,
    `setWindowOpenHandler`), `webviewTag` and insecure content are disabled, all renderer
    permissions except clipboard writes are denied, single-instance lock, logs to
    `<userData>/logs/server.log` (`0600` in a `0700` dir, token no longer printed). Quitting
    kills the whole backend process tree (`taskkill /T /F` on Windows, process-group SIGTERM on
    POSIX).
  - Desktop shell env/restart: `desktop/main.js` passes `SALFA_ELECTRON_PID` +
    `SALFA_DESKTOP_PACKAGED` to the backend; `/api/system/restart` and the
    `spawn_restart` replacement on the same port (watchdog `SALFA_WATCH_PARENT_PID`
    terminates it when Electron exits) keep the window alive and reload the page.
  - Frameless chrome: `frame: false` everywhere, `titleBarStyle: "hidden"` +
    `titleBarOverlay: false` on Windows/Linux, `win.setWindowButtonVisibility(false)` on
    macOS (hides the traffic lights) — the web UI's custom titlebar is the only chrome.
  - **Whole-app updater** (`desktop/updater.js` + IPC `update:install` in `main.js`,
    preload bridge `installUpdate` / `onUpdateProgress`): validates GitHub-only HTTPS URLs and
    one installer per platform, streams download progress to the renderer, verifies
    `SHA256SUMS.txt` or the asset digest, stages the swap and launches the platform installer:
    on Windows the NSIS installer is spawned directly with `--updated /S --force-run` (it
    waits for Electron, installs silently and starts the new version itself — no PowerShell
    script); Linux/macOS use a detached `/bin/sh` helper that waits for Electron to exit and
    atomically replaces the AppImage / .app bundle. Download progress is throttled to ~1%
    steps and truncated downloads are rejected.
    `desktop/updater.test.cjs` covers pure helpers; smoke test asserts the preload bridge.
  - `package.json` + `build/` icons drive electron-builder: Windows NSIS
    (`Salfa-Setup-<v>.exe`, Start menu + desktop shortcut, per-user), macOS arm64 dmg
    (`Salfa-<v>-arm64.dmg`), Linux AppImage (`Salfa-<v>-x86_64.AppImage`). One target per
    platform — no deb/zip/standalone CLI assets on the release page. `extraResources` copies
    `desktop/bin/` → `resources/bin/`; the release workflow's `desktop` job downloads each
    platform's backend binary artifact into `desktop/bin/` and builds unsigned installers
    (`CSC_IDENTITY_AUTO_DISCOVERY=false`).
  - Local: `./scripts/build-desktop.sh --linux AppImage` (uses `dist-bin/` or `SALFA_BIN`);
    `scripts/smoke-desktop.mjs` launches a packaged AppImage under Xvfb through Playwright's
    `_electron`, asserts `/api/health` + UI root + injected token + custom window controls +
    updater bridge, closes it and checks the backend stopped (also run in CI's
    `desktop-linux` job). `bump_version.py` bumps `desktop/package.json` + lockfile together
    with the other version sources. The CLI and browser UI are unchanged and share
    `~/.salfa` with the desktop app.
- **GitHub Actions permissions** — both workflows declare top-level `permissions: contents:
  read` and check out with `persist-credentials: false`; only the publishing job in
  `release.yml` (and `release-macos.yml`) gets `contents: write`. Build jobs therefore cannot
  push or create tags even if a dependency's install script is malicious.
- **GitHub Release** — `release` downloads only `desktop-*` artifacts (never the internal
  backend binaries), writes `SHA256SUMS.txt` (`sha256sum *`), extracts the changelog section
  and runs `gh release create <tag> artifacts/* --notes-file release-notes.md` (or
  `upload --clobber` + `edit` on re-run). Release assets are exactly the three installers +
  `SHA256SUMS.txt`; the macOS workflow attaches the dmg and updates the sums file.
- **Local builds** — `./scripts/build-release.sh [--binary] [--skip-frontend]` mirrors the
  workflow (web UI → `web_dist` → `dist/*.whl|tar.gz` → optional
  `dist-bin/salfa-<os>-<arch>`). PyInstaller on Linux needs `objdump` (`binutils`). Build
  outputs (`web_dist/`, `dist/`, `dist-bin/`, `build/`) are git-ignored.
- **Legacy/source installers unchanged** — `scripts/install.sh|ps1` still create
  `backend/.venv`, `pip install -e backend`, build the UI and link `~/.local/bin/salfa`;
  packaging must not reference paths outside `backend/` (no root README in pyproject).
- **Optional not enabled** — PyPI trusted publishing and code signing (macOS notarization /
  Windows Authenticode) are documented in [RELEASING.md](../RELEASING.md#optional-next-steps);
  current binaries are unsigned (macOS quarantine flag / Windows SmartScreen; Linux glibc
  baseline = Ubuntu 22.04).

That's the full tour. For the user-facing behaviour of anything described here, see the
[user guide](../user/README.md).
