# Salfa

**A fast, token-efficient, cache-first coding agent — CLI, web UI and desktop app.**

Salfa is a from-scratch agent framework inspired by [Hermes Agent](https://github.com/NousResearch/hermes-agent): a Python backend runs the agent loop around a frozen, cache-first prompt epoch, and a React GUI (in your browser or as a native Electron desktop window) gives you approvals, steering, full-file hunk review, git inspection, workflows, skills and memory. Steady-state cache hit rates of 99%+ keep long sessions cheap.

**Repository:** [github.com/fm94/Salfa](https://github.com/fm94/Salfa)

![Chat with approval](docs/screenshots/01-chat-approval.png)

| Changes — whole file with hunks inline | Files — editor & syntax highlighting |
| --- | --- |
| ![Changes tab](docs/screenshots/02-changes-review.png) | ![Files tab](docs/screenshots/03-files-code.png) |

| Review — branches, stashes, history | Memory & learning |
| --- | --- |
| ![Review tab](docs/screenshots/04-review.png) | ![Memory page](docs/screenshots/05-memory-learning.png) |

## What you get

- **Cache-first agent loop** — frozen prompt epoch, append-only history, late compaction, a tiny fixed tool schema (`shell`, file tools, `ask_user`, `memory`, `skill_view`, web tools, `subagent`, `workflow_plan`, `workflow_update`) and parallel read-only tool calls.
- **Subagents** — the main agent can delegate self-contained work to fresh, isolated subagent conversations (no parent history re-injection) that return only a concise result. Several run in parallel (default max 3, up to 10, configurable in Settings → Subagents); each new task has an **Enable subagents** checkbox (on by default). Subagents share the task's workspace, agent profile and approval rules, cannot ask the user or nest, and their usage is tracked under a **Subagents** purpose.
- **Approvals & steering** — Manual / Auto / YOLO approval modes with exact command or diff previews; queue follow-ups or steer the running turn; every task runs in its own background worker.
- **Changes review** — pick a changed file on the left and see the **whole file** with each hunk inline; accept or reject per hunk or per file (rejected hunks are reverted on disk). Git control stays out of the way, with a separate Review tab for branches, stashes and history.
- **Files, search & quick open** — tabbed CodeMirror editor, project-wide search (`Ctrl+Shift+F`), fuzzy quick open (`Ctrl+Shift+P`), workspace folders and `@file#symbol` references.
- **Task states, PRs & workspace branches** — mark tasks Active / Done / Abandoned with distinct sidebar icons and colours; attach PR links per workspace repository; see the current branch of every workspace folder (with GitHub link and dirty count) in the status-bar dropdown.
- **Live workflow plan & statistics** — the agent plans each task with `workflow_plan`, updates steps as it executes (green when done), adds later steps with an *Added later* badge, and the Workflow tab shows the full timeline; Settings → Statistics aggregates tokens, cache rate, cost, models, purposes and task/learning counts per period.
- **Two modes — quick chats and tasks** — quick chats stay context-free with only web search/extraction and support image/file attachments; tasks keep a workspace, agent tools, the workflow plan and change-review/PR machinery, plus a real xterm.js terminal with tab completion inside the task view.
- **Image, file & screenshot support in chat** — the composer paperclip opens *Insert image* / *Insert file* (paste/drop also work) in quick chats and tasks; images go to the model as native multimodal parts, text files are inlined into the message; `MEDIA:/path` answers and screenshot paths from tools render inline in the transcript. User prompt bubbles have a copy icon, and files in the Files tab have a right-click menu (rename, duplicate, copy path/contents, delete).
- **Agents, providers & manual learning** — OpenAI-compatible / Anthropic / GitHub Copilot endpoints (CommandCode with zero data retention by default), per-purpose auxiliary models, skills, memory and reflection **only when you ask** (Learn now).
- **Self-update everywhere** — desktop app, standalone binaries and wheels check the latest GitHub Release, verify checksums and update in place; git checkouts pull, rebuild and restart.
- **Native desktop app** — Electron shell with a frameless window on every platform; the app draws its own minimize/maximize/close chrome and the bundled binary starts its own local backend with the SPA loading the injected local token.
- **Multi-server** — keep the local backend plus any number of remote Salfa servers: add them in Settings → Backend, switch the default from the sidebar chip, and pick the server per new task (agents, models and folders load from it); quick chats always use the local server. Everything lives in `~/.salfa`; remote access uses a token.

More detail lives in the [User guide](docs/user/README.md) and the [Architecture docs](docs/architecture/README.md).

## Install

Get the installer or binary for your platform from the **[Releases page](https://github.com/fm94/Salfa/releases)**.

### Desktop app (Windows, macOS, Linux)

| Platform | Installer | On first launch |
| --- | --- | --- |
| Windows x86_64 | `Salfa-Setup-<version>.exe` | SmartScreen → *More info → Run anyway* |
| macOS Apple Silicon | `Salfa-<version>-arm64.dmg` (or `.zip`) | Drag `Salfa.app` to Applications, then clear quarantine once: `xattr -dr com.apple.quarantine /Applications/Salfa.app` (or System Settings → Privacy & Security → *Open Anyway*) |
| Linux x86_64 | `Salfa-<version>-amd64.deb` or `Salfa-<version>-x86_64.AppImage` | `sudo apt install ./Salfa-*.deb` adds the applications-menu entry; AppImage: `chmod +x Salfa-*.AppImage && ./Salfa-*.AppImage` |

The desktop app starts the bundled backend on a free local port, opens Salfa in its own window (Start menu / dock / taskbar) and stops the backend when you close it. The CLI and browser UI keep working against the same `~/.salfa`.

### CLI binary (one line, no Python or Node needed)

```bash
# Linux x86_64 / macOS (Apple Silicon)
curl -fsSL https://github.com/fm94/Salfa/releases/latest/download/install.sh | sh
salfa serve              # -> http://127.0.0.1:8788
```

```powershell
# Windows (PowerShell) — installs to %LOCALAPPDATA%\Programs\Salfa and adds it to PATH
irm https://github.com/fm94/Salfa/releases/latest/download/install.ps1 | iex
salfa serve
```

If PowerShell refuses a downloaded `install.ps1` (“not digitally signed” / scripts disabled), use the one-liner above, double-click `install.cmd` from the release, or run `powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1`.
Manual download: `chmod +x salfa-*`, on macOS run `xattr -d com.apple.quarantine ./salfa-macos-arm64`, then `./salfa-… serve`. (Intel Macs: use the wheel or install from source.)

### Python package (wheel, Python 3.11+)

The wheel bundles the backend, web UI and built-in skills; download `salfa-<version>-py3-none-any.whl` (or the `.tar.gz` sdist) from the latest release:

```bash
pip install salfa-<version>-py3-none-any.whl
salfa serve
```

### From source (git clone)

```bash
git clone https://github.com/fm94/Salfa.git salfa && cd salfa
./scripts/install.sh        # Linux/macOS: creates backend/.venv, installs salfa, builds the UI
./scripts/run.sh            # -> http://127.0.0.1:8788
```

On Windows PowerShell use `.\scripts\install.ps1` then `.\scripts\run.ps1`. Manual steps (venv, editable install, UI build), remote-backend setup and first-run provider configuration are in [Install & setup](docs/user/01-install-setup.md).

## Development

Prerequisites: Python 3.11+ (3.12/3.13 recommended), Node.js 20+ and git.

```bash
# backend + web UI
./scripts/install.sh                                  # venv + editable install + UI build
backend/.venv/bin/salfa serve --port 8788             # terminal 1 -> http://127.0.0.1:8788

# frontend dev server with hot reload (proxies /api and /ws to :8788)
cd frontend && npm run dev                            # terminal 2 -> http://127.0.0.1:5173

# checks
env -u PYTHONPATH backend/.venv/bin/python -m pytest backend/tests -q    # 299 tests
ruff check backend --output-format concise
cd frontend && npm run typecheck && npm run build
cd e2e && npx playwright test                         # 57 Playwright specs, isolated backend + git fixture

# builds (see docs/RELEASING.md)
./scripts/build-release.sh --binary                   # standalone binary -> dist-bin/
./scripts/build-desktop.sh                            # desktop installers -> desktop/dist/
```

After `npm run build`, copy `frontend/dist` to `backend/salfa/web_dist` before serving the UI from the Python backend. Repo conventions live in [AGENTS.md](AGENTS.md); the full layout and how to extend Salfa (custom tools, MCP, providers, backend events) are in the [development guide](docs/architecture/13-development.md).

## Documentation

- **[User guide](docs/user/README.md)** — install & first task, tasks & chat, quick chats, attachments & inline screenshots, files/editor/changes/review, workspace folders & @refs, workflows, agents/providers/models, skills/memory/learning, tools & MCP, settings reference, shortcuts & phone UI, troubleshooting, debugging.
- **[Architecture & developer docs](docs/architecture/README.md)** — agent core, prompt epochs, tokens & compaction, tools, providers, memory/skills/learning, workflows, server & realtime API, frontend, persistence, changes/review/update, development, debugging.
- **[Docs index](docs/README.md)** · **[Changelog](CHANGELOG.md)** · **[Releasing](docs/RELEASING.md)**

## Credits & license

Salfa borrows ideas — and the memory/skill formats — from [Hermes Agent](https://github.com/NousResearch/hermes-agent) and Anthropic's Agent Skills convention, but is an independent implementation.

MIT licensed. See [LICENSE](LICENSE).
