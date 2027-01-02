# 10. Settings reference

Open **Settings** (sidebar, bottom). Changes are saved immediately to
`<home>/config.yaml` unless a page shows a Save button; secrets go to `<home>/.env`.
Everything can also be edited by hand in those files while Salfa is stopped (the GUI writes
the whole settings object, so hand edits made while the server runs can be overwritten).

| Section | Purpose |
| --- | --- |
| General | Defaults for new tasks |
| Statistics | Token usage, cost, cache hit rate, tasks, learning over time |
| Providers | Endpoints, keys, models |
| Models & auxiliary | Default model + per-purpose routing |
| Agent & compaction | Loop, shell, compaction, web access |
| Dictation | Local TinyASR speech-to-text model and the composer microphone |
| Subagents | Delegation switch and max parallel subagents (default 3, max 10) |
| Approvals | Modes and allow rules |
| Context & learning | Context injection, standards, memory, skills, learning |
| Appearance | Theme, accent, density, status bar |
| Backend | Backends & connections |
| Update | Check and install the latest version |
| About | Version, home, platform, tools & providers |

## General — defaults for new tasks

| Setting | Key | Default | Notes |
| --- | --- | --- | --- |
| Default provider / model | `model.provider`, `model.model` | – | Used when neither the task nor its agent picks one. (Also editable on the Models & auxiliary page.) |
| Approval mode | `agent.approval_mode` | `auto` | Manual (`ask`) / Auto / YOLO. Per-task override via the header pill. |
| Sending while the agent works | `agent.send_mode` | `queue` | Queue (deliver after the turn) or Steer (inject at the next step). Toggle in the composer overrides per message. |
| Reasoning effort default | `agent.reasoning_effort` | provider default | off / low / high / max for reasoning models. |
| Max steps per turn | `agent.max_steps` | 100 | Model calls (with tool batches) per user turn. At ~80 % a progress checkpoint notice is appended to the tool output, and at the limit the agent gets one tool-free wrap-up step (short summary) — the run ends `idle`, not `error`. |

## Subagents

| Setting | Key | Default | Notes |
| --- | --- | --- | --- |
| Enable subagents | `subagents.enabled` | `true` | Offers the `subagent` delegation tool to tasks. Off = no task gets the tool (a task created with the checkbox unchecked stays off anyway). Changes apply to the next prompt epoch / task run. |
| Max parallel subagents | `subagents.max_parallel` | `3` | Allowed range **1–10**. Maximum subagents a task can run concurrently in the same step; extra `subagent` calls over the limit return an error. |

Each new task has an **Enable subagents** checkbox (checked by default, disabled while the
global switch is off). Subagents start a fresh conversation with only the brief they are
given, inherit the task's agent profile, workspace, model and approval rules, return just a
final result (capped at 16 000 chars), cannot ask the user, use memory or spawn further
subagents, and have their usage counted on the task under the **Subagents** purpose in
Statistics. See [Tasks & the Chat tab → Subagents](02-tasks-and-chat.md#subagents-delegation).

## Statistics

Usage statistics from the recorded model calls (`usage_log`) and tasks, for a selectable
period: **7 days**, **30 days** (default), **90 days**, **1 year**, or **All time**. Backed
by `GET /api/stats?days=7|30|90|365|0`.

- **KPI cards** — total tokens (input + output), cache hit rate (cached input ÷ input tokens),
  total cost, model calls + average latency, tasks created in the period, input/output split,
  tokens per created task and cost per task.
- **Tokens per day** — stacked bar chart of cached input, uncached input and output tokens per
  day (hover a bar for exact numbers, call count and cost). The chart shows zero-filled days
  for the period; *All time* covers recorded history (up to 365 daily buckets).
- **By model** — calls, tokens, cache hit rate and cost per provider/model.
- **By purpose** — main task loop vs. subagents, title generation, compaction, reflection, etc.
- **Tasks** — current lifecycle counts across all tasks (Active / Done / Abandoned), tasks
  created in the period, status breakdown, and learning proposal counts (applied / pending /
  undone).
- **Top tasks** — the 8 tasks with the most tokens in the period; click one to open it.

Costs use the same provider-reported / explicit pricing / models.dev catalog derivation as the
task cost total. Auxiliary calls are included in the statistics.

## Providers

See [Agents, providers & models](07-agents-models-providers.md). Stored under `providers`
(`name`, `type`, `base_url`, `api_key` → `.env`, `models[]`, `max_tokens_param`,
`extra_body`, `enabled`). Keys are never displayed again; typing `${VAR}` stores the literal
reference.

## Models & auxiliary

- **Default model for new tasks** — provider + model selects.
- **Auxiliary model routing** — for *Title generation*, *Context compaction*, *Reflection
  (learning)* and *Vision (image analysis)*: enabled toggle, provider, model, reasoning
  effort. Empty provider/model = follow the task's model. Defaults: title effort `off`,
  compaction `low`, reflection `low`, vision `low`. The vision target backs the
  `vision_analyze` tool (screenshots/rendered UIs/images).

## Agent & compaction

| Setting | Key | Default |
| --- | --- | --- |
| Compaction enabled | `agent.compaction.enabled` | on |
| Threshold (%) | `agent.compaction.auto_threshold` | 85% of the model's context window |
| Keep recent tokens | `agent.compaction.keep_recent_tokens` | 100 000 |
| Summary max tokens | `agent.compaction.summary_max_tokens` | 4 000 |
| Max steps per turn | `agent.max_steps` | 100 |
| Shell timeout (seconds) | `agent.shell.timeout_s` | 120 |
| Max shell output (chars) | `agent.shell.max_output_chars` | 30 000 (head+tail; the full output is spilled to `<home>/cache/tool-output/<task>/`) |

Config-file-only keys (no GUI field yet, edit `config.yaml` and restart):
`agent.verify_nudge` (default `true`) — after editing code, a turn that ends without a passing
test/lint/build run gets one reminder to verify before finishing (ad-hoc interpreter runs of
the edited file also count). See
[architecture 02](../architecture/02-agent-core.md) for the loop details and the other
loop safeguards (parallel reads, repeated-call guardrail, truncated/empty-reply
continuations, graceful step-budget wrap-up).

### Web access

The card below *Loop & shell* controls the free web tools (`web_search`, `web_extract`). See
[Tools, custom tools & MCP](09-tools-mcp-custom.md#web-search--extraction-free-no-api-keys) for
how they work.

| Setting | Key | Default |
| --- | --- | --- |
| Enable web tools | `web.enabled` | on |
| Search backend | `web.search_backend` | `auto` (`auto` = ddgs → SearXNG · `ddgs` · `searxng`) |
| SearXNG URL | `web.searxng_url` | empty (optional self-hosted instance; JSON API must be enabled) |
| Results per search | `web.max_results` | 8 (1–20) |
| Timeout (seconds) | `web.timeout_s` | 20 (search subprocess cap is timeout + 10 s; per page fetch) |
| Page budget (chars) | `web.extract_max_chars` | 15 000 per page (1 000–100 000) |
| Local pages | `web.allow_private_urls` | off (SSRF guard; cloud metadata stays blocked even when on) |

Config-file-only keys (no GUI field, edit `config.yaml` and restart): `web.search_engines`
(`auto` or a comma list such as `brave,duckduckgo,startpage,yahoo,mojeek`), `web.region`
(`us-en`, `de-de`, …) and `web.safesearch` (`on` · `moderate` · `off`).

### Dictation

The **Settings → Dictation** section (its own settings section) controls the composer’s
microphone button.

| Setting | Key | Default |
| --- | --- | --- |
| Enable dictation | `stt.enabled` | on |
| Language | `stt.language` | `en` (English only for now) |

TinyASR runs fully offline inside the browser/Electron window as a WebAssembly worker — audio
never leaves the device and no API key or external provider is involved. The English model
(33.7 MiB gzipped, ~40 MB on disk) is downloaded once to `<Salfa home>/stt/tinyasr/` and
verified by SHA-256; the card shows whether it is installed, downloading (with live progress)
or failed, with a **Download English model** / **Retry download** button. Clicking the mic in
the composer also starts the download automatically if the model is missing. While the worker
is loaded it uses roughly 120 MB of RAM; turning **Enable dictation** off immediately hides
the mic button and terminates the worker to release that memory (the model stays on disk).
The mic button needs a secure context — the desktop app, `http://127.0.0.1` / `localhost`, or
an `https://` address. Plain-HTTP LAN/tailnet IPs are blocked by the browser’s microphone
policy (browser restriction, not Salfa). On Tailscale, Salfa automatically publishes its
trusted address through Tailscale Serve when MagicDNS + HTTPS Certificates are enabled for
the tailnet (`https://<host>.<tailnet>.ts.net/`, printed as *Trusted:* in the banner —
Tailscale manages the certificate, so nothing needs to be installed on phones or Macs).
If HTTPS Certificates are off, the banner and the mic error show the one-time Tailscale
admin enable link; clicking it publishes the URL automatically. On a plain-HTTP phone page
the iOS/Android keyboard microphone also works for dictation. Allow microphone access in the
browser/OS the first time.

### Debug

The card *Debug — request & response capture* records every model call of a task (request
body incl. the system prompt and injected context, raw response events, usage) for the task's
**Debug** tab. See [Debugging](13-debugging.md) for the tab itself and cache diagnostics.

| Setting | Key | Default |
| --- | --- | --- |
| Capture model requests | `debug.enabled` | off (adds a **Debug** tab to every task and quick chat while on) |
| Captures kept per task | `debug.max_entries` | 30 (1–500; older captures are pruned) |
| Max payload size | `debug.max_chars` | 400 000 bytes per stored request/response (shown as **KB** in the GUI, 2–5 000 KB) |

Captures live in `debug_log` inside `state.db`; API keys/headers are redacted (`***`) before
storage; captures are deleted with their task.

## Approvals

- Explains the three modes (Manual: every side-effect action asks; Auto: reads run freely,
  edits/commands/mutating tools ask; YOLO: everything auto-approved).
- **Allow rules** — the persistent “Always allow” rules shared by all tasks: a rule with only
  a tool name auto-approves that tool; a `shell` rule with a prefix auto-approves identical
  commands and those with extra arguments, but never commands that append shell control
  operators (`;`, `&&`, `|`, redirections, `$()`…). Rules remembered by “Always allow” are
  marked **exact** and match only the same command text. Rules can be added (tool [+ prefix])
  and removed here. MCP tools never become read-only through server annotations; custom tools
  marked `read_only: true` do skip approval in Auto mode.

## Context & learning

### Context injection

Switches controlling what enters a task's system prompt (all default **on**):
`identity`, `agent_profile`, `rules`, `environment`, `location`, `standards`, `memory`,
`skills` (`context.*`). Plus:

- **Custom instructions** (`context.custom_instructions`) — free text appended to every task's
  system prompt as “# Custom instructions”. Empty = none. (Quick chats never get them.)
- **Quick-chat system prompt** (`context.quick_chat_prompt`) — the *only* prompt a quick chat
  receives. See [Quick chats](03-quick-chats.md) for the default text.

### Project standards

- Enabled (`standards.enabled`, default on).
- File names (one per line) — default `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.cursorrules`,
  `SOUL.md`.
- Max chars / file (default 12 000), max chars total (default 30 000).

### Memory

- MEMORY.md budget (default 2 200 chars), USER.md budget (default 1 375 chars).
- **When memory updates apply** (`memory.refresh`): `next_task` (default — cache-friendly: only
  new tasks get the new snapshot) or `new_epoch` (a running task detects memory/skills drift
  before its next request and rebuilds the system prompt).
- `memory.enabled` (mirrored in the API; off = no snapshot, no memory tool).

### Skills index

- Max skills in the index (default 40), description limit (default 160 chars).
- Skills enabled + disabled list (managed on the Skills page).

### Learning (reflection)

- Reflection is **manual only** — nothing runs automatically after a turn or a task. Use the
  ✨ **Learn now** button in the task header (or `salfa learn`).
- **What the Learn button does** — Apply (`auto`, default: proposals are written immediately,
  with undo), Suggest (`suggest`: proposals stay pending for your review), Off (`off`:
  reflection is disabled).
- **Max writes per manual run** — default 8; further proposals wait as pending suggestions.
- The old **When to reflect** trigger was removed (`turn_end`/`task_end`/`manual`); existing
  configs are migrated automatically. Reflection model: Models & auxiliary → Reflection.

## Status bar segments

Default segments (`ui.status_bar`): **status**, **branches**, **model**, **context**, **tokens**,
**cache**, **cache_state**, **cost**, **latency**. The status bar spans the full window width
along the bottom and is **split at the sidebar divider**: the left generic cell (under the
sidebar) always holds the **server switcher** (active backend, click to switch/manage; the
old removable `backend` segment was removed by migration) and the task **status** segment;
the right cell holds the task-specific segments in order, and the app version is the last
item on the right. The **branches** segment opens a dropdown listing every workspace folder with its repository,
current git branch, dirty state and a GitHub branch link when the repo has a github.com
remote; branch info refreshes periodically and after task/file events. Quick chats have no
branches segment.

## Appearance

| Setting | Key | Default |
| --- | --- | --- |
| Theme | `ui.theme` | `dark` (or `light`) |
| Accent | `ui.accent` | `indigo` (violet, sky, emerald, amber, rose) |
| Density | `ui.density` | `comfortable` (or `compact`) |
| Status bar segments | `ui.status_bar` | status, branches, model, context, tokens, cache, cache_state, cost, latency |
| Chat transcript detail | `ui.chat_detail` | `everything` — or `thinking` (Answers + thinking) / `answer` (Answers only) |

The `branches` segment is added to existing status bars once by the `branches-status-segment`
migration (right after `status`). `cache_state` is the **cache cold / cache hot** flag for the
last call (added to existing configurations once by the `cache-state-segment` migration,
inserted right after `cache`).

Theme/accent/density are applied immediately when changed on the Appearance page. The status
bar segments are toggled on the same page (the bottom bar itself is visible on desktop and
wraps on small screens). The **cost** segment shows the session cost for tasks and quick
chats; it comes from provider-reported cost (Copilot, gateways with `usage.cost`), explicit
`pricing` on the model, or the provider catalog on models.dev (CommandCode / Copilot
fallback, cached in `<home>/cache/models_dev.json`, 24 h TTL) — see
[Tasks & chat → Session cost](../user/02-tasks-and-chat.md#session-cost). No setting is needed
for the catalog; adding a `pricing` block to a model overrides it. The same derivation is
printed as help text under the status-bar segment toggles on this page (the status bar
segment itself carries no tooltip).

**Chat transcript** (Appearance → *Chat transcript* → Detail level) controls what each turn's
single collapsible thinking section holds, and applies immediately to all open chats:

- **Everything** (default) — the thinking section holds every round with its reasoning,
  intermediate text and tool cards (expand it to inspect calls and output).
- **Answers + thinking** — the thinking section holds only the reasoning of all rounds; tool
  cards are summarised as a `tools: read_file, shell` line.
- **Answers only** — the thinking section is hidden entirely; you see just the conversation
  and final answers.

Your own messages, final answers, approvals (which always need a click), questions, the
compaction summary and error/retry cards are visible in every mode.

## Backend

- **Servers** card — every backend this GUI knows. The **local** server (the one serving this
  page) is always in the list; **Add backend** opens a modal for a remote server with a name
  (optional), URL (e.g. `http://192.168.1.20:8788`) and access token (`~/.salfa/token` on the
  server host). *Add & connect* verifies the URL + token immediately and adds the server to
  the list; **Escape** closes the modal without changing anything. Each row shows an
  online/offline dot, the server version, a *local*/*default* badge, **Restart** (all
  servers), *Use as default* for the other servers, **Modify** for remote servers (opens the
  same modal prefilled to edit its name/URL/token and reconnect) and *Remove* (remote servers
  only). **Restart** (also available as the ⟳ icon on every row of the status-bar server
  menu) calls `POST /api/system/restart` on that backend, waits for it to go
  down and come back on the same port, then reloads the page when it is the active server
  (other servers refresh their status). Running tasks on that backend are interrupted and
  can be resumed. *Check connections* re-pings every server. Profiles (including remote
  tokens) are saved in
  `~/.salfa/servers.json` on the default backend (`0600`) and mirrored in localStorage, so
  desktop restarts/updates (which change the local port) keep the list and the active server.
  The default server is switched from the status bar's `Live · <server>` chip. When creating a task you can pick any
  server — agents, providers/models, folders and *Browse* come from it. **Quick chats are
  created on the active server** — starting one while a remote server is default creates it on
  that remote server and stays there.
- `server.host` / `server.port` (defaults `127.0.0.1:8788`) are config-file keys for the
  default host/port of `salfa serve` when started without `--host/--port` flags. Use `0.0.0.0`
  to reach the backend from other devices (clients sign in with the token); plain HTTP belongs
  on a trusted network or behind a TLS reverse proxy.

## Update

The page is deliberately small: it shows the **current version** and **when the update was
last checked**, plus **Check for updates**. When a newer release exists it offers **Update**.
Clicking Update shows one progress bar (download → verify → install); the desktop app then
closes and reopens automatically on the new version. There is no confirmation window, no
step log and no settings card on this page.

- **Desktop app:** Settings → Update downloads the single installer for the platform
  (`Salfa-Setup-<version>.exe`, `Salfa-<version>-arm64.dmg` or
  `Salfa-<version>-x86_64.AppImage`), verifies it against `SHA256SUMS.txt` (or the GitHub
  asset digest) and swaps to the new version, closes and relaunches automatically. On Windows
  the NSIS installer is started directly with `/S --updated --force-run`: it waits for the
  old app to exit, installs silently and starts the new version. An update in progress reports
  throttled events to the renderer (`update:progress`: downloading/verifying/installing) so
  the bar is real; details go to `<userData>/logs/update.log`.
- **Source checkout:** the same button checks the configured git remote, fast-forwards and
  rebuilds, then restarts the backend and reloads the page.
- **Background check:** with `update.auto_check` on (default) the backend checks about once
  a day; the result is cached in `<home>/cache/update_status.json` and surfaces as a
  download badge in the sidebar brand row (next to the New button) plus a one-time toast.
- **Config keys** (still editable in `config.yaml` via API; no longer shown in the UI):
  `update.enabled`, `update.repository` (GitHub `<owner>/<repo>`, default `fm94/Salfa`),
  `update.auto_check`, and for git checkouts `update.repo_dir` (empty = auto-detect),
  `update.remote` (origin), `update.branch` (empty = current), `update.install_command`
  (empty = auto: editable install of `backend/`), `update.build_command` (empty = auto:
  `npm install && npm run build` in `frontend/`), `update.restart`.

## About

The card shows the Salfa version, Salfa home, backend platform, number of built-in tools and
number of configured providers.

## Settings via API / config file

`GET /api/settings` returns the full settings object (with API keys replaced by a
`api_key_set` flag), `PATCH /api/settings` merges a partial object (used by every GUI page).
The on-disk layout mirrors the keys above (`server`, `model`, `auxiliary`, `providers`,
`agent`, `approvals`, `learning`, `memory`, `skills`, `standards`, `context`, `mcp_servers`,
`ui`, `update`). Unknown keys are ignored; invalid values are rejected with a message.
