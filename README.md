# Salfa

**A fast, token-efficient, cache-first coding agent — with a beautiful web GUI.**

Salfa is a from-scratch agent framework inspired by [Hermes Agent](https://github.com/NousResearch/hermes-agent): a Python backend that runs the agent loop and a React GUI that can live on the same machine or connect to a remote backend. It is built around one obsession — **prompt-cache efficiency** — so long sessions stay cheap (steady-state cache hit rates of 99%+), while giving you a first-class interface for approvals, steering, hunk-by-hunk change review, git inspection, skills and memory.

**Repository:** [github.com/fm94/Salfa](https://github.com/fm94/Salfa)

![Chat with approval](docs/screenshots/01-chat-approval.png)

## Documentation

- **[User guide](docs/user/README.md)** — installing, using every feature (tasks & chat, quick chats, files/editor/search, workspace folders & @refs, workflows, agents/providers, skills/memory/learning, tools & MCP, settings reference, shortcuts & phone UI, troubleshooting).
- **[Architecture & developer docs](docs/architecture/README.md)** — how the whole thing is put together: the custom agent core, prompt/context injection per epoch, tokens & compaction, tools, providers, memory/skills/learning, the workflows engine, server/API/WebSocket, frontend, persistence, change tracking & self-update, development guide.
- **[Docs index](docs/README.md)**

## Highlights

- **Cache-first agent loop** — a frozen "prompt epoch" (system prompt + tool schemas) reused byte-for-byte, strictly append-only history, late compaction, and frozen memory/skill snapshots. DeepSeek reasoning (`reasoning_content`, thinking effort, cache hit/miss usage) is first-class. The header **effort chip** changes the task's **reasoning effort mid-chat** without breaking the cached prefix (it's only a request parameter).
- **Tiny fixed tool schema** — 11 function tools (`shell`, `read_file`, `write_file`, `edit_file`, `grep`, `glob`, `ask_user`, `memory`, `skill_view`, `web_search`, `web_extract`; the web pair follows Settings → Web access). `shell` is bash on Linux/macOS and PowerShell on Windows. Everything else (MCP servers, custom tools) is reached through the `salfa` CLI bridge, so the prompt stays small and stable.
- **Free web search & page reading** — `web_search` runs keyless metasearch (DuckDuckGo, Brave, Startpage, … through the `ddgs` package, isolated in a hard-capped subprocess) with an optional self-hosted **SearXNG** fallback; `web_extract` fetches up to 5 pages and turns them into clean readable markdown (stdlib parser, no third-party reader), truncated head+tail with a clear footer. Both are read-only and never ask for approval; a strict SSRF guard blocks private/internal addresses and cloud-metadata endpoints on every redirect hop. No API keys anywhere — backed by a prompt rule telling the agent when to search and cite URLs, and switchable in Settings → Agent & compaction → Web access.
- **Parallel tasks** — every task has its own worker. Switch tasks while one is working; the sidebar shows a spinner while it runs, a "done" marker and an unread dot when it finishes in the background.
- **Steering and queueing** — while the agent is working, send a follow-up either *queued* (runs after the current turn) or as a *steer* (injected at the next step of the current run). Pending messages are visible chips you can promote or remove.
- **Approvals with three modes** — *Manual* (everything asks), *Auto* (reads run freely, edits/commands ask), *YOLO* (everything allowed). Approval cards preview the exact command, diff or replacement; "Always allow" rules are managed in Settings.
- **Changes tab** — every file the agent touches is diffed against the task's start state (git baseline or snapshot for plain folders). Accept or reject **individual hunks** or whole files; rejected hunks are reverted on disk.
- **Review tab (SourceTree-style)** — pick any repo folder; see the working copy, compare two branches, browse stashes and commit history, click any file for its diff.
- **Files tab — tabs, editor and search** — open several files as **tabs** (per-tab Code/Diff mode and unsaved draft, dirty dot, middle-click close); the tree stays beside the editor and **follows the active file** (expands its folders, scrolls to it, highlights it). CodeMirror 6 editor with VS Code–style syntax colours, editable text files (`Ctrl+S` saves straight to disk, unsaved badge, discard/reload, warning if the file changes on disk underneath you), changed files in diff mode. **In-file find** (`Ctrl+F`, with replace and match-case/regex/word options), **project-wide text search** (`Ctrl+Shift+F`, case/word/regex toggles, results grouped by file, click to jump to the line) and **quick open** (`Ctrl+Shift+P`, fuzzy file-name search, arrows + Enter) work like VS Code.
- **Transcript detail (verbosity)** — each turn collapses its intermediate work into **one collapsible thinking section** between your question and the final answer (all rounds: reasoning, narration and tool cards with their results). *Settings → Appearance → Chat transcript* switches what it holds: **Everything** (default: reasoning + tool cards), **Answers + thinking** (reasoning of all rounds; tool cards summarised as a `tools: …` line) or **Answers only** (no thinking section). Approvals, questions, errors and your messages are always shown.
- **Smooth streaming chat** — provider deltas are coalesced (~20 ms) and the live bubble reveals text at a steady pace: slow streams appear as they arrive, while a single big burst still types itself out (the reveal adapts to catch up in ~0.5 s and finishes seamlessly on the completed message). Markdown is rendered block-by-block while streaming (finished blocks are memoised, a code fence stays plain until it closes) so long answers stay fluid. **Thinking is shown in the turn's collapsed “Thought · N rounds” bar** — click it to expand every round (smaller, dimmer text, tool cards); `<think>…</think>` blocks inlined by gateways are split into the same reasoning channel, and reasoning-only phases show a “Thinking…” indicator.
- **Quick chats** — a lightning-fast conversation with *only* a system prompt (editable in Settings → Context): no workspace, memory, skills or AGENTS.md — but it keeps **web search and page reading** (`web_search` / `web_extract`, when Web access is on), so you can ask about current information. Listed separately in the sidebar; doesn’t touch a project.
- **Debug tab** — flip *Settings → Agent & compaction → Debug* on and every model call of a task is captured: the **exact request** (system prompt with all injected context, full history, tool schemas, effort; API keys redacted), the assembled response/usage/errors and the **raw stream events**, in a per-task Debug tab with copy & clear. The go-to tool for “what did the agent actually see?” and for checking prompt-cache numbers (see [Debugging](docs/user/13-debugging.md)).
- **Workspace folders (no parent folder)** — the New-task dialog adds the folders you pick as the workspace (one per repo, first one is *main*); the Files tab lists exactly those folders, not their parent. They are listed in the agent’s Location block and every file tool (`read_file`, `write_file`, `edit_file`, `grep`, `glob`) and shell `workdir` can reach every workspace folder (`<folder>/…` or absolute paths), `grep`/`glob` search all of them by default, they’re browsable via the root switcher, searched by Ctrl+Shift+F and quick open, and referenceable with @mentions.
- **@ references in chat** — type `@` in the composer to pick a file, then `#` to pick a function/class (`@src/math.js#sub`). Picks are fuzzy-filtered from the workspace index; on send the referenced file content (or the exact symbol block for `#symbol`) is appended to the message so the agent sees it — the UI shows compact ref chips instead of raw text.
- **Context injection controls** — every block Salfa injects into the system prompt (identity, agent profile, operating rules, environment, location/workspace, AGENTS.md standards, memory snapshot, skill index) can be toggled in Settings → Context & learning, plus free-text *custom instructions* appended to every task.
- **Workflow tab** — design stage graphs on a canvas: drag nodes from a palette of premade stages (Plan, Research, Implement, Build, Test, Fix, Review, Document, Refactor, Deploy, plus a skill stage), connect them, label nodes (e.g. *Implement project 1 → Build → Implement project 2 → Build → Test*), and save/reuse workflows. The premade **Default** workflow is a single *Implement* node — one step that just does what you asked — and sits first in the list. Click a node’s pencil (or double-click it) for the **node editor**: label, stage switcher and a jump into the stage definition. Creating stages is easy (name + instructions or a skill reference). Bind a workflow to a task and the plan is injected into its system prompt; the agent calls `workflow_complete` as it finishes each stage, nodes turn green/next-highlighted in the tab, and the tab badge shows progress. No workflow bound → the agent ignores it entirely.
- **Skill creator assistant** — Skills → *Create with assistant*: chat with a focused assistant that asks what it needs and drafts a complete `SKILL.md`; load the draft into the editor or save it directly.
- **GitHub Copilot provider** — add a Copilot provider and sign in with GitHub’s device flow (no API key to paste); Salfa exchanges the GitHub token for a short-lived Copilot API token, lists your Copilot models with *Discover models* and chats through them. Tokens are stored in `~/.salfa/.env`, never in `config.yaml`.
- **Phone-ready UI** — below 860 px Salfa opens on a clean **home screen** listing your quick chats and tasks (New task / Quick chat, search, tap to open); pages (Tools, MCP, Agents, Skills, Memory, Settings) sit behind one grid-icon sheet so the main screen stays uncluttered, and a ← back button in the top bar returns to the list. Tabs scroll horizontally, the composer uses a 16 px input, Files/Review/Workflow panels stack, modals fit the viewport — tasks and quick chats both work on a phone.
- **Session cost and cache state in the status bar** — every task and quick chat shows its running cost (also per answer in the chat meta line when the provider reports it). The figure is the provider's own per-request cost where the API has one (**GitHub Copilot**: `copilot_usage.total_nano_aiu`; OpenAI-compatible gateways: `usage.cost`), otherwise an estimate from the model's `pricing` in Settings → Providers, or from the provider's model catalog on **models.dev** (**CommandCode** prices per model there, refreshed daily and cached) — `—` when nothing is known. Next to the cache hit rate, a **cache cold / cache hot** flag reports the conversation's last call (cold = no cached prefix yet, hot = the prompt prefix was served from the provider's cache); the per-answer meta line no longer repeats the cache percentage.
- **Agents** — a name, a soul (markdown instructions), and a small config: model, reasoning effort, approval default, built-in/custom tools, MCP servers, skills, memory on/off. The prompt rules push the agent to batch independent tool calls and reach answers in few steps.
- **Agent loop built for SWE tasks** — the from-scratch loop (`runtime.py`) follows the state of the art of OpenCode, mini-swe-agent and Hermes Agent: dedicated `grep`/`glob` tools and paged `read_file` (OpenCode's file trio), fuzzy-tier `edit_file` (CRLF, typographic quotes, trailing whitespace, pasted line-number prefixes, closest-line hints, already-applied no-op), head+tail output caps that spill the full text to a file, non-interactive shell env defaults (`PAGER=cat`, `GIT_TERMINAL_PROMPT=0`, …), and a stateless shell with a `workdir` argument. **Parallel read-only tool calls** run concurrently in one step (writes/shell/approvals stay sequential barriers, results persisted in call order), common **tool-call aliases/argument coercions** are repaired with a visible note, a **repeated-call guardrail** warns then blocks identical loops, truncated/empty replies get automatic **continue nudges**, a **step budget** warns at 80 % and ends with a tool-free wrap-up summary instead of an error, and a **verify nudge** reminds the agent to run tests/lint/build after an edit before finishing. A structured **checkpoint compaction** template (Objective / Work State / Next Move / Errors / Files / Context, validated with one retry) keeps long tasks alive.
- **Memory & skills that grow** — Hermes-compatible `MEMORY.md` / `USER.md` (`§`-separated entries, char budgets, history + restore) and `SKILL.md` skill folders (built-in pack + install from git/zip/folder). A background reflection pass proposes memory edits and new skills after each turn: **auto**, **suggest** or **off**, with one-click undo. Learned writes never disturb a running task's prompt.
- **Providers and per-purpose models** — add any OpenAI-compatible endpoint or Anthropic; presets for CommandCode, OpenRouter, OpenAI, Anthropic, Gemini, **GitHub Copilot** (device-flow sign-in), Ollama and LM Studio. **CommandCode ships with zero data retention on by default** (`x-cmd-zdr: 1` in *Extra headers*, also applied once to existing CommandCode providers) — no prompt/completion storage, no training. **Discover models** asks the provider for its full model list (works for unsaved drafts too), suggests each model's reasoning dialect and context/output limits, and lets you tick the ones to add instead of typing ids by hand. Route *title generation* (512-token budget + retry, so reasoning gateways still produce real titles), *compaction* and *reflection* to separate providers/models (or follow the task's model); test connections from the GUI.
- **Self-update — connected to the GitHub repository for every install type** — a git
  checkout fetches its remote, lists incoming commits, fast-forward pulls, reinstalls the
  package, rebuilds the UI and restarts; a standalone binary or pip wheel install reads the
  latest GitHub Release, downloads the platform asset / wheel, verifies `SHA256SUMS.txt`,
  replaces itself in place (or `pip install --upgrade`s the wheel) and restarts. Settings →
  Update shows the connected repository, version/release badges, release notes and a
  per-step log; it refuses a dirty tree or diverged branch, takes a custom `repository`
  (forks) and never touches `~/.salfa`. The Electron desktop app installs the update and asks
  you to restart the app (it owns the backend process).
- **Everything is a setting** — loop, compaction thresholds, shell limits, approval rules, AGENTS.md-style standards, memory budgets, learning mode, UI theme/accent/status-bar segments/chat transcript detail, backend bind address.
- **Persistent** — close the browser and come back: tasks, chats, approvals, changes and settings are stored in `~/.salfa` (SQLite + YAML + Markdown files). The GUI can connect to a local or remote backend with a token.
- **Cross-platform** — Linux, macOS (Apple Silicon) and Windows. Install as an **Electron
  desktop app** (`Salfa-Setup-<v>.exe`, `Salfa-<v>-arm64.dmg`, `Salfa-<v>-amd64.deb` /
  `Salfa-<v>-x86_64.AppImage` — own window, Start menu / dock shortcut) or as the standalone
  CLI binary, the Python wheel, or from source; all on the
  [Releases page](https://github.com/fm94/Salfa/releases).

| Changes — per-hunk review | Files — syntax-highlighted preview |
| --- | --- |
| ![Changes tab](docs/screenshots/02-changes-review.png) | ![Files tab](docs/screenshots/03-files-code.png) |

| Review — branch/stash/history diffs | Memory & learning |
| --- | --- |
| ![Review tab](docs/screenshots/04-review.png) | ![Memory page](docs/screenshots/05-memory-learning.png) |

## Requirements

**Prebuilt binary / wheel:** none — download and run (Python 3.11+ only if you install the
wheel; the source install below also needs Node.js).

**Source install:**

- **Python 3.11+** (3.12/3.13 recommended)
- **Node.js 20+** with npm — only needed to build the web UI
- **git** — enables per-hunk change review and the Review tab (plain folders still work via snapshots)

## Install

### Desktop app (own window — Windows, macOS, Linux)

Download the installer for your platform from the [Releases page](https://github.com/fm94/Salfa/releases):

| Platform | Installer | Notes |
| --- | --- | --- |
| Windows x86_64 | `Salfa-Setup-<version>.exe` | NSIS installer: Start menu + desktop shortcut, uninstaller. Per-user, unsigned → SmartScreen *More info → Run anyway* |
| macOS arm64 | `Salfa-<version>-arm64.dmg` (or `.zip`) | Drag `Salfa.app` to Applications. Unsigned: right-click → Open the first time, or `xattr -dr com.apple.quarantine /Applications/Salfa.app` |
| Linux x86_64 | `Salfa-<version>-amd64.deb` or `Salfa-<version>-x86_64.AppImage` | `sudo apt install ./Salfa-*.deb` adds Salfa to the applications menu; the AppImage is portable |

The desktop app starts the bundled backend on a free local port, opens the Salfa UI in its own
window (taskbar / dock entry) and stops the backend when you close it. It shares `~/.salfa`
with the CLI and the browser UI — `salfa serve` keeps working exactly as before.

### Option A — prebuilt CLI binary (fastest, no Python or Node needed)

Download the executable for your OS from the [Releases page](https://github.com/fm94/Salfa/releases),
or use the one-line installer (it fetches the latest release, verifies `SHA256SUMS.txt` and
installs `salfa` on your PATH):

```bash
# Linux x86_64 / macOS (Apple Silicon)
curl -fsSL https://github.com/fm94/Salfa/releases/latest/download/install.sh | sh
~/.local/bin/salfa serve
```

```powershell
# Windows (PowerShell) — installs to %LOCALAPPDATA%\Programs\Salfa\salfa.exe and adds it to PATH
irm https://github.com/fm94/Salfa/releases/latest/download/install.ps1 | iex
salfa serve
```

If you downloaded `install.ps1` and PowerShell refuses to run it (“not digitally signed” /
“running scripts is disabled on this system”), bypass the execution policy for that one run:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

or download `install.cmd` from the release and double-click it (a thin wrapper that runs the
same script with `-ExecutionPolicy Bypass`).

Manual alternative: download `salfa-linux-x86_64`, `salfa-macos-arm64`
or `salfa-windows-x86_64.exe` from the latest release, make it executable (`chmod +x salfa-*`
on Linux/macOS; on macOS also `xattr -d com.apple.quarantine salfa-*` if Gatekeeper blocks
the unsigned binary) and run `./salfa-… serve`. (Intel Macs: use the wheel or the source
install — the prebuilt macOS binary is for Apple Silicon.) The binary bundles the backend, the web UI and
Python — your data lives in `~/.salfa` and survives updates. **Updating:** Settings → Update
is connected to the GitHub repository for every install type: a standalone binary checks the
latest release, verifies `SHA256SUMS.txt`, replaces itself in place and restarts (desktop app
asks you to restart it); a git checkout pulls and rebuilds; a pip wheel install upgrades the
wheel. Re-running the installer also works.

The **Python wheel** (`salfa-<version>-py3-none-any.whl`, also on the Releases page) is a
pure-Python alternative that bundles the UI: `pip install salfa-0.1.0-py3-none-any.whl && salfa serve`
(needs Python 3.11+).

Maintainers: see [docs/RELEASING.md](docs/RELEASING.md) for how releases and binaries are built
and how to cut the next version.

### Option B — from source (git clone)

#### Linux / macOS

```bash
git clone https://github.com/fm94/Salfa.git salfa && cd salfa
./scripts/install.sh        # creates backend/.venv, installs salfa, builds the UI
./scripts/run.sh            # or: backend/.venv/bin/salfa serve
```

Then open **http://127.0.0.1:8788** — the browser opens automatically unless you pass `--no-open` or set `SALFA_NO_OPEN=1`.

#### Windows (PowerShell)

```powershell
git clone https://github.com/fm94/Salfa.git salfa; cd salfa
.\scripts\install.ps1       # creates backend\.venv, installs salfa, builds the UI
.\scripts\run.ps1           # or: backend\.venv\Scripts\salfa.exe serve
```

If PowerShell refuses to run scripts: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` (or run the commands from `install.ps1` by hand).

> On Windows the agent's `shell` tool uses **PowerShell** (non-interactive); on Linux/macOS it uses **bash**.

### Manual install (any OS — source)

```bash
# 1. Backend
python3 -m venv backend/.venv
backend/.venv/bin/pip install -e backend          # Windows: backend\.venv\Scripts\pip install -e backend

# 2. Frontend (once; rebuild after pulling UI changes)
cd frontend && npm install && npm run build && cd ..

# 3. Run
backend/.venv/bin/salfa serve                     # Windows: backend\.venv\Scripts\salfa.exe serve
```

With [uv](https://docs.astral.sh/uv/): `uv venv backend/.venv && uv pip install -e backend --python backend/.venv/bin/python`.

Useful commands:

```bash
salfa serve [--host 0.0.0.0] [--port 8788] [--no-open] [--home DIR]
salfa doctor                 # check install, frontend, git, providers, keys
salfa tool list | schema <name> | call <name> '<json>'   # CLI bridge to custom + MCP tools
salfa skill list | view <name> | create | patch | delete | install --git|--zip|--path
salfa learn                  # ask the backend to reflect on the current task now
```

## First run

1. `salfa serve` prints the URL and an **access token** (also stored in `~/.salfa/token`). The local GUI signs in automatically.
2. Go to **Settings → Providers → Add provider**. Pick a preset — e.g. **CommandCode** (`https://api.commandcode.ai/provider/v1`, model `deepseek/deepseek-v4.1-flash`, zero-data-retention header `x-cmd-zdr: 1` already filled in) — paste your API key, optionally **Test** the connection, save. Keys are written to `~/.salfa/.env` (`SALFA_<ID>_API_KEY`), never to `config.yaml`.
3. **New task** → choose an agent, a working directory, provider + model, approval mode. Start.
4. Prompt the agent. It reads files, runs commands, edits — asking for approval when your mode requires it. When a turn ends with file changes you get a **changes card**; open **Review changes** (or the **Changes** tab) to accept/reject hunks.
5. Optionally open the **Review** tab to compare branches or read stash/history diffs for that repo — or pick any other repo folder from the repo chip.
6. Finish a run and Salfa reflects: see **Memory & learning** for what it saved (and undo anything).

### Connecting the GUI to a remote backend

The backend hosts the GUI, but any browser can connect to any backend:

```bash
salfa serve --host 0.0.0.0 --port 8788      # on the machine with your repos
```

Open `http://<host>:8788` from another computer (or serve the `frontend/dist` folder anywhere). The connect screen asks for the backend URL and the access token printed by `salfa serve` / stored in `~/.salfa/token` on the backend host. Settings → Backend can also disconnect and point this browser at a different backend.

## How the agent works

**Prompt epochs (cache-first).** When a task starts (or you press *Reload context*), Salfa builds the system prompt once — agent soul, operating rules, AGENTS.md-style standards, the memory snapshot, the skill index and the 9 tool schemas — stores it on the task and reuses it byte-for-byte. Message history is strictly append-only (steering/queued messages are physically moved to the transcript tail, never injected mid-history). Tool results arrive as normal tool messages. That keeps the provider's prefix cache valid turn after turn; the status bar's **cache** segment shows the session hit rate.

**Compaction** runs only when context use crosses the threshold (default 85%): earlier messages are summarized into a handoff note plus a recent tail, starting a new epoch. You can also compact manually from the task header.

**Tools.** Fixed schemas: `shell`, `read_file`, `write_file`, `edit_file`, `ask_user`, `memory`, `skill_view`, `web_search`, `web_extract`. Per agent you can allow all or a subset; the two web tools are also gated by Settings → Agent & compaction → **Web access** (on by default). If `ddgs` is missing from the environment, install it with `pip install ddgs` — or point `web.searxng_url` at your own SearXNG instance (JSON format enabled). Extra capabilities go through the `salfa` CLI which is on the agent's PATH inside `shell`:

- `salfa tool list` / `salfa tool schema <name>` / `salfa tool call <name> '<json>'` — custom tools and MCP tools.
- `salfa skill list|view|create|patch|delete|install` — skill management.

**Approvals.** `shell`, `write_file` and `edit_file` ask in Auto mode (all three ask in Manual mode; nothing asks in YOLO mode, except `ask_user` questions which always wait for you). Each approval card shows the command / diff / replacement; denying includes an optional reason the model sees. "Always allow" adds a rule (`tool` or `shell` command prefix) you can review in Settings → Approvals.

**Change review.** A task's *baseline* is recorded at creation: a git tree built through a throwaway index (so your real index is untouched) or a file manifest for non-git folders. The Changes tab diffs the baseline against the working tree — including untracked files, deletions and renames. Accepting hides a hunk; rejecting reverse-applies it to the file. *Reject all* restores the baseline content (or deletes a newly created file).

**Agents** live in `~/.salfa/agents/<id>.md` (YAML frontmatter + markdown soul). The built-in `default` agent is editable but not deletable.

## Memory, skills and learning

- **Memory** — `~/.salfa/memory/MEMORY.md` (durable agent notes) and `USER.md` (who you are / how you work). Entries are text blocks separated by `§`; budgets are enforced (defaults 2200 / 1375 chars). Edit them on the Memory page; every change is snapshotted and can be restored. Tasks see a frozen snapshot taken at the start of their epoch — writes from the Memory page or from learning apply to new tasks (or immediately after *Reload context*, if `memory.refresh = new_epoch`).
- **Skills** — folders with `SKILL.md` (YAML frontmatter `name`, `description`, … + body) and optional `references/`, `templates/`, `scripts/`, `assets/`. Six built-in skills ship with Salfa (read-only); install more from a git URL, a zip file or a folder. Only the skill **index** (name + one-line description) is in the prompt; the agent calls `skill_view(name)` when it needs the body, so adding skills doesn't disturb the cache.
- **Learning (reflection)** — after each finished run (configurable trigger), an auxiliary model call reviews the turn and proposes memory/user-profile edits and new or patched skills. In **auto** mode they are applied immediately and logged with an undo recipe; in **suggest** mode they wait in an inbox on the Memory page; **off** disables automatic reflection. Manual triggers (`Learn from this task` in the task header, `salfa learn`, or asking the agent) always work. Proposals are validated (budgets, secret scrubbing, skill name/length checks) and capped per task.

## Settings (all in the GUI)

| Section | What it configures |
| --- | --- |
| General | Default model, approval mode, send mode (queue/steer), reasoning effort, max steps |
| Providers | Endpoints, API keys, models (context window, max output, reasoning dialect), extra headers/body, timeout, test & fetch-models, presets |
| Models & auxiliary | Route title generation, compaction and reflection to their own provider/model/effort or follow the task's model |
| Agent & compaction | Compaction on/off, threshold %, kept recent tokens, summary budget, shell timeout and output limit |
| Approvals | Explanation of the modes + "always allow" rules |
| Context & learning | Context injection toggles (identity, profile, rules, environment, location, standards, memory, skills), custom instructions, quick-chat prompt; standards files (AGENTS.md, CLAUDE.md, GEMINI.md, .cursorrules, …), memory budgets & refresh policy, skill index limits, learning mode/trigger/cap |
| Appearance | Dark/light, density, accent colour, which status-bar segments to show |
| Backend | Bind host/port, current connection, home path, disconnect |
| Update | Check the git remote for new commits, pull + reinstall + rebuild + restart, remote/branch, custom install & build commands, enable/disable |
| About | Version, paths, design notes |

Salfa also reads the project's own standards files (`AGENTS.md`, `CLAUDE.md`, etc. from the working directory and its parents) into the prompt at epoch start — configure names and size limits in Settings → Context & learning.

## Keyboard shortcuts (task view)

| Shortcut | Action |
| --- | --- |
| `Ctrl+F` / `Cmd+F` | Find in the current file (opens the editor search panel; switches diff → code first) |
| `Ctrl+Shift+F` | Search text across all project files |
| `Ctrl+Shift+P` | Quick open — fuzzy search files by name (`Ctrl+P` also works outside the editor) |
| `Ctrl+S` / `Cmd+S` | Save the file being edited |
| `Enter` / `Shift+Enter` | Send / newline in the composer |
| `Esc` | Close the quick-open palette, search box, dialogs and popovers |

## Self-update

Settings → **Update** works on any git checkout of Salfa that has a remote:

1. *Check for updates* runs `git fetch` and lists what's new (commit sha, subject, author, age) plus ahead/behind/dirty state.
2. *Update & restart* runs `git merge --ff-only <remote>/<branch>` (never a merge commit), reinstalls the backend (`pip`/`uv` editable install of `backend/`, or your custom command), rebuilds the UI (`npm install && npm run build` in `frontend/`, or your custom command — skipped if npm is missing), and restarts the backend in place. The GUI polls `/api/health` and reloads itself. Running tasks are interrupted and can be continued from their chat.
3. It refuses to touch a dirty working tree, a diverged branch, or a failed fetch, and always reports per-step output.

Tune the remote/branch, enable or disable it, or replace the install/build commands under *Update settings*. The restart re-uses the host/port the server was started with; if you run Salfa behind systemd/Docker, restart it yourself instead (turn off “Restart the backend after a successful update”).

## Data layout

```
~/.salfa/                 (or $SALFA_HOME)
├── config.yaml           settings (providers without secrets, agents config, UI, learning…)
├── .env                  provider API keys (SALFA_<ID>_API_KEY)
├── state.db              SQLite (WAL): tasks, messages, events, approvals, learnings, memory history
├── token                 access token for the GUI/API/CLI
├── agents/               agent profiles (*.md)
├── memory/               MEMORY.md, USER.md
├── skills/               user, installed and learned skills (+ builtin skills in the package)
├── tools/                custom tool YAML files
└── snapshots/            baselines for tasks in non-git folders
```

## Development

```bash
# Backend tests (222)
cd backend && env -u PYTHONPATH .venv/bin/python -m pytest tests/ -q
cd backend && uvx ruff check .            # lint (pyflakes + pycodestyle errors + bugbear)

# Frontend typecheck + production build
cd frontend && npm run typecheck && npm run build

# End-to-end tests (36 Playwright specs; starts its own isolated backend + git fixture on :8792)
cd e2e && npm install && npx playwright test
```

Run the UI in dev mode with hot reload:

```bash
cd backend && .venv/bin/python -m salfa serve --port 8788      # terminal 1
cd frontend && npm run dev                                    # terminal 2 → http://127.0.0.1:5173 (proxies /api and /ws)
```

### Project structure

```
backend/salfa/
├── cli.py, cli_boot.py, __main__.py     CLI (`serve`, `doctor`, `tool`, `skill`, `learn`)
├── paths.py, config.py, presets.py      paths, settings schema/manager, provider presets
├── db.py, events.py, approval.py        SQLite state, event bus (REST + WebSocket), approval rules
├── runtime.py                           tasks, sessions, workers, streaming, steer/queue, compaction, title, context reload, workdir files + search
├── update.py                            self-update: git status/check, fast-forward apply, install/build hooks, detached restart
├── workflows.py                         stage + workflow store (premade + user graphs), plan text for the prompt, progress status
├── agent/prompt.py                      system prompt builder with context-injection toggles, quick-chat prompt, workflow + custom sections
├── agent/refs.py                        @file / @file#symbol parsing, regex symbol index, block extraction
├── agent/think.py                       splits inline <think>…</think> blocks out of streamed content deltas
├── providers/copilot.py                 GitHub device flow, Copilot token exchange/cache, Copilot client, model list
├── skills/assist.py                     skill-creator assistant (prompt, SKILL.md draft extraction, task-transcript seeding)
├── agents.py                            markdown agent profiles
├── providers/                           base, openai_compat, anthropic, mock, registry
├── agent/                               prompt (epoch system prompt), context, compact, learning (reflection)
├── tools/                               schemas, executor (builtin tools), custom (YAML tools)
├── mcp/manager.py                       MCP client manager (stdio + streamable HTTP, cached tool lists)
├── memory/store.py, skills/store.py     memory & skill stores; builtin_skills/
├── changes.py, diffutil.py, review.py   baselines, change tracking, hunk review, git review service
└── server/                              FastAPI app, REST API, WebSocket, SPA hosting

frontend/src/
├── App.tsx, main.tsx                    shell: boot/connect, sidebar, main view, status bar
├── lib/                                 types, api client, ws, zustand store (events), format, CodeMirror langs
├── components/                          ui primitives, DiffView, CodeView (editable + search), QuickOpen, DirBrowser, NewTaskDialog, ModelPicker, Sidebar, StatusBar…
├── tabs/                                TaskView + ChatTab, FilesTab, ChangesTab, ReviewTab, WorkflowTab (+ chat sub-components: Composer with @mentions, Markdown streaming blocks, useSmoothText, ToolCard…)
├── pages/                               Agents, Tools, MCP, Skills, Memory, Settings (+ settings/ProvidersSettings)
└── styles/                              design tokens + CSS (no framework magic; themeable via CSS variables)

e2e/                                     Playwright config, start-server.sh (isolated home + git fixture), tests/
scripts/                                 install.sh / run.sh (Linux, macOS), install.ps1 / run.ps1 (Windows), install-release.{sh,ps1,cmd} (prebuilt binary), build-release.sh, build-desktop.sh, smoke-desktop.mjs, bump_version.py
desktop/                                 Electron shell (main.js) + electron-builder config (Windows NSIS, macOS dmg/zip, Linux AppImage/deb) bundling the standalone binary in resources/bin
packaging/                               PyInstaller entry.py + salfa.spec for the standalone binaries
.github/workflows/                       ci.yml (tests + Linux desktop build check) and release.yml (tag v* → wheel/sdist + 3 binaries + 3 desktop installers → GitHub Release)
```

### Extending Salfa

- **Custom tools** — add YAML under `~/.salfa/tools/` or use **Tools → New tool**. A tool declares `name`, `description`, JSON-schema `params`, and either an `argv` list or a `command` template with `{{placeholders}}`. Test it right in the editor; agents call it via `salfa tool call` (or you can allow-list it per agent).
- **MCP servers** — add stdio or streamable-HTTP servers on the **MCP servers** page, test the connection, and their tools appear as `mcp.<server>.<tool>` in `salfa tool list`.
- **Skills** — drop `SKILL.md` folders into `~/.salfa/skills/` or install from git/zip/folder; enable or edit them on the **Skills** page.
- **Providers** — presets live in `backend/salfa/presets.py`; OpenAI-compatible providers only need a base URL and model ids. Per-model `reasoning` dialect (`auto`, `deepseek`, `openai`, `none`) selects how thinking/effort is sent.
- **Backend** — new REST routes go in `backend/salfa/server/api.py`; new live events are just `rt.emit(task_id, "event.type", payload)` and a case in `frontend/src/lib/store.ts`.

## Troubleshooting

- **"Not a git repository" in Review** — the Review tab needs git; the Files and Changes tabs work anywhere (non-git folders get a snapshot baseline).
- **No provider / empty model list** — add a provider and at least one model in Settings → Providers; the model's context window drives the context meter and compaction.
- **A task stopped with an error** — the chat shows the error card with **Retry** (resumes the turn) — fix the provider/model first.
- **`salfa` not found inside the agent's shell** — Salfa puts a shim in `~/.salfa/bin` and prepends it to PATH for tool calls; check `salfa doctor`.
- **Remote GUI can't connect** — start with `--host 0.0.0.0`, open the firewall for the port, and paste the token from the backend host.
- **Update says “No such git remote” / “not a git checkout”** — self-update needs a git checkout with a configured remote (`git remote add origin <url>`); for local-only checkouts there is nothing to pull.
- **Search finds nothing in an ignored folder** — project search and quick open skip `.git`, `node_modules`, `dist`, `build`, `.venv` and similar noise folders; files larger than 1.5 MB and binary files are skipped.
- **Copilot sign-in fails after authorizing** — the GitHub account needs an active Copilot subscription; Salfa reports this when exchanging the token. Also make sure the provider was saved before connecting.
- **Workflow stages don’t turn green** — the workflow must be bound under *Task workflow* and the stage ids in the plan are what the agent passes to `workflow_complete`; check the tool result in the chat (it lists the remaining stages). Editing a bound workflow rebuilds the task’s prompt epoch, so the next turn re-reads the plan.
- **`@ref` isn’t expanded** — the path must exist relative to a workspace folder (or start with an extra folder’s name) and the file must be UTF-8 text; unknown symbols are skipped and flagged with a struck-through chip.

## Credits

Salfa borrows ideas — and the memory/skill formats — from [Hermes Agent](https://github.com/NousResearch/hermes-agent) and Anthropic's Agent Skills convention, but is an independent implementation.

MIT licensed. See [LICENSE](LICENSE).
