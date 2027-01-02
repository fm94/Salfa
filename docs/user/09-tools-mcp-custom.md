# 9. Tools, custom tools & MCP servers

Salfa is deliberately frugal with tool schemas, because every tool definition sits at the
front of every request and costs tokens/cache:

- **Built-in tools** are a tiny fixed set, always offered in the same order (except when the
  agent disables some, the conversation is a quick chat (web tools only), or Web access is
  turned off (which removes `web_search` and `web_extract`)).
- **Extra tools** — custom YAML tools and MCP server tools — are *not* in the model's schema
  list. The agent discovers and calls them through the **`salfa` CLI** inside the `shell`
  tool (`salfa tool list`, `salfa tool schema <name>`, `salfa tool call <name> '<json>'`),
  which keeps the prompt small and the prefix cache stable.

The **Tools** page lists the built-ins, lets you create/edit/delete custom tools, and shows
MCP servers (managed on the **MCP servers** page).

File tools (`read_file`, `write_file`, `edit_file`, `grep`, `glob`) and the shell `workdir`
accept paths relative to the primary working directory, `<folder-name>/…` paths into an
additional workspace folder, and absolute paths inside any workspace folder. `grep`/`glob`
without `path` search all workspace folders at once.

## Built-in tools

| Tool | What it does | Approval |
| --- | --- | --- |
| `shell` | Run a shell command in the working directory (or `workdir`: relative, `<folder>/…` for an extra workspace folder, or absolute — must stay inside the workspace). Linux/macOS: `/bin/bash -lc` (falls back to `/bin/sh -lc`); Windows: `powershell -NoProfile -NonInteractive -Command`. Timeout `agent.shell.timeout_s` (default 120 s; the model may pass `timeout_ms` up to 600 000); a command still running at the timeout moves to the background automatically with its partial output, and its completion arrives as a `<background-result>` notice. Output is capped head+tail to `agent.shell.max_output_chars` (default 30 000) and the full text is spilled to `<home>/cache/tool-output/<task>/` and named in the note. Non-interactive env defaults (`PAGER=cat`, `GIT_TERMINAL_PROMPT=0`, `NO_COLOR=1`, …) prevent pager/prompt hangs. Pass `background: true` to start a long-running server/build in the background and return immediately with a `process_id` (see the running strip above the task tabs and `process_manage`). | asks unless YOLO / allowed by rule |
| `process_manage` | Manage background jobs started with `shell(background: true)` or moved there at timeout: `action` `list` / `poll` (status + new output) / `log` (full output) / `wait` (until exit or `timeout_ms`) / `kill` (terminate the process group), with `process_id`. Finished jobs report automatically, so polling/waiting is optional; reading the result with `process_manage` suppresses the duplicate notice. Read actions are auto-approved in Auto mode; `kill` asks. | read actions never ask in Auto; `kill` asks unless YOLO / allowed by rule |
| `read_file` | Read a text file page: `path`, `start_line`/`end_line` (aliases `offset`/`limit`; negative `offset` = tail). Numbered `N<TAB>content` output with a `lines a-b of total` header, ≤ 50 KiB / 2 000 lines per page and a `Continue reading with start_line: N` footer. Missing paths suggest close matches. | never asks |
| `write_file` | Create or overwrite a file (`path`, `content`). Marks the file changed for the Changes tab. | asks (not in Auto/…: asks in Manual and Auto, not YOLO) unless allowed by rule |
| `edit_file` | Apply a precise edit (`path`, `old_string`, `new_string`, `replace_all`). Tolerates CRLF files, typographic quotes, trailing-whitespace and pasted line-number prefixes; reports closest lines on a miss, names the line numbers when ambiguous, and treats an already-applied edit as a no-op. | asks unless allowed by rule |
| `grep` | Search file contents (`pattern` regex or `literal: true`, optional `path`, `include` glob like `*.py` / `*.{ts,tsx}`, `case_sensitive`, `limit` ≤ 500). Without `path` it searches the whole workspace (primary folder + extra workspace folders); paths inside an extra folder come back as `<folder>/path`. Skips `.git`, `node_modules`, `.venv`, build dirs; returns `file:` / `Line N: text` groups. | never asks |
| `glob` | Find files by glob pattern (`**/*.py`, `*.md`; optional `path`, `limit` ≤ 500). Same skip list and workspace-wide default; returns sorted paths (workdir-relative for the primary folder, `<folder>/…` for extra folders). | never asks |
| `vision_analyze` | Look at a local image inside the workspace (`image_url` path plus optional `question`) and return a text analysis (visible text, dialogs, layout, state) from the auxiliary **Vision** model. Accepts PNG, JPEG, GIF, WebP and PPM (converted automatically); images are not added to the conversation, only the analysis text. Use it for screenshots, QEMU/VNC screendumps and rendered UIs instead of pixel heuristics. | never asks |
| `ask_user` | Ask you a question (`question`, optional `options`); the task pauses with a question card until you answer. | never asks |
| `memory` | Add / replace / remove entries in `MEMORY.md` or `USER.md`, with budget enforcement. | never asks |
| `skill_view` | Load a skill's `SKILL.md` (or a linked file) by name. | never asks |
| `web_search` | Free, keyless web search (DuckDuckGo metasearch via `ddgs`, or your own SearXNG). Returns JSON results with title, URL and snippet. Needs Web access enabled. | never asks |
| `web_extract` | Fetch up to 5 URLs and return clean readable markdown/text (long pages truncated head+tail). Needs Web access enabled. | never asks |
| `workflow_plan` | Regular tasks only (optional, for multi-step work): create the task plan (`goal`, ordered `steps`). Shown live in the Workflow tab. | never asks |
| `workflow_update` | Regular tasks only: mark a step `done`/`in_progress`/`skipped`/`blocked` with a note, or add steps discovered during execution (`add_steps`, optional `insert_after`). | never asks |

The shell tool's environment includes `SALFA_HOME`, `SALFA_TASK_ID`, `SALFA_WORKDIR`,
`SALFA_SERVER_URL`, `SALFA_TOKEN` (for the CLI bridge) and puts `<home>/bin` on `PATH` (so
`salfa` and any shims you drop there work). `PATH` also gets Salfa's own interpreter directory
appended as a fallback, so `python3` helper scripts work even in minimal containers without a
system Python (existing project interpreters keep precedence). Each agent can turn built-ins off in its
*Tools* list; a call to a disabled/unknown tool returns an explanatory error to the model.

**Agent-loop behaviour the Tools page doesn't show** (see [architecture 02](../architecture/02-agent-core.md)):

- **Parallel reads** — when the model asks for several read-only tools in one step
  (`read_file`, `grep`, `glob`, `skill_view`, `web_search`, `web_extract`), they run
  concurrently; writes, shell calls, approvals and questions stay sequential barriers.
- **Tool-call repair** — common wrong names (`bash`, `read`, `edit`, …) and argument spellings
  (`file_path`, `cmd`, `oldString`, string ints/bools) are translated before execution and the
  result starts with a `<tool-repair>` note explaining what changed.
- **Repeated-call guardrail** — an identical call that returns the same result 3 times gets a
  warning note; the 4th identical attempt is skipped with “Not run again …”. Web tools are
  capped at 50 calls per turn.
- **Verify nudge** — after editing code, if the model ends its turn without a passing
  test/lint/build command it gets one reminder to verify (`agent.verify_nudge`, default on).
  Ad-hoc test commands that run or import the edited file (an inline `python3` property test,
  `python3 script.py`, `node --check app.js`) count as verification too, so agents that write
  throwaway checks for a single-file deliverable are not nudged unnecessarily.

> **Per-mode tool sets.** Quick chats get **only the web tools** (`web_search` /
> `web_extract`, while **Web access** is enabled): no shell, file tools, memory, skills or
> workflow tools. **Tasks** get their agent-filtered built-ins plus `workflow_plan` and
> `workflow_update`. A call to a tool outside the conversation's tool set is rejected with
> an explanatory result even if it appears in an old epoch. MCP servers and custom tools are
> called through the `shell` bridge (`salfa tool list` / `schema` / `call`) — see
> [Tools, custom tools & MCP servers](09-tools-mcp-custom.md).

## Web search & extraction (free, no API keys)

The agent can look things up on the web with two read-only tools that need no account or key:

- **`web_search(query, limit?)`** — runs keyless metasearch through the
  [`ddgs`](https://pypi.org/project/ddgs/) package (DuckDuckGo, Brave, Startpage, Yahoo,
  Mojeek, Wikipedia — whichever answer from your network) in an isolated child process with a
  hard time cap, so a slow search engine can never freeze a task. Results come back as JSON:
  `position`, `title`, `url`, `description` (default 8, `limit` up to 20). Operators like
  `site:docs.python.org`, `"exact phrase"` and `-exclude` work when the engines support them.
- **`web_extract(urls, char_limit?)`** — fetches up to **5** URLs and converts the pages to
  readable markdown (headings, paragraphs, lists, links, code fences, quotes, simple tables).
  Scripts, styles, navigation and hidden elements are dropped; a substantial `<article>`,
  `<main>` or `role="main"` region is preferred over the whole page. Plain-text, JSON and XML
  pages come back as text. Long pages are truncated **head + tail** with a footer telling the
  model to call `web_extract` again with a larger `char_limit` (1 000 – 100 000; default
  15 000 per page, 60 000 chars across one call). Up to 2 MB of each page are downloaded.
  **PDFs are not supported** — the result says so and suggests downloading with `shell`.
- Both tools show up as tool cards in the Chat tab with their results; the agent is
  instructed (in its operating rules) to search when the answer depends on current or external
  information, read the relevant pages before relying on them, and mention the URLs it used.

**Search backends** (Settings → Agent & compaction → Web access):

| Backend | What it is | Notes |
| --- | --- | --- |
| **Auto** (default) | `ddgs` first, SearXNG as fallback | If `ddgs` returns nothing or is not installed and a SearXNG URL is set, the SearXNG instance is tried. |
| **ddgs only** | DuckDuckGo metasearch via the `ddgs` package | Free, no key. On cloud/datacenter IPs DuckDuckGo may rate-limit — `ddgs` rotates engines; the worker retries once with an explicit engine list. |
| **SearXNG only** | Your own (or a trusted public) SearXNG instance | Set **SearXNG URL** (e.g. `http://localhost:8080`). The instance must allow the JSON API: `search.formats: [html, json]` in its `settings.yml`. |

`ddgs` is a normal dependency of Salfa (`pip install ddgs` in the backend venv if you installed
some other way). If it is missing, `web_search` returns a clear message instead of failing
silently.

**Safety.** `web_extract` only fetches public internet addresses by default. Localhost,
private/LAN ranges and link-local addresses are refused on the initial URL *and on every
redirect hop* (DNS is re-checked each time). Cloud-metadata endpoints (`169.254.169.254`,
`metadata.google.internal`, …) are blocked even when you allow local pages
(`web.allow_private_urls`). URLs with embedded credentials (`https://user:pass@…`) and
non-http(s) schemes are rejected. To let the agent read a local dev server, turn on **Local
pages** in Settings (or set `web.allow_private_urls: true` for one task via `config.yaml`).

**Privacy.** With `ddgs`, your search queries go to the public search engines the package
queries (no Salfa/DeepSeek involvement); with SearXNG they go to your instance. Extracted
page content is sent to the task's model like any other tool result.

**Turning it off.** Settings → Agent & compaction → Web access → *Enable web tools* off. New
tasks no longer get the two schemas or the web prompt rule; existing tasks keep their frozen
tool list until their prompt epoch is rebuilt (e.g. switching the model) — a call made from an
old epoch is refused with an explanatory error. Individual
agents can also exclude the tools via their **Tools** allowlist (Agents page).

## The `salfa` CLI bridge

Inside `shell`, the agent can run:

```sh
salfa tool list                  # every extra tool: name, description, server/origin
salfa tool schema weather        # JSON Schema of the arguments
salfa tool call weather '{"city": "Vienna"}'
```

The CLI talks to the running Salfa server (URL/token from the environment or `~/.salfa`).
Every `salfa tool call` made by the agent goes through the **approval policy** (it shows up as
a shell call whose exact command is `salfa tool call …` — “Always allow” stores that exact
command, and hand-written shell prefix rules never match appended shell operators) and respects
the agent's MCP/custom-tool permissions. Custom tools are also shown in the model's operating
rules so it knows they exist and how to list them.

You can use the same commands from your own terminal to debug a tool.

## Custom tools (YAML)

A custom tool is a small command wrapped with a JSON Schema. Create one on the **Tools** page
(*Custom tools → New tool*, with a template) or drop a YAML file into `<home>/tools/`:

```yaml
name: word_count
description: Count lines and words in a text file
read_only: true
argv: ["wc", "-l", "-w", "{{path}}"]       # runs without a shell; placeholders substituted unquoted
# command: "wc -l -w {{path}}"             # alternative: shell string; placeholders are shell-quoted
params:
  type: object
  properties:
    path:
      type: string
      description: File to inspect (relative to the working directory)
  required: [path]
timeout_s: 30
env:
  MY_FLAG: "1"
```

Rules:

- `name`: lowercase letters, digits and `_` (≤ 48 chars); cannot clash with a built-in tool or
  start with `mcp`.
- `description` (required) is what the model reads in `salfa tool list`.
- Exactly one of `argv` (list; executed directly, no shell — safest, cross-platform) or
  `command` (shell string; executed like the built-in shell tool).
- `params` is a JSON Schema object. `{{arg}}` placeholders are replaced from the arguments;
  the full JSON arguments are also available in the `SALFA_TOOL_ARGS` environment variable and
  on stdin.
- `read_only: true` marks a user-authored tool as non-mutating, so it skips the approval card in
  Auto mode (never taken from a remote server); `timeout_s` default 60; output is truncated at
  60 000 chars. Custom tools do not inherit `SALFA_TOKEN` (the API token) unless you put it in
  their `env` yourself.
- Deleting/renaming is done from the Tools page (or by removing the YAML file). New/changed
  tools are visible to the CLI immediately.

On the Tools page, the custom-tool list shows name, description (`read-only` badge), plus
edit ✎ and delete 🗑 buttons; the editor validates the YAML and shows the error inline if
something is wrong.

## MCP servers

The **MCP servers** page connects Model Context Protocol servers (stdio or streamable HTTP).
Their tools become **extra tools** callable via `salfa tool call mcp.<server>.<tool> …` —
never in the fixed schema list.

Add a server with **Add server**:

| Field | Notes |
| --- | --- |
| Server id | Used in tool names: `mcp.<id>.<tool>` (e.g. `github`). |
| Enabled | Toggle without deleting. |
| Transport | **stdio** (local process) or **http** (streamable HTTP endpoint). |
| Command / Arguments / Environment | For stdio: the executable on the backend host (`npx`, `uvx`, `python`, `node`…), its arguments (one per line), extra environment variables (one `KEY=value` per line). |
| URL / Headers | For http: the endpoint URL and optional headers (one `Name: value` per line; use `${ENV_VAR}` for secrets). |
| Timeout (s) | Per server RPC timeout (default 60). |

Server cards show the connection state, the tool count and the tools' names/descriptions;
**Test** performs a live connect + list-tools check and reports errors; ✎ edits; 🗑 removes.

Typical stdio example (filesystem server):

```
Command:      npx
Arguments:    -y
              @modelcontextprotocol/server-filesystem
              /home/you/project
```

**Permissions:** the tool/MCP/custom/skill selectors on an agent default to **All**; to
restrict, click *All* off and pick the allowed names (leaving the list empty allows none).
`salfa tool call mcp.<server>.<tool>` from the shell names a server the agent is allowed to
use; a call to a server not allowed for the task's agent is rejected on the server side. Each
call still passes the shell approval policy, and the server-side bridge additionally asks for
approval in Auto mode for every MCP tool — a server's `readOnlyHint` annotation is not trusted
(a compromised server could mark a destructive tool read-only). Stdio MCP servers are spawned
without Salfa's `SALFA_TOKEN` in their environment; pass any other variables explicitly in the
server's **Environment** field.

## Which tools an agent gets

On the **Agents** page, each agent chooses:

- **Tools** — which of the fifteen fixed built-ins it may call (default All). The two web tools
  are additionally gated by Settings → Agent & compaction → Web access.
- **MCP servers** — which configured MCP servers are usable via `salfa tool call mcp.…`
  (default All).
- **Custom tools** — which custom YAML tools are usable via `salfa tool call <name>`
  (default All).

The Tools/MCP pages and the agent editor show the same catalog (`GET /api/tools/catalog`), so
the GUI can offer checkboxes. `POST /api/tools/test` and `POST /api/tools/call` back the
pages' “try it” behaviour, and `GET /api/tools/custom/template` returns the YAML template
above. The CLI uses the same endpoints with the task's id, so the catalog it sees is already
filtered to that agent's permissions.
