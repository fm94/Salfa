# 9. Server, API & realtime

The backend web layer is two files: `server/app.py` (FastAPI app, auth wiring, WebSocket,
static SPA) and `server/api.py` (~70 REST handlers on one `APIRouter`). Everything is
synchronous Python calling into the `Runtime`; long operations are pushed to threads where
needed (`asyncio.to_thread`).

```mermaid
flowchart LR
    subgraph Clients
        GUI["Browser GUI<br/>fetch + WebSocket"]
        CLI["salfa CLI<br/>tool · skill · learn"]
    end
    GUI -->|"/api/* + token"| API["FastAPI api.py<br/>REST handlers"]
    GUI <-->|"/ws (token via subprotocol)"| WS["app.py WebSocket"]
    CLI -->|HTTP + token| API
    API --> RT["Runtime"]
    RT --> BUS["EventBus"]
    BUS --> WS
    BUS --> DB[("events table")]
    WS --> GUI
```

## 1. Creating the app and booting

`cli.py: cmd_serve` → `cli_boot.build_runtime(home, server_url, port_override)` →
`server/app.py: create_app(rt)` → `uvicorn.run(app, host, port)`.

`build_runtime`:

1. resolves `SALFA_HOME` (`--home` > `SALFA_HOME` > `~/.salfa`), `Paths.from_env().ensure()`
   (creates `agents/ tools/ skills/ memory/ snapshots/ bin/ logs/` with mode `0700` on POSIX);
2. builds `SettingsManager(paths)` and `load()`s `config.yaml` + `.env`; secrets from `.env`
   are resolved on demand and are **not** copied into `os.environ`; obtains the token
   (`settings.token()` — reads `<home>/token` or creates a random 32-byte URL-safe token with
   mode `0600`); `Paths.ensure()` also creates `attachments/` (mode `0700` on POSIX);
3. opens `Database(paths.db)` (creates/migrates tables, mode `0600`);
4. builds `Runtime(paths, sm, db, server_url, token)`:
   - constructs stores: `AgentStore`, `MemoryStore` (with limits from settings), `SkillStore`,
     `ChangeTracker`, `ReviewService`, `McpManager`, `CustomToolStore`,
     `EventBus`;
   - `runtime.startup()`: `db.reset_running_tasks()` (tasks in `running`/`awaiting_*` →
     `interrupted`), `db.cancel_all_pending()` (pending approvals/questions → cancelled) —
     anything left over by a previous process is neutralised;
5. `ensure_cli_shim(paths)` writes `<home>/bin/salfa` (and `salfa.cmd` on Windows) that execs
   the venv's `salfa` with `SALFA_HOME` set.

`create_app(rt)` sets `app.state.rt = rt`, `app.state.dist_dir = frontend/dist` (override with
`SALFA_FRONTEND_DIST`, resolved relative to the repo from the package), includes the API
router, registers SIGTERM/startup/shutdown hooks (`await rt.shutdown()` stops all sessions and
background tasks), and mounts the WebSocket + SPA routes.

## 2. Authentication and transport security

- **Token**: `rt.token` (the value in `<home>/token`, mode `0600`). `salfa serve` prints it in
  the banner except when `SALFA_DESKTOP=1` or `SALFA_HIDE_TOKEN=1`, so the Electron log never
  contains it.
- **REST**: every route except `GET /api/health` uses `Depends(require_auth)` →
  `extract_token(request)` reads the `x-salfa-token` header or `Authorization: Bearer …`
  **only** (query-string tokens are rejected so they cannot leak through history/proxy logs);
  compared with `secrets.compare_digest`. Failure → `401 {"detail": "Unauthorized — a valid
  Salfa token is required."}`. `GET /api/auth/verify` exists for the SPA to test a token.
- **WebSocket**: `/ws` accepts the token from `Sec-WebSocket-Protocol: salfa, <token>` (the
  browser UI; server selects `salfa`), or for non-browser clients `x-salfa-token` /
  `?token=`. Browser `Origin` is validated: a loopback Host requires a loopback Origin; a
  remote Host accepts the matching Host origin, loopback GUI origins (a local desktop/browser
  UI switching its default backend to a remote LAN/VPN server — matching the CORS policy) and
  exact `SALFA_CORS_ORIGINS`. Wrong token → close 4401; bad Origin → close 4403.
- **Local convenience**: when `index.html` is requested by a loopback **peer and** with a
  loopback `Host` header (`127.0.0.1`, `::1`, `localhost`), the app injects
  `<script nonce="…">window.__SALFA_TOKEN__="…"</script>` into `<head>` and allows exactly
  that nonce via CSP. Requiring a loopback Host closes the DNS-rebinding hole where a
  malicious origin resolves to 127.0.0.1. Remote clients (and reverse-proxied public Hosts)
  get the plain HTML and the SPA's connect screen asks for the token (stored in
  `localStorage`; `#token=…` is also accepted once and stripped from the URL).
- **CORS**: restricted to loopback origins (`http(s)://localhost[:port]`,
  `127.0.0.1[:port]`, `[::1][:port]`, e.g. the Vite dev server) and optional exact origins in
  `SALFA_CORS_ORIGINS` (comma-separated, `*` is ignored); methods/headers are limited to the
  API's needs and credentials are off. The SPA served by the backend is same-origin.
- **Security headers** on every HTTP response: `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`,
  `Permissions-Policy: camera=(), microphone=(self), geolocation=()` (same-origin microphone
  for local dictation; camera denied), and a CSP
  (`script-src 'self' 'wasm-unsafe-eval'` plus the per-page token nonce — WebAssembly needs
  `'wasm-unsafe-eval'` for local dictation, JS `eval` stays blocked; `style-src 'self'
  'unsafe-inline'`, images/media from self/data/blob/http(s), `connect-src 'self' ws: wss:
  http: https:`, `worker-src 'self' blob:`, `object-src 'none'`, `base-uri 'none'`,
  `form-action 'self'`, `frame-ancestors 'none'`).
  `GZipMiddleware` compresses JSON/JS/CSS/HTML responses above 1 KB for clients sending
  `Accept-Encoding: gzip` (SSE and already-compressed media are skipped by Starlette; the
  initial app load drops from ~916 KB to ~269 KB on the wire).
- **Trusted tailnet HTTPS**: on non-loopback binds with Tailscale present, `salfa/tailscale.py`
  publishes Salfa through Tailscale Serve at `https://<node>.<tailnet>.ts.net` when the tailnet
  has MagicDNS + HTTPS Certificates enabled (reusing an existing mapping for our target,
  skipping 443/8443/9443 if occupied; Tailscale renews the cert). Otherwise the CLI banner
  surfaces the one-time `/f/serve?node=…` enable link and a watcher configures Serve once
  enabled. `/api/health` returns `trusted_url`/`trusted_enable_url` (public, no secret) so
  the composer can guide insecure-origin users. `_can_inject_local_token` refuses
  `x-forwarded-*`/`forwarded`/`x-real-ip` requests (Tailscale Serve arrives from 127.0.0.1),
  and `_websocket_origin_allowed` trusts `X-Forwarded-Host` only from loopback proxies.
- **Active content stays inert**: attachments and workspace raw files are served inline only
  for raster images (`png/jpeg/gif/webp/bmp`) that pass magic-byte sniffing (extension alone
  never promotes bytes to an image). Everything else — HTML, SVG, JS, PDFs, opaque uploads —
  is sent with `Content-Disposition: attachment`, `Content-Type: application/octet-stream`
  for raw workspace files, and a `default-src 'none'; sandbox` CSP. Office attachments cap
  decompressed XML (zip-bomb guard).
- **Child-process env hygiene**: `util.clean_child_env()` drops `SALFA_TOKEN` and
  `SALFA_*_(API_KEY|TOKEN|SECRET|PASSWORD|PASSWD)` from custom tools, MCP stdio servers,
  git commands (skills install, changes, review, branches), update steps, the web worker and
  the terminal; the agent shell receives only its task token explicitly. `.env` writes escape
  newlines/CR/tabs so a value can never inject extra variables. `web_extract` validates the
  connected peer IP after DNS resolution (DNS-rebinding defence), bounds HTML nesting depth,
  and the terminal WebSocket caps input frames (64 KiB raw / 32 KiB input) and ignores bad
  resize frames.

## 3. REST API reference

All routes are under `/api` and require auth unless noted. Bodies are JSON; errors are
`HTTPException` with `{"detail": "message"}` (400 validation / 404 not found / 401 auth).

### Health, auth, meta, settings

| Method & path | Body → Response |
| --- | --- |
| `GET /api/health` *(open)* | → `{ok, name, version}` |
| `GET /api/auth/verify` | → `{ok: true}` (401 if token bad) |
| `GET /api/meta` | → `{version, home, paths, python, platform, provider_presets?, counts…}` (About page) |
| `GET /api/settings` | → settings object with providers' keys reduced to `api_key_set` |
| `PATCH /api/settings` | partial settings merge (any section) → saved settings; emits `settings.updated`; `__clear__` clears a key; validated by Pydantic (`subagents.enabled` bool, `subagents.max_parallel` 1–10, default 3) |
| `GET /api/client-servers` | → `{active_id, profiles: [{id, name, baseUrl, token, isLocal: false}]}` from `<home>/servers.json` (`Cache-Control: no-store`; remote server profiles/tokens so desktop port changes lose nothing) |
| `PUT /api/client-servers` | `{active_id, profiles}` → validated/normalized saved registry (`0600`, remote ids `[A-Za-z0-9_-]{1,64}`, http(s) URLs only, tokens ≤ 4096 chars without newlines; 400 on invalid input) |

### Providers & update

| Method & path | Body → Response |
| --- | --- |
| `POST /api/providers/{pid}/test` | `{model?}` → `{ok, error?}` (live tiny completion) |
| `POST /api/providers/{pid}/fetch-models` | → `{models: [ids]}` |
| `POST /api/providers/discover` | draft or existing provider config (`{provider_id?}` or `{type, base_url, api_key?, id?}`) → `{models: [{id, context_window, max_tokens, reasoning, api?, known}], count, provider}` (`api` = Copilot route `chat`/`responses`/`messages`) |
| `GET /api/update/status?fetch=` | `fetch=false` serves the persisted cache (`<home>/cache/update_status.json`, invalidated when `version`/repository/remote differ) without network; `fetch=true` (default) runs a live check and persists it → `{available, behind, ahead, dirty, can_update, reason, enabled, auto_restart, auto_check, sha, remote_sha, branch, upstream, error?, latest_tag?, …}` |
| `POST /api/update/apply` | `{restart?: bool}` → `{ok, error, steps: [{name, ok, output}], before, after, status, restarting?, restart_note?, restart_error?}`; on success stamps `last_update_at`, updates the status cache and emits ephemeral `update.status`; with restart it spawns the replacement on the same port with a clean environment (PyInstaller runtime vars stripped, `SALFA_RESTART_DELAY` + `SALFA_RESTART_WAIT_HOST/PORT`) and exits the old process with code 0 after 0.8 s (shutdown bounded to 5 s; desktop watchdog in `<home>/logs/restart.log`). In desktop mode (`SALFA_DESKTOP=1` + `SALFA_DESKTOP_PACKAGED=1`) it returns **409** — the Electron shell installs the whole-app update itself |
| `POST /api/system/restart` | restarts *this* backend in place on the same host/port: spawns the replacement via `update.spawn_restart` (desktop watchdog when inside Electron), schedules `_finish_update_restart`, returns `{ok: true, restarting: true, host, port}` before exiting with code 0; used by the **Restart** button on every Settings → Backend row (including remote servers). Running tasks are interrupted and resumable |
| `POST /api/providers/copilot/device` | → `{device_code, user_code, verification_uri, expires_in, interval}` |
| `POST /api/providers/copilot/poll` | `{device_code, provider_id?}` → `{status: ok|pending|slow_down|expired|denied|error, user?, provider_id, connected, message?}` (on `ok`, verifies the token, stores the GitHub token as the provider key + `type=copilot` + default base URL, emits `settings.updated`) |
| `GET /api/providers/copilot/status?provider_id=` | → `{connected, user?, base_url?, error?}` (user lookup cached per token) |
| `POST /api/providers/copilot/disconnect` | `{provider_id}` → clears the stored key |

### Agents, tools, MCP

| Method & path | Body → Response |
| --- | --- |
| `GET /api/agents` | → `{agents: [Agent…]}` |
| `POST /api/agents` · `PUT /api/agents/{aid}` · `DELETE /api/agents/{aid}` | agent fields → `{agent}` / `{agents}`; emits `agents.updated` |
| `GET /api/tools` | → `{builtin: [schemas…], custom: [CustomTool dicts…]}` |
| `GET /api/tools/catalog?task_id=` | → `{tools: [{name, description, source: builtin|custom|mcp, read_only?, needs_approval?, input_schema, server?}]}` filtered to the task's agent when `task_id` given |
| `GET /api/tools/custom/template` | → `{yaml: TEMPLATE_YAML}` |
| `PUT /api/tools/custom/{name}` | `{yaml}` → validates & saves → `{custom: [...]}`; emits `tools.updated` |
| `DELETE /api/tools/custom/{name}` | → `{custom: [...]}` |
| `POST /api/tools/test` | `{name, args?, task_id?}` → `{ok, content, meta}` (custom or MCP tool) |
| `POST /api/tools/call` | `{tool, args, task_id?}` → `{ok, content, meta}` (permission-checked; used by the CLI bridge) |
| `GET /api/mcp` | → `{servers: [{id, …, tools: [...], error?}]}` |
| `PUT /api/mcp/{sid}` · `DELETE /api/mcp/{sid}` | server settings → `{servers}`; emits `mcp.updated` |
| `POST /api/mcp/{sid}/test` | → `{ok, tools, error?}` |

### Tasks & messages

| Method & path | Body → Response |
| --- | --- |
| `GET /api/tasks` | → `{tasks: [...], details? }` (all tasks, newest first) |
| `POST /api/tasks` | `{agent_id?, workdir?, provider_id?, model?, reasoning_effort?, approval_mode?, title?, send_mode?, kind?: "task"|"quick", subagents_enabled?, extra_dirs?}` → `{task}`; `kind` must be `task` or `quick` (anything else → 400); `subagents_enabled` defaults to true (stored 1/0; forced false for quick chats); quick chats need no workspace (`workdir: ""`, `extra_dirs: []`, `baseline = None`, web tools only, created immediately); regular tasks start with `baseline = {kind: "pending"}` and build the git/snapshot baseline in a background thread (see [12](12-changes-review-update.md)); first epoch built, returns immediately |
| `POST /api/tasks/{tid}/prs` · `DELETE /api/tasks/{tid}/prs/{pr_id}` | add `{root, url}` / remove a PR link (validated http/https URL, known workspace root; the title is inferred from the URL, e.g. `/pull/42` → `#42`); returns `{task}` |
| `POST /api/tasks/{tid}/notes` · `PATCH /api/tasks/{tid}/notes/{note_id}` · `DELETE /api/tasks/{tid}/notes/{note_id}` | add `{text}` / edit `{text}` / delete a task note (trimmed, 1–20 000 chars, max 500 notes; 404 for a missing note); returns `{task}` (add/edit) or `{ok, task}` (delete) |
| `GET /api/tasks/{tid}/branches?refresh=` | `{roots: [BranchRoot]}` per workspace folder (repo, branch, detached, dirty, remote/github URLs); regular tasks only (quick chats return `roots: []`); 4 s cache, `refresh=1` bypasses |
| `GET /api/stats?days=` | usage/task/learning statistics; `days` ∈ `7|30|90|365|0` (0 = all time; invalid → 400) |
| `GET /api/tasks/{tid}` | → `{task, messages, pending_approvals, pending_questions, processes, stream, running}` (`processes` = task's background jobs, running first; `stream` = live `{stream_id, content, reasoning}` snapshot or null) |
| `GET /api/tasks/{tid}/processes` | → `{processes: [{id, task_id, command, workdir, status, exit_code, pid, started_at, ended_at}]}` (background shell jobs for the task) |
| `POST /api/tasks/{tid}/processes/{process_id}/kill` | terminates the job's process group (`SIGTERM` → `SIGKILL`); returns `{process}` (404 when unknown/other task); emits ephemeral `process.updated` |
| `PATCH /api/tasks/{tid}` | `{title?, approval_mode?, send_mode?, reasoning_effort?, extra_dirs?, lifecycle?}` → `{task}` (`extra_dirs` rebuilds the epoch; forbidden on quick chats; `reasoning_effort`/`approval_mode`/`lifecycle` are plain updates — no epoch bump) |
| `POST /api/tasks/{tid}/model` | `{provider_id?, model?, reasoning_effort?}` → `{task}` (null/empty = inherit from agent/default; rebuilds epoch) |
| `DELETE /api/tasks/{tid}` | → `{ok}`; stops the worker, deletes rows, emits `task.deleted` |
| `GET /api/tasks/{tid}/messages?after_seq=` | → `{messages, stream}` |
| `POST /api/tasks/{tid}/messages` | `{text, mode?, attachment_ids?}` → `{seq, mode}` (`sent` / `queue` / `steer`); validates + binds attachments, appends `<attachments>` block, expands refs (task only) & workflow status (task only); idle → starts the worker |
| `POST /api/tasks/{tid}/attachments` | `{name, mime?, data}` (raw base64 or `data:` URL; ≤ 25 MB) → `{attachment: {id, name, mime, size, kind, source, created_at}}`; image bytes are sniffed; text/PDF/Office files get extracted `text_content`; blob stored under `<home>/attachments/<tid>/<id>.<ext>` (0600) |
| `DELETE /api/tasks/{tid}/attachments/{aid}` | remove an uploaded (not yet sent) attachment → `{ok}`; deletes row + file |
| `GET /api/attachments/{aid}?download=` | authenticated blob download/inline response (`FileResponse`, `Cache-Control: private, max-age=3600`, `Content-Disposition` inline by default, attachment with `download=1`) |
| `POST /api/tasks/{tid}/stop` | → `{ok, status}` |
| `POST /api/tasks/{tid}/resume` | → `{ok, error?}` |
| `POST /api/tasks/{tid}/compact` | → `{compacted, removed?, kept?, reason?…}` |
| `POST /api/tasks/{tid}/learn` | → reflection result `{proposals, results?, skipped?, error?}` |
| `POST /api/tasks/{tid}/reload-context` | → `{task}` (epoch bump) |
| `DELETE /api/tasks/{tid}/queue/{seq}` | remove a pending message → emits `message.deleted` |
| `POST /api/tasks/{tid}/queue/{seq}/promote` | promote a pending message now |
| `POST /api/approvals/{aid}` | `{decision: "allow"|"deny", reason?, remember?}` → `{approval}` |
| `POST /api/questions/{qid}` | `{answer?} ` or `{cancelled: true}` → `{question}` |

### Debug capture (when `debug.enabled`)

| Method & path | Body → Response |
| --- | --- |
| `GET /api/tasks/{tid}/debug` | → `{enabled, entries: [{id, purpose, provider_id, model, attempt, status, latency_ms, created_at, request_chars, response_chars}]}` (oldest → newest, no payloads) |
| `GET /api/tasks/{tid}/debug/{entry_id}` | → `{entry: {…metadata, task_id, request, response}}` (parsed JSON or null; 404 if unknown) |
| `DELETE /api/tasks/{tid}/debug` | → `{ok, cleared}` — removes the task's captures, emits `debug.cleared` |

### Files, search, changes, review

| Method & path | Body → Response |
| --- | --- |
| `GET /api/tasks/{tid}/files?path=&root=` | lazy directory listing for a workspace root (`{path, entries: [{name, path, type, size?, changed?}]}`) |
| `GET /api/tasks/{tid}/file?path=&root=` | file content `{path, content, size, mime, binary, truncated?, editable, lang?, changed?}` (≤ ~600 KB read, 2 MB edit limit) |
| `GET /api/tasks/{tid}/file-raw?path=&root=` | raw workspace file bytes (`FileResponse`, guessed `Content-Type`, `Content-Disposition: inline`, `Cache-Control: no-store`, ≤ 64 MB) — used by the Files tab's image preview and downloads; requires auth and stays inside the workspace |
| `POST /api/tasks/{tid}/file/rename` | `{path, name, root?}` → `{path, old_path, root, name}`; renames one file in place (same folder), refusing invalid names, path escapes, existing targets and missing files |
| `POST /api/tasks/{tid}/file/duplicate` | `{path, root?}` → `{path, root, name}`; copies the file next to itself as `<name> copy.<ext>` (or `copy 2`, …) |
| `DELETE /api/tasks/{tid}/file?path=&root=` | `{ok, path}`; deletes one workspace file (never a directory), auth required |
| `PUT /api/tasks/{tid}/file` | `{path, content, root?}` → saves UTF-8 text to disk → `{ok, bytes}` |
| `GET /api/tasks/{tid}/search?q=&case_sensitive=&regex=&whole_word=&limit=` | → `{results: [{path, root?, matches: [{line, text, col?, len?}]}], total, files, truncated?}` across all roots |
| `GET /api/tasks/{tid}/file-index` | → `{files: [relative paths across roots, capped 20 000], truncated}` |
| `GET /api/tasks/{tid}/symbols?q=&file=&limit=` | → `{symbols: [{name, kind, line, file}]}` for `@file#symbol` completion |
| `GET /api/tasks/{tid}/changes?refresh=` | → `{task_id, baseline_kind, baseline_pending?, files: [{path, status, old_path?, adds, dels, binary, hunks: [{hash, header, old_start, old_count, new_start, new_count, section, lines}], content?, content_truncated?, content_error?}], summary: {files, adds, dels}}`; while the baseline is `pending` answers `{baseline_pending: true, files: []}` immediately; `refresh=1` bypasses the tracker cache |
| `POST /api/tasks/{tid}/changes/hunk` | `{path, hash, action: "accept"|"reject"}` |
| `POST /api/tasks/{tid}/changes/file` | `{path, action: "accept"|"reject"}` |
| `GET /api/review/status?path=&refresh=` | → `{is_git, repo_root, error?, branch, detached, head, head_subject, dirty, working_copy: [file…], branches: [names], stashes: [{ref, message, date}], commits: [{sha, subject, author, date}…]}` (parallel git probes, 6 s cache; `refresh=1` bypasses) |
| `GET /api/review/diff?path=&mode=&base=&head=&ref=&refresh=` | → `{ok, label, mode, files: [DiffFile…], summary?, error?}` per mode (working, branch, stash, commit); cached like status, `refresh=1` bypasses |
| `GET /api/fs/browse?path=` | directory browser for pickers → `{path, name, parent, dirs: [{name, path, is_git, is_salfa_home}], is_git}` |
| `POST /api/fs/mkdir` | `{parent, name}` → creates one folder inside `parent` (default home) → `{path, name, parent}`; rejects empty names, `.`/`..`, path separators and existing entries with 400 — used by the picker's **New folder** button |
| `GET /api/fs/recent` | → `{recent: [recent working directories]}` |

**Event-loop hygiene & caching:** the filesystem/git endpoints above (`/files`, `/file`,
`/search`, `/file-index`, `/symbols`, `/changes`, hunk/file actions, `/review/*`) run their
blocking work via `asyncio.to_thread`, so a slow directory scan or git process never stalls
other requests or the WebSocket. Change tracking caches the raw diff per task (invalidated on
Salfa edits, `?refresh=1` bypasses; Files listings reuse the cached changed-path set), and
`ReviewService` caches status/diffs for 6 s. Release metadata and other blocking operations
elsewhere follow the same pattern where they can be slow.

### Skills, memory, learning, workflows

| Method & path | Body → Response |
| --- | --- |
| `GET /api/skills` | → `{skills: [...], builtin_dir, disabled: [...]}` |
| `POST /api/skills` | `{name, description, body, category?}` → creates user skill |
| `GET /api/skills/{name}` · `PUT /api/skills/{name}` · `DELETE /api/skills/{name}` | view / update / delete a skill |
| `POST /api/skills/install` | `{source_type: "git"|"zip"|"path", value}` → `{installed: [names], skills: [...]}` |
| `POST /api/skills/assist` | `{messages, task_id?}` → `{reply, skill?, provider_id, model_id, usage}` (skill-creator chat) |
| `GET /api/memory` | → `{memory, user, limits, entries?}` |
| `PUT /api/memory/{target}` | `{content}` → `{ok, content, used, limit}` (manual save + history) |
| `POST /api/memory/history/{hid}/restore` | → `{ok, memory?, user?}` |
| `GET /api/learnings` | → `{learnings: [...]}` |
| `POST /api/learnings/{lid}/accept` · `/dismiss` · `/undo` | → `{status, learning}` |

The old `/api/workflows` endpoints (list/create/save/delete stages and workflow graphs) were
removed in 0.6.0; any request returns 404. Task plans are read from `task.workflow`.

## 4. WebSocket & the event bus

### EventBus (`events.py`)

```python
class EventBus:
    subscribers: set[asyncio.Queue]            # one bounded queue per WS connection (maxsize 4000)
    def publish(task_id, type_, payload, *, persist=True):
        envelope = {"id": next_id, "task_id": task_id, "type": type_, "payload": payload, "ts": now()}
        for q in subscribers: q.put_nowait(envelope) or drop-oldest + put
        if persist: db.add_event(task_id, type_, payload)     # audit trail in `events`
    def subscribe() -> Queue;  unsubscribe(q)
```

`Runtime.emit(...)` is a thin wrapper. `persist=False` marks **ephemeral** events (deltas and
live progress); persistent events also land in the `events` table (never replayed to clients —
the GUI resyncs via REST on reconnect).

**Payload slimming:** whenever a payload contains a `task` dict (`task.created`, `task.updated`,
`workflow.updated`), `Runtime.emit` replaces it with `runtime.public_task(task)` — dropping
`system_prompt`, `tools_hash`, `baseline`, `last_reflection_seq`, `learned_writes`. Those
columns stay in SQLite for the runtime, but never travel over the WebSocket or into the
`events` table (a frozen system prompt can be tens of KB and `task.updated` fires on every
status/usage change). The REST task list (`GET /api/tasks`) likewise selects only
`db._TASK_LIST_COLUMNS`; task detail/create/patch/model/reload endpoints apply the same
projection. Clients ignore the omitted fields (the SPA `Task` type marks them optional).

### WS protocol (`app.py`)

- `ws://host:port/ws` (token via `Sec-WebSocket-Protocol: salfa, <token>`, `x-salfa-token`, or
  `?token=` for non-browser clients) → after Origin + token checks: `queue = rt.events.subscribe()`.
- Loop: wait for an envelope from the queue with a 15 s timeout; on timeout send
  `{"type": "heartbeat", "ts": …}`; otherwise `send_json(envelope)`. On disconnect:
  `unsubscribe`. Slow clients simply lose events from their bounded queue; the SPA then shows
  stale state until the next resync (it calls `refreshTasks`/`refreshDetail` on
  `__reconnected`).
- `ws://host:port/api/tasks/{tid}/terminal/ws` — the task terminal (`server/terminal.py`). Same
  Origin + token/subprotocol checks; only regular tasks (`kind == "task"`) are accepted (404
  close otherwise), and the shell's working directory is the task's main `workdir`. JSON
  frames: server → `{type: "ready", cwd, shell}`, `{type: "output", data}` (incremental UTF-8,
  128 KiB max frame), `{type: "exit", code}`, `{type: "error", message}`; client →
  `{type: "input", data}` (raw bytes written to the PTY, e.g. command + `\r` or `\x03`),
  `{type: "resize", cols, rows}`, `{type: "close"}`. POSIX uses `pty.openpty()` with a
  non-blocking master fd driven by `loop.add_reader` and a new session (`setsid` +
  `TIOCSCTTY`) running `$SHELL -i` with `TERM=xterm-256color` / `COLORTERM=truecolor` (full
  readline/tab-completion/colour behaviour; `NO_COLOR` removed from the shell env). On
  Windows the session uses a real **ConPTY** pseudo-console through `pywinpty` (bundled in
  the PyInstaller spec via `collect_all("winpty")`): PowerShell starts `-NoLogo -NoProfile`,
  `write`/`resize` map to `PtyProcess.write` / `setwinsize(rows, cols)`, and a reader thread
  pumps UTF-8 output into the queue. Plain-pipe PowerShell (the old fallback) never showed
  a prompt and swallowed xterm's CR-only Enter, which looked like a frozen terminal.
  Disconnect/close terminates the shell's process group (`killpg` SIGTERM, then wait/kill;
  `terminate(force=True)` on Windows). Only the task's main `workdir` is
  used — extra workspace folders are reachable from the shell by path as usual.
  The shell also gets `SALFA_TASK_ID`, `SALFA_SERVER_URL` and a task-scoped `SALFA_TOKEN`;
  frame size caps (64 KiB raw / 32 KiB input) and malformed resize frames are ignored.

### Event types

| Type | Payload (key fields) | Persisted | Meaning |
| --- | --- | --- | --- |
| `task.created` | `{task}` | ✓ | new task row |
| `task.updated` | `{task}` | ✓ | any task field changed (status, title, prompt_epoch, lifecycle, prs, workflow…) |
| `task.deleted` | `{id}` | ✓ | task removed |
| `message.created` | `{message}` | ✓ | new message row (active or pending) — UI appends |
| `message.completed` | `{message, stream_id?}` | ✓ | an assistant/tool message finished (or the live stream was persisted) |
| `message.updated` | `{message}` | ✓ | message edited by the runtime (e.g. steer → queued) |
| `message.deleted` | `{seq}` | ✓ | message removed (promotion, pending delete) |
| `message.delta` | `{stream_id, channel: "text"|"reasoning", delta}` | – | streaming text chunk |
| `run.started` | `{stream_id}` | – | a model step started streaming |
| `run.retrying` | `{attempt, message}` | – | retryable provider error, sleeping before retry |
| `run.finished` | `{task_id, status}` | ✓ | worker ended a turn (idle / error) |
| `run.error` | `{message, code, retryable, detail}` | ✓ | a step failed |
| `tool.started` | `{tool_call_id, name, args}` | – | tool call began executing |
| `approval.requested` | `{approval}` | ✓ | approval card to show |
| `approval.resolved` | `{approval}` | ✓ | allowed/denied/cancelled (by user or on Stop) |
| `question.requested` | `{question}` | ✓ | `ask_user` question card |
| `question.resolved` | `{question}` | ✓ | answered / cancelled |
| `files.changed` | `{task_id, …}` | ✓ | files in the working dir changed (after write/edit/shell) |
| `context.compacted` | `{removed, kept, summary_tokens, fallback, model, manual, summary_seq, usage}` | ✓ | compaction done — summary message appears |
| `workflow.updated` | `{task, workflow}` | ✓ | task plan created/updated (agent called `workflow_plan`/`workflow_update`) |
| `memory.updated` | `{targets}` | ✓ (learning path uses –) | memory files changed |
| `skills.updated` | `{…}` | ✓ / – | skills changed |
| `learning.updated` | `{learning}` | ✓ | learning row status changed |
| `learning.error` | `{task_id, message}` | ✓ | reflection failed |
| `tools.updated` · `mcp.updated` · `agents.updated` · `settings.updated` | `{}` | – | catalogs/settings changed — pages reload |
| `debug.recorded` | `{entry: {id, purpose, status, attempt, latency_ms, …}}` | – | a model call was captured (Debug tab auto-refreshes); payloads are fetched on demand |
| `debug.cleared` | `{task_id}` | – | the task's debug captures were cleared |
| `__reconnected` *(client-side only)* | – | – | synthetic event injected by `lib/ws.ts` after a reconnect: the store resyncs everything |

`ctx` for the reader: the GUI store (`lib/store.ts: handleEvent`) is the authoritative consumer
— see [10](10-frontend.md) for how each type is reduced.

## 5. Static SPA serving

Routes at the end of `app.py`:

- `GET /assets/{file}` → files from `frontend/dist` with
  `Cache-Control: public, max-age=31536000, immutable` (hashed names).
- Any other non-`api/`, non-`ws` path → `index.html` with `Cache-Control: no-store` (and the
  loopback token injection described above). If `dist/` is missing, `/` returns a small
  “backend is running — build the UI” page; other paths 404.
- `SALFA_FRONTEND_DIST` env var overrides the dist directory.

In development the Vite dev server (`npm run dev`, port 5173) proxies `/api` → `http://127.0.0.1:8788`
and `/ws` → `ws://127.0.0.1:8788` (`frontend/vite.config.ts`), so the SPA can be hot-reloaded
against a running backend.

## 6. Request → event round trip (example: approving a tool)

```
Runtime.request_approval:  approval row(pending) → pending_approvals[id]=Future
                           status="awaiting_approval" → emit approval.requested
                           worker awaits the Future
GUI: ApprovalCard → POST /api/approvals/{id} {decision:"allow", remember:true}
api.py: Runtime.resolve_approval → row approved → future.set_result({decision:"allow", remember:True})
                                   emit approval.resolved
worker: resumes → maybe add_rule → execute_builtin → finish() → message.completed (tool)
```

No polling anywhere: every state transition is an event, and the SPA keeps a single WebSocket.

Next: [Frontend →](10-frontend.md)
