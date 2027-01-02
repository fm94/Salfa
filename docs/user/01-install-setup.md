# 1. Install & first task

## Requirements

- **Desktop app:** none — download one installer for your platform and run it.
- **Source install:** **Python 3.11 or newer**, **Node.js 20+** with npm (to build the UI) and git.

## Install

Salfa ships as a **desktop app** (one download per platform: Windows installer, macOS
`.dmg`, Linux AppImage) and as a **source checkout**. The repository contains the FastAPI
backend in `backend/`, the React GUI in `frontend/`, the Electron desktop shell in
`desktop/` and source setup scripts in `scripts/`. Every install shares `~/.salfa`, so tasks,
settings, memory and skills carry over.

### Desktop app — own window (Windows, macOS, Linux)

Download the single file for your platform from the
[Releases page](https://github.com/fm94/Salfa/releases):

| Platform | Download | Notes |
| --- | --- | --- |
| Windows x86_64 | `Salfa-Setup-<version>.exe` | NSIS installer: Start menu + desktop shortcut, uninstaller. Per-user install; unsigned → SmartScreen *More info → Run anyway* |
| macOS Apple Silicon | `Salfa-<version>-arm64.dmg` | Drag `Salfa.app` into Applications, clear quarantine once: `xattr -dr com.apple.quarantine /Applications/Salfa.app` (or System Settings → Privacy & Security → *Open Anyway*) |
| Linux x86_64 | `Salfa-<version>-x86_64.AppImage` | Portable single file: `chmod +x Salfa-*.AppImage && ./Salfa-*.AppImage` |

The app starts the bundled backend on a free local port, opens the Salfa UI in its own
window (taskbar / dock entry) and stops the backend when you close it. The window is
frameless on every platform: there is no OS title bar, window frame or native traffic-light
buttons; the app draws its own minimize / maximize / close controls in the dark title strip.

### From source (git clone)

#### Linux / macOS

```sh
git clone https://github.com/fm94/Salfa.git salfa   # or unzip/copy the project folder
cd salfa
./scripts/install.sh
```

The installer verifies Python ≥ 3.11, creates `backend/.venv`, installs the `salfa` package
in editable mode (including the `ddgs` dependency used by the free web search), runs
`npm install && npm run build` in `frontend/` and symlinks `~/.local/bin/salfa →
backend/.venv/bin/salfa`. If `uv` is installed it is used for the venv and the install.

### Windows (PowerShell 5+ or 7+) — from source

```powershell
cd salfa
.\scripts\install.ps1
```

This does the same with `backend\.venv\Scripts\*`, using `python` from PATH (override with
`$env:PYTHON = "C:\Path\python.exe"`). If PowerShell refuses to run the script, start it
with `powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1`.

If npm is missing the installer still sets up the backend and tells you how to build the UI
later (`cd frontend; npm install; npm run build`).

## Start Salfa

```sh
salfa serve                      # source install on PATH (opens the browser)
./scripts/run.sh                 # source install, Linux/macOS (extra args go to `salfa serve`)
.\scripts\run.ps1                # Windows
# or directly:
backend/.venv/bin/salfa serve    # Windows: backend\.venv\Scripts\salfa.exe serve
```

The server prints a banner with the URL and an access **token** and opens
`http://127.0.0.1:8788` in your browser automatically (use `--no-open` to skip).

Useful `serve` options:

| Option | Meaning |
| --- | --- |
| `--host 0.0.0.0` | listen on all interfaces so other devices (your phone, another PC) can connect |
| `--port 8788` | change the port |
| `--home <dir>` | use a different Salfa home instead of `~/.salfa` (or set `SALFA_HOME`) |
| `--no-open` | do not open a browser |
| `--log-level info` | more server logging |

Corporate proxy / TLS inspection: Salfa trusts the OS certificate store automatically; if your
proxy's root CA is not installed there, set `SALFA_CA_BUNDLE` to its `.pem` file before
starting Salfa (see [Troubleshooting → Providers and models](12-troubleshooting.md#providers-and-models)).

### Opening the GUI from another device

Start with `--host 0.0.0.0`. Salfa keeps serving **plain HTTP** on the LAN/tailnet IP (so the
desktop app, CLI and agents keep working as before). The GUI served on a **non-local**
hostname shows a sign-in screen asking for the token (printed in the banner and stored in
`~/.salfa/token`). Paste it — the browser remembers it. On localhost the token is injected
automatically.

**Trusted HTTPS on Tailscale (for phone/Mac browser dictation).** Browsers only expose the
microphone on `localhost` or HTTPS. If the machine is on a tailnet and **MagicDNS + HTTPS
Certificates** are enabled for the tailnet, Salfa automatically publishes itself through
Tailscale Serve at its trusted address `https://<host>.<tailnet>.ts.net/` and prints it as
*Trusted:* in the banner. Tailscale issues and renews the certificate — there is **no
certificate setup on the Mac or phone**. Open that URL on the devices, sign in once with the
token, and the microphone works. When HTTPS Certificates are off for the tailnet, the banner
prints a one-time Tailscale admin enable link (`https://login.tailscale.com/f/serve?node=…`,
also visible in Settings via `/api/health`); clicking it once is enough — Salfa's background
watcher configures Serve within seconds and prints the trusted URL without a restart. Set
`server.tailscale_serve: false` in `config.yaml` to disable auto-publishing. For the Mac
itself you can also use the **Salfa desktop app**: its window is served on `127.0.0.1`
(secure context), so the mic works even while it drives a plain-HTTP remote server.

> **Security:** the token is the only thing protecting the API. Anyone with it can read files
> and run shell commands on the backend host. Only expose the server on networks you trust
> (prefer the trusted Tailscale HTTPS address for browsers; plain HTTP is fine inside an
> encrypted tailnet or behind a TLS reverse proxy). The token is stored in
> `~/.salfa/token` (`0600`, inside a private `0700` home) and is never printed to the desktop
> app's log. If the token ever leaks, delete `~/.salfa/token` and restart Salfa to generate a
> new one (all browsers will ask for it again).

### Multiple servers (local + remote backends)

The GUI can keep several Salfa backends side by side. The local server (the one serving the
GUI — on the desktop app and localhost it signs in automatically) is always present.

1. Open **Settings → Backend → Add backend**, enter a name, the remote URL
   (`salfa serve --host 0.0.0.0`, e.g. `http://192.168.1.20:8788`) and its token
   (`cat ~/.salfa/token` on that machine). *Add & connect* verifies the connection and adds
   it to the list with an online dot and its version — the default stays what it was.
2. Switch the default server from the sidebar `Live · <server>` chip (or *Use as default*
   in Settings). The chip always shows the active server's name, and its dropdown lists
   every server with live status dots. (The old duplicate switcher in the status bar was
   removed.)
3. **New task** has a **Server** field: pick any server there and its agents, providers,
   models, recent folders and *Browse…* directory picker are loaded from that machine.
   Starting the task switches the default server to it and opens the task.
4. **Quick chats are created on the active server** — there is no server picker for them;
   switching the default server in the status bar switches where quick chats (and new tasks
   by default) go. Starting one while a remote server is active creates the quick chat on that
   remote server and stays there; it uses that server's providers/models and toggles.
5. Every server row in **Settings → Backend** has a **Restart** button, and every backend in
   the status-bar server menu has a restart icon (⟳) on the right for the same action. It
   calls `POST /api/system/restart` on that server, waits for it to go down and come back on
   the same port, then reloads the page if it is the active server (other servers just
   refresh their status dot). Restarting interrupts tasks running on that backend; pending
   work can be resumed from the task. The remote server must run a Salfa version that has the
   restart endpoint.

Remote server profiles (including their tokens) are persisted by the local backend in
`~/.salfa/servers.json` (`0600`) and cached in the browser's localStorage. That keeps them
across restarts and updates — the desktop app picks a new local port on each launch, which
would otherwise wipe localStorage. The browser talks directly to remote servers, so all
connections must be http(s) and the remote server must be reachable from this machine
(Salfa's API allows cross-origin requests from localhost/LAN by default).

## First run: add a provider

1. Open **Settings → Providers → Add provider**.
2. Pick a preset (CommandCode, OpenRouter, OpenAI, Anthropic, Gemini,
   **GitHub Copilot**, Ollama, LM Studio) or *Custom*. CommandCode's preset already carries
   the `x-cmd-zdr: 1` zero-data-retention header in *Extra headers*.
3. Paste the API key (for Copilot click **Connect GitHub account** instead — see below).
4. Click **Save**, then **Test** if you want a quick connection check, then
   **Discover models** to list what the provider offers and add the ones you need.
   (Copilot skips this: connecting imports the available models automatically.)

Keys are stored in `~/.salfa/.env` (`0600`, never in `config.yaml` and never sent back to the
GUI). They are resolved on demand for provider calls and are not exported into the environment
of every child process (shell/MCP/custom tools); export a key in the environment yourself if a
tool needs it. If you prefer, you can also set a key in advance as an environment variable and reference it
as `${MY_VAR}`.

### GitHub Copilot

Add provider → **GitHub Copilot** → **Connect GitHub account**. No separate Save/reopen step
is needed: connecting saves the provider automatically, shows a device code and links
`github.com/login/device`; enter the code there and authorise. The panel switches to
**Connected as …** as soon as GitHub confirms it, the GitHub token is exchanged for
short-lived Copilot API tokens, and Salfa automatically imports every model your
subscription exposes (newer GPT/Astra, Claude and legacy models alike — each saved with
the right API route). *Discover models* re-runs that scan at any time; **Disconnect**
removes the stored token. An active Copilot subscription is required.

### Auxiliary models (optional)

Under **Settings → Models & auxiliary** you can give *title generation*, *context compaction*
and *reflection* (manual learning) their own (cheaper) provider/model, so the main chat model is not
spent on those small jobs. By default they reuse the task's own model.

## Your first task

1. Click **New task** in the sidebar.
2. Pick an **agent** (start with the default one), the **working directory** (Browse lets you
   pick a folder), optionally a provider/model override and an approval mode.
3. Add **workspace folders** if the task needs more than one project.
4. Create the task and type what you want. Press **Enter** to send (**Shift+Enter** for a
   newline).

The agent reads the directory, asks before anything risky (depending on the approval mode),
calls tools, and answers. While it works you can watch every tool call in the chat, **steer**
it or **queue** another message, approve or deny actions (once, or always for that
command/tool), or stop it with the red button. When it edits files, open the **Files** tab to
see them live or the **Changes** tab to review diffs hunk by hunk and accept/reject them.

## CLI basics

`salfa` on PATH (or `backend/.venv/bin/salfa` / `backend\.venv\Scripts\salfa.exe`):

| Command | What it does |
| --- | --- |
| `salfa serve` | start backend + GUI (see options above) |
| `salfa doctor` | check the installation: home, config, DB, providers, token, frontend |
| `salfa version` | print the version |
| `salfa tool list` / `salfa tool schema <name>` / `salfa tool call <name> '<json>'` | inspect and call tools (also used by the agent through the `salfa` CLI bridge; with `SALFA_TASK_ID` set the list is filtered to that task's agent) |
| `salfa learn` | ask the server to run a learning reflection over the current task now (inside a task shell) |
| `salfa skill list` / `view` / `create` / `patch` / `delete` / `install` | manage skills from the terminal (`install --git URL | --zip FILE | --path DIR`) |

The agent itself can run the `salfa` CLI inside its shell; the CLI knows where the Salfa home
is via `SALFA_HOME`, and the injected `salfa` shim in `~/.salfa/bin` is added to the agent's
`PATH`.

## Updating Salfa

**Desktop app:** open **Settings → Update**. The page shows the current version and when
the update was last checked; press **Check for updates** to look for a new release. If one is
available, press **Update**. Salfa downloads the single installer for your platform, verifies
its SHA-256 against `SHA256SUMS.txt`, installs it, closes and reopens automatically on the new
version. Tasks, settings and memory in `~/.salfa` stay untouched.

**Source checkout:** Settings → Update checks the configured git remote, fast-forwards and
rebuilds in place (same button flow with a progress bar, then the page reloads). You can
also update manually with `git pull` and the install commands. Git update commands and branch
live in `config.yaml` under `update` (see [Settings reference](10-settings-reference.md#update)).

## Where Salfa keeps its data

| Path (default `~/.salfa`, override with `SALFA_HOME`) | Contents |
| --- | --- |
| `config.yaml` | settings (providers, models, flags, update config) |
| `.env` | secrets such as API keys (`SALFA_*_API_KEY=…`) |
| `state.db` | SQLite: tasks (incl. workflow plans, PR links, lifecycle), messages, approvals, questions, learnings, memory history, usage |
| `token` | the access token |
| `agents/` | agent definitions |
| `memory/MEMORY.md`, `memory/USER.md` | agent memory and user profile |
| `skills/` | your skills (built-in skills ship inside the package) |
| `tools/` | custom tools (YAML) |
| `snapshots/` | per-task file baselines for non-git directories |
| `bin/` | tiny CLI shims handed to shell tools (e.g. `salfa`) |
| `logs/` | log directory |

Back up that folder and you keep everything. Nothing is stored in the cloud; the only network
traffic goes to the model providers you configure.

## Next steps

- Learn the chat: [Tasks & the Chat tab](02-tasks-and-chat.md)
- Want a scratch conversation without touching a project? [Quick chats](03-quick-chats.md)
- Let it learn your preferences: [Skills, memory & learning](08-skills-memory-learning.md)
