# Salfa architecture & developer documentation

This set explains how Salfa is put together: the components, how they talk to each other, and
— in detail — the **agent core** (Salfa runs its *own* agent loop; it is not built on
LangChain, LlamaIndex, the OpenAI Agents SDK or any other framework) and everything that is
injected into a model call.

## How it fits together

```mermaid
flowchart LR
    UI["Browser GUI<br/>React 19 + zustand"] -->|"REST /api"| API["FastAPI server<br/>server/api.py"]
    API --> RT["Runtime<br/>runtime.py"]
    RT --> TS["TaskSession worker<br/>one asyncio task per run"]
    TS --> PROV["Provider clients<br/>OpenAI-compatible · Anthropic · Copilot · mock"]
    TS --> TOOLS["Tool executor<br/>shell · read/write/edit · grep/glob · web · memory"]
    TS --> DB[("SQLite state.db<br/>tasks · messages · events · usage")]
    RT --> STORES["File stores<br/>agents · memory · skills · custom tools"]
    TS -->|events| WS["EventBus → WebSocket"]
    WS -->|"live deltas · tool cards · approvals"| UI
    PROV -->|LLM API| LLM[("Model provider")]
    RT --> AUX["Auxiliary calls<br/>title · compaction · reflection"]
```

Each chapter below adds a focused diagram of its own mechanism.

| # | Document | What it covers |
| - | --- | --- |
| 1 | [System overview](01-overview.md) | Goals, design constraints, tech stack, component map, process model, end-to-end request flow |
| 2 | [The agent core](02-agent-core.md) | `TaskSession`, the worker loop, one model step, tool handling, approvals & questions, steering/queue promotion, stop/resume/interrupts, retries, background jobs |
| 3 | [Prompt & context assembly](03-prompt-and-context.md) | The prompt epoch, every system-prompt section and the setting that gates it, the quick-chat prompt, the complex-chat prompt, per-message injected blocks (`<referenced-context>`, `<workflow-status>`, `<attachments>`), multimodal wire conversion (images newest-3 data URLs), cache invariants |
| 4 | [Tokens, usage & compaction](04-tokens-and-compaction.md) | Usage normalisation, cache accounting, cost, the context meter, the auto-compaction algorithm and handoff summary |
| 5 | [Tools](05-tools.md) | Fixed tool schemas (eleven base builtins + workflow plan/update), `tools_for_task` + `web.enabled` gate + quick-chat web-only + complex-chat configured subset, builtin executor (`tools/output.py` spill contract, `tools/repair.py` call repair), **free web access implementation** (`web.py`: ddgs/SearXNG search, SSRF-guarded extractor, HTML→markdown), shell environment, approval policy & previews, the `salfa` CLI bridge, custom YAML tools, MCP manager |
| 6 | [Providers & models](06-providers.md) | The client protocol, OpenAI-compatible client (SSE, reasoning dialects, tool calls, multimodal content parts), Anthropic client (base64 image blocks), Copilot auth/transport, mock provider, registry & discovery, auxiliary routing, error classification |
| 7 | [Memory, skills & learning](07-memory-skills-learning.md) | Memory store (entries, budgets, history), skill store (layout, index, `skill_view`, install, assistant), the manual-only reflection pipeline, apply/undo |
| 8 | [Workflows engine](08-workflows-engine.md) | Task plan document, `workflow_plan` / `workflow_update` tools, auto-advance, added steps, status block, `workflow.updated` events, GUI diagram & timeline |
| 9 | [Server, API & realtime](09-server-api-realtime.md) | FastAPI app, auth, REST route table (incl. attachment upload/blob routes), WebSocket event protocol & event list, SPA serving, boot sequence & CLI |
| 10 | [Frontend](10-frontend.md) | React app structure, store & event handling, streaming/reveal pipeline, tabs & components (complex-chat composer, attachments, inline images), CodeMirror, settings pages, styling |
| 11 | [Persistence](11-persistence.md) | `SALFA_HOME` layout, SQLite schema table by table (incl. `attachments`), config/.env/secrets, files on disk |
| 12 | [Change tracking, review & self-update](12-changes-review-update.md) | Baselines, diff/hunk model, accept/reject, git review service, update pipeline & restart |
| 13 | [Development guide](13-development.md) | Repo layout, running dev servers, tests & e2e harness, checklists for adding tools/providers/settings/events/pages, conventions, pitfalls |
| 14 | [Debugging & observability](14-debugging.md) | Debug capture (`debug.enabled`): capture protocol in provider clients, runtime lifecycle, `debug_log` schema, events/API, the Debug tab, prompt-cache diagnostics with measured numbers, tests, adding capture to a new provider |

## The 60-second version

```
                 ┌────────────────────────────── browser ──────────────────────────────┐
                 │ React 19 + Vite SPA (frontend/src)                                  │
                 │  zustand store ← WS events (lib/ws.ts) · REST via lib/api.ts          │
                 │  TaskView: ChatTab · FilesTab (CodeMirror) · ChangesTab · ReviewTab · WorkflowTab │
                 └───────────────▲──────────────────────────────────┬──────────────────┘
                    WS /ws (JSON events)                    HTTP /api/*  (token auth)
                                 │                                  ▼
┌────────────────────────────────┴────── FastAPI (server/app.py, server/api.py) ─────────────┐
│  REST endpoints  ·  WebSocket fan-out (EventBus)  ·  static SPA (frontend/dist)             │
└───────────────────────────────▲────────────────────────────────────────────────────────────┘
                                │ method calls
┌───────────────────────────────┴──────────────────────────── Runtime (runtime.py) ──────────┐
│  settings (config.yaml/.env) · EventBus · agents · memory · skills · tracker              │
│  sessions: dict[task_id → TaskSession]        background: title, update, baselines        │
│                                                                                             │
│  TaskSession (per task, asyncio.Task)                                                       │
│    _main loop → _step_once → provider.stream_chat → persist message → _handle_tool_call     │
│      approval gate ⇄ pending_approvals futures        ask_user ⇄ pending_questions futures  │
│      execute_builtin (shell/read/write/edit/memory/skill_view/web_search/web_extract)       │
└───────────┬───────────────────────────────┬───────────────────────────────┬────────────────┘
            │                               │                               │
   SQLite state.db                 SALFA_HOME files                 outbound HTTPS
 (tasks, messages, approvals,   (memory/*.md, skills/, tools/,   provider APIs (OpenAI-compat,
  learnings, usage, kv, …)       agents/, memory/, skills/,     Anthropic, Copilot) + web search
                                  snapshots/, bin/)              engines / SearXNG + pages (web.py)
                                                                 + your project files (tools)
```

- **One Python process** (`salfa serve`) runs everything backend-side. No worker queues, no
  broker, no container — the "queue" is an `asyncio.Task` per running task, state is in SQLite
  and plain files under `SALFA_HOME` (default `~/.salfa`).
- **The GUI is a static SPA** built by Vite and served by the same FastAPI app. It holds no
  business state beyond UI preferences; everything else comes from REST + the WebSocket.
- **The agent loop is Salfa's own** (`runtime.py: TaskSession`): ~600 lines that call a
  provider client, persist messages, run tools, pause for approvals, and keep the prompt
  prefix byte-stable so provider prompt caches hit (see [02](02-agent-core.md) and [03](03-prompt-and-context.md)).

## Conventions used in these docs

- Paths like `runtime.py` are relative to `backend/salfa/`; frontend paths to `frontend/src/`.
- Settings keys are the `config.yaml` names (e.g. `context.memory`), next to the GUI label.
- "Task" means a row in `tasks`; "message" a row in `messages`; "event" an envelope broadcast
  over the WebSocket (and optionally stored in `events`).
- Text marked **invariant** describes properties the code relies on — break them and caching,
  the UI or migrations will misbehave.

Continue with [System overview →](01-overview.md)
