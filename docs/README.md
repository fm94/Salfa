# Salfa documentation

Salfa is a local, cache-first agent framework with a web GUI: you give an agent a task and a
working directory, it reads/edits files and runs commands through tools, and the chat stays
open while you approve actions, steer it mid-run and review every change it made.

There are two documentation sets:

| Set | Audience | Start here |
| --- | --- | --- |
| **[User guide](user/README.md)** | People using Salfa (GUI or CLI) | [Installing & first task](user/01-install-setup.md) |
| **[Architecture & development](architecture/README.md)** | People changing Salfa | [System overview](architecture/01-overview.md) then [The agent core](architecture/02-agent-core.md) |

## The one-paragraph summary

A single Python process (`salfa serve`) runs a FastAPI app that serves the REST/WebSocket API
and the built React GUI from `frontend/dist`. Inside it, the **Runtime** keeps a SQLite database
(`state.db`), a settings manager (`config.yaml` + `.env`), and per-task **TaskSession** workers.
Each worker runs Salfa's own agent loop: it builds a request from a *frozen prompt epoch*
(system prompt + tool schemas) plus the append-only conversation, streams the answer from the
selected provider (OpenAI-compatible chat completions, Anthropic, GitHub Copilot or a test
mock), executes tool calls (possibly pausing for your approval or an answer), and emits
everything over a WebSocket so the GUI can render it live. Memory, skills, workflows and
learnings are plain files under the Salfa home (`~/.salfa` by default) that enter the system
prompt only at epoch boundaries, which is what keeps prompt-cache hit rates high.

```
browser (React GUI) ──HTTP/WS──▶ FastAPI (server/app.py, server/api.py)
                                         │
                               Runtime (runtime.py)
                    ┌────────────────────┼─────────────────────┐
              TaskSession workers    stores (db, memory,   events → WebSocket
              (agent loop, tools)     skills, workflows)        to the GUI
                    │
              Provider clients (OpenAI-compatible, Anthropic, Copilot, Mock)
                    │
              your model API / GitHub Copilot  +  your project directory (tools)
```

## Where things are

- User guides → [`docs/user/`](user/README.md) — including [Complex chats, attachments & inline screenshots](user/14-complex-chats.md)
- Architecture & developer guides → [`docs/architecture/`](architecture/README.md)
- Maintainer: cutting a release → [`RELEASING.md`](RELEASING.md) (versioning, GitHub Actions
  pipeline, release binaries, installers, optional PyPI / code signing) and
  [`../CHANGELOG.md`](../CHANGELOG.md)
- Install / run / README → [`../README.md`](../README.md)
- Code → `backend/salfa/` (Python) and `frontend/src/` (TypeScript/React), tests in
  `backend/tests/` and `e2e/`.
