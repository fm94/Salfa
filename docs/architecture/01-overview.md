# 1. System overview

## Goals and constraints

| Goal | How the architecture serves it |
| --- | --- |
| **Token-efficient / high prompt-cache hit rate** | The system prompt and the tool schema list are frozen per *prompt epoch* and never edited mid-conversation; the operating rules are kept compact (OpenCode-style, ~9.8 KB default task prompt; no tool schema definitions inside it); conversation messages are append-only; anything volatile (memory, selected skills, standards, workflow plan, workspace) is stamped at epoch start; per-message extras (`<referenced-context>`, `<workflow-status>`, `<attachments>`) are appended to the *new* user message, never inserted into the history; the tool schema set is small and fixed (13 core builtins including `vision_analyze`, web tools while enabled, optional `subagent`, optional `workflow_plan` / `workflow_update` only while the task's Workflow toggle is on; quick chats use only the two web tools plus `skill_view` when skills are selected); MCP/custom tools go through the `salfa` CLI instead of being schemas. |
| **Own agent loop, no framework** | `runtime.py` implements the loop directly on top of provider clients (`providers/*`). This gives control over the exact wire bytes (prefix stability), reasoning passthrough (`reasoning_content` echo), approvals, steering, streaming, usage/cache accounting and error retries — things third-party loops abstract away or fight against. |
| **Streaming and parallelism** | Each running task is an `asyncio.Task` (`TaskSession`) with its own provider stream; independent tool calls in one model step (read-only, `vision_analyze`, `subagent`, approval-free `shell`) run concurrently via `asyncio.gather`, with rows persisted in call order; long commands run as tracked background jobs (`shell(background: true)` or foreground-timeout adoption) and deliver `<background-result>` completion notices; events are fanned out over one WebSocket per browser tab; SQLite WAL + a single event loop make concurrent tasks simple and safe. |
| **Local-first, portable** | One Python package, state in `SALFA_HOME` (plain files + SQLite), GUI served from `frontend/dist`. Linux, macOS and Windows (shell tool uses PowerShell on win32). |
| **Extensible** | Provider presets + discovery, custom YAML tools, MCP servers, skills, workflows, agents, settings — all data-driven and stored in files the user can edit. |
| **Maintainable** | Small modules with one responsibility each, pure helpers (`agent/context.py`, `agent/prompt.py`, `agent/refs.py`, `agent/think.py`, `attachments.py`, `tool_sets.py`, `web.py`, `diffutil.py`, `changes.py`, `review.py`, `workflow.py`, `pricing.py`, `tools/output.py`, `tools/repair.py`, `stt.py`, `local_tls.py`), Pydantic settings, and 337 backend tests + 66 Playwright e2e specs. |

## Tech stack

| Layer | Choice | Notes |
| --- | --- | --- |
| Backend language | Python **3.11+** | `backend/pyproject.toml`, package `salfa`, console script `salfa`. |
| HTTP server | **FastAPI** + **uvicorn[standard]** | `server/app.py` builds the app; `cli.py: serve` runs it. |
| HTTP client | **httpx** (async, streaming) | One client class per provider type; `AsyncBaseTransport` injectable for tests. |
| Settings | **Pydantic v2** + **PyYAML** | `config.py`: `Settings` tree ↔ `config.yaml`; secrets in `.env`. |
| Storage | **SQLite** (WAL) via stdlib `sqlite3` | `db.py`: one class, idempotent migrations. |
| MCP | official **`mcp`** SDK | `mcp/manager.py`: stdio + streamable HTTP transports. |
| Frontend | **React 19** + **TypeScript** + **Vite** | `frontend/`, builds to `frontend/dist` (served by FastAPI). |
| GUI state | **zustand** store (`lib/store.ts`) | One store, events from WS reduce into it. |
| Editor | **CodeMirror 6** (`@codemirror/*`, `@codemirror/search`) | `components/CodeView.tsx`. |
| Markdown | **react-markdown** + `remark-gfm` + `rehype-highlight` | Streaming-aware in `tabs/chat/Markdown.tsx`. |
| Icons | **lucide-react** | |
| Tests | **pytest** (+ `pytest-asyncio`), **Playwright** | `backend/tests/` (337), `e2e/` (66). |

No ORM, no state framework on the server, no build step for the backend.

## Source layout

```
backend/salfa/
├── cli.py, cli_boot.py        `salfa serve|version|doctor|tool|skill`; shared runtime boot
├── config.py                  Pydantic settings tree, SettingsManager (load/patch/secrets)
├── paths.py                   SALFA_HOME layout (Paths dataclass)
├── db.py                      SQLite schema + DAO (tasks, messages, approvals, questions, …)
├── runtime.py                 Runtime + TaskSession (the agent core), workspace tools, refs, events, usage/cost accounting, attachment storage/image harvesting
├── attachments.py             upload validation (base64/size/mime sniffing), filename sanitization, text/PDF/Office extraction, `<attachments>` block, MEDIA/tool image-ref scanning
├── tool_sets.py               shared builtin tool name sets (`WEB_TOOL_NAMES`, `WORKFLOW_TOOL_NAMES`)
├── pricing.py                 models.dev pricing catalog (CommandCode / Copilot cost estimates, 24 h cache)
├── events.py                  EventBus (subscriber queues + persistence hook)
├── approval.py                needs_approval policy, remember rules, previews helpers (with runtime)
├── auxiliary.py               auxiliary routing (title / compaction / reflection / vision)
├── agents.py                  Agent profiles (markdown files in agents/)
├── memory/store.py            MEMORY.md / USER.md store with budgets + history
├── skills/store.py, assist.py skills store (+ builtin_skills/), skill-creator assistant
├── workflow.py                task plan helper: create/update/validate/render (no file store)
├── changes.py, diffutil.py    per-task baselines, diffs, hunks, accept/reject
├── review.py                  git review (status, working diff, branch compare, stashes, commits)
├── stt.py                     local dictation model manager (pinned TinyASR English model + Silero VAD download, SHA-256 verify, status)
├── local_tls.py               automatic local HTTPS for non-loopback binds: private CA + RSA-2048 leaf (hostname/all-IP SANs), leaf renewal, /tls helpers
├── update.py                  self-update (git ff / GitHub Releases desktop installer + legacy binary/wheel, install, build, restart)
├── presets.py                 provider presets (+ model defaults heuristics)
├── util.py                    ids, hashing, token estimates, atomic writes, truncation
├── agent/
│   ├── prompt.py              system prompt assembly, standards loader, quick + subagent prompts
│   ├── context.py             build_chat_request, tools_for_task, to_wire_internal (native images), token estimates, context snapshot
│   ├── subagent.py            fresh delegated child conversations (parallel batch, approvals, result cap, usage)
│   ├── compact.py             compaction planning + summary call
│   ├── learning.py            reflection: proposals, apply, undo
│   ├── refs.py                @file / @file#symbol parsing, symbol index, block extraction
│   └── think.py               inline <think> stream splitter
├── providers/
│   ├── base.py                ChatRequest, ProviderConfig, ProviderError, usage, cost, error classification
│   ├── openai_compat.py       OpenAI-compatible streaming client + reasoning dialects
│   ├── anthropic.py           Anthropic Messages streaming client
│   ├── copilot.py             GitHub device flow, Copilot token exchange, CopilotClient routing
│   ├── responses.py           OpenAI Responses API streaming client (Copilot Responses-only models)
│   ├── mock.py                deterministic test provider (mock:… directives)
│   └── registry.py            get_client, model resolution, discovery
├── tools/                     schemas.py (fixed tool defs), executor.py (builtins), vision.py (image loading/PPM→PNG), output.py (head+tail cap + spill), repair.py (call repair), custom.py (YAML tools)
├── web.py, web_worker.py      free web access: ddgs/SearXNG search, SSRF-guarded extractor, HTML→markdown
├── server/                    app.py (FastAPI app, WS, terminal WS, SPA), api.py (all REST handlers), terminal.py (POSIX PTY / Windows ConPTY shell sessions for the task terminal)
├── builtin_skills/            6 read-only SKILL.md packages
└── tests → backend/tests/     337 pytest tests
frontend/src/
├── main.tsx, App.tsx          entry; app shell, mobile bar (← back on phones → home list), routing between home / task view / pages
├── lib/                       types.ts, api.ts (fetch + token), ws.ts, store.ts (zustand), format.ts, settings.ts, langs.ts, attachments.ts (authenticated blob URL cache/download)
├── components/                ui.tsx, Sidebar, Landing, HomeScreen, NewTaskDialog, DirBrowser, ModelPicker, CodeView, QuickOpen, DiffView, StatusBar, ChipSelect, SalfaMark, AttachmentView (inline images/files), TerminalPane (collapsible task terminal)
├── tabs/                      TaskView, ChatTab, FilesTab, ChangesTab, ReviewTab, WorkflowTab, chat/{Composer, ApprovalCard, QuestionCard, ToolCard, Markdown, useSmoothText}
├── pages/                     ToolsPage, McpPage, AgentsPage, SkillsPage, MemoryPage, SettingsPage, settings/{ProvidersSettings, StatsSection, UpdateSection}
└── styles/                    tokens.css, base.css, shell.css, chat.css, tabs.css, pages.css, dialogs.css, features.css
e2e/                           Playwright config, start script + fixture repo, tests/app.spec.ts (66 specs)
scripts/                       install.sh, run.sh, install.ps1, run.ps1, build-release.sh, build-desktop.sh, smoke-desktop.mjs, bump_version.py
packaging/                     PyInstaller entry.py + salfa.spec for standalone binaries
desktop/                       Electron shell (main.js) + electron-builder config + build/ icons (bundles the standalone binary)
.github/workflows/             ci.yml (tests + Linux desktop build check), release.yml (tag v* → desktop installers for Linux/Windows → GitHub Release), release-macos.yml (macOS dmg, non-blocking)
```

## Component responsibilities

| Component | Lives in | Responsibility | Depends on |
| --- | --- | --- | --- |
| **Paths** | `paths.py` | Resolve `SALFA_HOME` and every file/dir path | env |
| **SettingsManager** | `config.py` | Load/validate/patch settings; merge `.env` secrets; expose provider configs | PyYAML, `.env` |
| **Database** | `db.py` | All SQL; returns plain dict rows; JSON columns decoded | SQLite |
| **EventBus** | `events.py` | Publish events to subscriber queues; persist persistent events | Database |
| **Runtime** | `runtime.py` | Wires everything; owns stores (`agents`, `memory`, `skills`, `tracker`, `review`, `mcp`, `tools_custom`); sessions; workspace/search ops; task plans/PRs/lifecycle/branches; prompt epoch; refs; task CRUD; approvals/questions; title & reflection helpers; stats; update | all stores, providers |
| **TaskSession** | `runtime.py` | The agent loop for one task (see 02) | Runtime, providers, tools |
| **auxiliary / providers.registry** | `auxiliary.py`, `providers/` | Pick the model for a purpose; instantiate and call a provider client | SettingsManager |
| **Prompt builder** | `agent/prompt.py` | Compose the frozen system prompt from agent + settings + snapshots | stores (read) |
| **Context builder** | `agent/context.py` | Turn stored rows into a `ChatRequest`; tool list; token estimates | db, agents |
| **Compaction** | `agent/compact.py` | Plan and perform a compaction (aux call) | db, auxiliary |
| **Subagents** | `agent/subagent.py` | Fresh isolated child conversations, parallel batch limit, parent-task approvals, result cap, usage under `subagent` | Runtime, providers, tools, approval |
| **Learning** | `agent/learning.py` | Reflection prompt, apply/undo learnings | db, memory, skills, auxiliary |
| **Change tracker** | `changes.py` | Baselines, diffs, hunks, accept/reject | git, db, snapshots |
| **Review** | `review.py` | Git status/branches/stashes/commits diffs | git |
| **Update** | `update.py` | Check & apply self-update (git pull / desktop installer status + legacy releases), restart backend | git, subprocess, GitHub API |
| **Attachments** | `attachments.py`, `runtime.py` | Sniff/validate uploads, extract text, store blobs under `<home>/attachments/<task>/`, build `<attachments>` blocks, harvest MEDIA/tool-result images into `meta.images`, serve authenticated blobs | filesystem, db |
| **Server** | `server/app.py`, `api.py` | Auth, REST, WebSocket, static SPA | Runtime |
| **GUI store** | `lib/store.ts` | Client state: tasks, details, pending approvals, websocket events | api, ws |
| **GUI views** | `tabs/*`, `pages/*` | Chat, Files/editor, Changes, Review, Workflow; Tools/MCP/Agents/Skills/Memory/Settings | store, api |

## Process model

- **Backend**: one process, one asyncio event loop.
  - FastAPI handles requests and the WebSocket.
  - Each running task has an `asyncio.Task` (`TaskSession._main`) stored in
    `Runtime.sessions[task_id]`; it lives across turns (the worker stops when the turn is done
    and is restarted by the next `send_message`).
  - Blocking bits (`git`, file search, snapshots, previews) are pushed to threads with
    `asyncio.to_thread`.
  - SQLite calls are synchronous and quick; they run on the loop (one writer, no contention).
  - Small background tasks: title generation, reflection, self-update — tracked in
    `Runtime._bg` / `_reflections`, cancelled on shutdown.
- **Browser**: one SPA; one WebSocket per tab (`/ws`, token sent via WebSocket subprotocol). Multiple tabs/devices can
  connect; each gets every event (fan-out). Reconnecting triggers a REST resync.
- **CLI**: `salfa serve` starts the backend; `salfa tool …` / `salfa skill …` run as separate
  short-lived processes (the agent's shell uses `salfa tool …`, which talks HTTP to the
  running server; `salfa skill …` edits the skills folder directly).
- **No daemons**: nothing runs when `salfa serve` is not running (no cron, no watcher).

## End-to-end flow: one user message

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser (store.ts)
    participant S as FastAPI api.py
    participant R as Runtime
    participant W as TaskSession worker
    participant P as Provider client
    participant T as Tool executor
    participant D as SQLite + files
    B->>S: POST /api/tasks/{id}/messages {text}
    S->>R: send_message()
    R->>D: insert active user message, status=running
    R-->>B: WS task.updated, message.created
    R->>W: start() worker task
    W->>D: load frozen epoch + active messages
    W->>P: stream_chat(request)
    P-->>W: reasoning/text deltas + done(usage)
    W-->>B: WS message.delta (throttled)
    W->>D: assistant message + usage_log
    W->>T: tool calls (parallel reads / serial barriers)
    T-->>W: tool results
    W->>D: tool messages (+ files.changed)
    W->>P: next step with tool results
    W-->>B: WS message.completed, run.finished (idle)
    W->>R: after_worker (schedule reflection)
```

```
1. GUI composer → POST /api/tasks/{id}/messages {text}
2. api.py → Runtime.send_message(task_id, text, mode?)
     • macro-expands @refs: appends <referenced-context> to the text (meta.refs)
     • appends <workflow-status> tail when workflow planning is enabled and the task has a plan (text stored expanded)
     • if the task is running and mode=steer  → store inactive message (meta steer/pending) → WS
     • if the task is running and mode=queue  → store inactive message (meta queued) → WS
     • otherwise (idle) → store active user message → status running → WS task.updated
       → schedule title generation (first message, title_source=auto)
       → TaskSession.start()
3. TaskSession._main:
     promote pending steers → tail            (cache-safe: new rows appended, old inactive rows deleted)
     last active message is a user/tool message? → _step_once
4. _step_once:
     a. compaction check (context_snapshot.auto_compact) → maybe compact_task()
     b. resolve provider/model → build_chat_request(task, agent, active messages)
        = system_prompt(epoch) + wire messages + tool schemas + effort
     c. client.stream_chat(model, req): SSE chunks → "reasoning"/"text"/"done" events
        → ThinkSplitter splits inline <think> blocks → WS message.delta {stream_id, channel, delta}
     d. on done: normalize tool calls; persist assistant message (content, reasoning, tool_calls,
        usage, meta{finish_reason, latency_ms, provider_id, model, stream_id}); WS message.completed;
        record_usage() → task totals + usage_log
     e. for each tool call → _handle_tool_call:
        approval gate (maybe WS approval.requested + await user) → execute_builtin or CLI bridge
        → persist tool message (ok, content output) → WS message.completed
        → if the tool touched files: emit files.changed
5. _main loops: after tools, the next step calls the model again with the tool results.
   When the model answers without tool calls and nothing is queued → status idle → run.finished
   → schedule reflection (per settings) → WS to GUI → status bar / chat update.
```

The GUI receives every step as events and updates the chat live (streaming reveal, tool cards,
approval cards); the Files/Changes tabs refresh on `files.changed`; the status bar is derived
from the task's `last_usage`/`context_snapshot`.

## End-to-end flow: GUI startup

1. `GET /` → FastAPI serves `frontend/dist/index.html`; for **loopback** peers with a
   **loopback Host header** it injects a CSP-nonce'd `window.__SALFA_TOKEN__` script (so local
   use needs no sign-in); remote requests and non-loopback Hosts get the plain page and the SPA
   shows a token sign-in screen (token also accepted as `#token=…` in the URL or pasted by the
   user; stored in `localStorage`).
2. SPA boots (`main.tsx`): `configureApi(token)` → `GET /api/meta`, `/api/settings`,
   `/api/agents`, `/api/tasks`, `/api/stats` …; opens `/ws` with `Sec-WebSocket-Protocol:
   salfa, <token>` (query-token fallback for tokens browsers reject as subprotocol).
3. Events received over WS are reduced into the zustand store; opening a task fetches
   `GET /api/tasks/{id}` (task + messages + pending approvals/questions + live stream snapshot).
4. Every user action is a REST call; its effects come back as events (plus the HTTP response
   for immediate feedback).

## Design decisions worth knowing

- **Prompt epochs instead of dynamic prompts** — see [03](03-prompt-and-context.md). It is the
  single most important architectural choice for the cache rate.
- **Own message store with `active` flag** — the transcript shown to the user can contain
  inactive rows (queued messages, compacted head, deleted pending messages) while the model
  only sees `active=1` rows in `seq` order. Compaction and promotion both work by flipping
  `active` and appending, never by rewriting history.
- **Reasoning kept separately** — `messages.reasoning` is stored in full and (for DeepSeek-style
  providers, when tools are present) echoed back as `reasoning_content`, as those APIs require
  for tool calling with thinking mode. The echoed text is bounded to a head+tail window
  (`clip_reasoning_for_replay`, ≤1,600 chars) so prior chain-of-thought stays out of the
  per-request token bill while the UI keeps the full reasoning.
- **Fixed tool set + CLI bridge** — keeps cache & tokens lean and approvals uniform (any
  `salfa tool call …` is a shell command).
- **Files vs DB** — anything a human might want to edit or version (memory, skills, agents,
  custom tools, config) is a file; anything transactional (tasks, messages, approvals,
  task plans/PRs/lifecycle columns, learnings, usage) is in SQLite.
- **Secret handling** — provider keys live only in `.env` (`SALFA_<PID>_API_KEY`), referenced
  from `config.yaml` as `${…}`; the API never returns them (only `api_key_set`). `.env` and
  `token`/`state.db` are `0600` inside a `0700` home directory, and `.env` values are resolved
  on demand rather than copied into `os.environ`, so spawned processes do not inherit every
  configured key by accident.
- **Everything testable** — provider clients accept an httpx transport; the mock provider has
  deterministic directives; the e2e suite boots its own backend on an isolated `SALFA_HOME`.

Next: [The agent core →](02-agent-core.md)
