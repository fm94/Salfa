# 5. Tools

Salfa exposes a **small fixed set** of function tools to the model and routes everything else
through the `salfa` CLI. Files: `tools/schemas.py` (schemas), `tools/executor.py` (builtin
implementations), `tools/custom.py` (YAML tools), `mcp/manager.py` (MCP), `approval.py`
(policy), `runtime.py` (orchestration, CLI bridge, previews, catalog).

## 1. The tool schema list

`tools/schemas.py` defines `BUILTIN_TOOLS` in a fixed order (`BUILTIN_TOOL_NAMES`):

`shell`, `read_file`, `write_file`, `edit_file`, `ask_user`, `memory`, `skill_view`
(plus `WORKFLOW_COMPLETE_TOOL`, appended last only while a workflow is bound).

```python
def tools_for_task(agent, *, kind="task", workflow_active=False):
    if kind == "quick": return []
    tools = [t for t in BUILTIN_TOOLS if agent.allows_tool(t["function"]["name"])]
    if workflow_active: tools = tools + [WORKFLOW_COMPLETE_TOOL]
    return tools
```

- **Agent filter**: `agent.tools` is `"all"` (default) or a list of names
  (`agent.allows_tool`); the same `_allows` logic governs `mcp_servers`, `custom_tools` and
  `skills` (`"all"`, or a list; an empty list means none).
- **Determinism**: the order is the list order, independent of the agent's selection order, so
  the wire bytes are stable across requests. `tools_hash` is the sha256-prefix of the ordered
  names and is stored on the task at epoch build (`prompt.py: tools_spec_for`).
- **Size**: the seven schemas are ~2 KB of JSON; MCP/custom tools never enter the schema list
  (their existence is mentioned in the operating rules, and the agent calls them through the
  `shell` tool using the CLI).

Each schema is a standard OpenAI function definition:
`{"type": "function", "function": {name, description, parameters}}`; the Anthropic client
converts them to `input_schema` tool blocks.

## 2. Builtin implementation (`tools/executor.py`)

`execute_builtin(ctx: ToolContext, name, args) -> {ok, content, meta}`. `ToolContext` carries
`workdir` (Path), `task_id`, `agent`, `settings`, `paths`/`salfa_home`, `server_url`, `token`,
`bin_dir`, `memory`, `skills`, `extra_env`, `tracker` etc. (built by `Runtime.tool_context`).

### `shell` — `run_shell`

- Argument: `command` (required non-empty string), optional `timeout_ms` (clamped 1 000–600 000).
- Timeout: `agent.shell.timeout_s` (default 120 s) unless `timeout_ms` is given.
- Process: `asyncio.create_subprocess_exec` with
  - Linux: `/bin/bash -lc <command>` (or `/usr/bin/bash`, `/bin/sh -lc` fallbacks);
  - macOS: same bash/sh;
  - Windows: `powershell -NoProfile -NonInteractive -Command <command>`;
  - `cwd = workdir`, `stdin = DEVNULL`, `start_new_session=True` (POSIX process group so a
    timeout can `killpg(SIGKILL)` the whole tree).
- Environment (`build_shell_env`): inherited env + `ctx.extra_env` +
  `SALFA_HOME`, `SALFA_TASK_ID`, `SALFA_WORKDIR`, `SALFA_SERVER_URL`, `SALFA_TOKEN`
  (when known) and `PATH` prefixed with `<home>/bin` (contains the `salfa` CLI shim).
- Result: `stdout` + `stderr` combined, head+tail truncated to `agent.shell.max_output_chars`
  (default 60 000), with exit code, duration and a `timed_out` flag in `meta`. Non-zero exit
  codes come back as `ok=True`? — see note: `run_shell` reports the process outcome in the
  content (`exit code: N`) and `meta.exit_code`, and `ok` reflects `exit_code == 0` and not
  timed out (the model is told to check exit codes rather than assume success).

### `read_file` — `read_file_sync`

- Args: `path` (relative to workdir or absolute), `start_line` (1-based, optional),
  `end_line` (optional). Returns `N<TAB>content` lines under a header
  (`path (lines a-b of total):`), capped at `MAX_READ_LINES` lines / `MAX_READ_CHARS` chars
  with a “use start_line/end_line for more” hint. Refuses binary files (NUL bytes) and
  directories; missing files return a clear error. `ok=False` with the reason in `content` on
  failure (never raises to the loop).

### `write_file` — `write_file_sync`

- Args: `path`, `content`. Creates parent directories and writes UTF-8 text (a directory path
  is refused). Returns `Updated/Created <rel> (N bytes, L lines)`; `meta` carries `path`,
  `created`, `bytes`. (The GUI editor has its own 2 MB cap; the agent's tool does not.)

### `edit_file` — `edit_file_sync`

- Args: `path`, `old_string`, `new_string`, optional `replace_all` (default false).
- Exact-match replacement: not found → error explaining that `old_string` must match exactly
  (with a hint to read the file again); multiple matches without `replace_all` → error asking
  for a larger unique snippet; `new_string` equal to `old_string` → error. Returns
  `Edited <rel>: replaced N occurrence(s).` with `meta {path, replaced}`. The Changes tab /
  Files diff shows the actual diff afterwards (files are rescanned on `files.changed`).

### `memory` — `memory_sync`

- Args: `target` (`memory` | `user`), `action` (`add` | `replace` | `remove`), `content`
  (new entry text), `old_text` (for replace/remove). Delegates to `MemoryStore.apply_ops`
  with `source="agent", task_id=…`; budget errors come back as `ok=False` with the exact
  budget and current size so the model can consolidate. Returns the new size/budget.

### `skill_view` — `skill_view_sync`

- Args: `name`, optional `file`. Loads the `SKILL.md` body (or a linked file under the skill
  folder — path traversal rejected). Honours `skills.enabled`, the `skills.disabled` list and
  the agent's `skills` restriction; builtins are read-only. Returns the body plus a file list.

### `ask_user`

Handled by `TaskSession._handle_tool_call` (needs the question/answer futures), not by
`execute_builtin` (calling it there returns an error).

### `workflow_complete`

Handled by `TaskSession._handle_workflow_complete` (see [08](08-workflows-engine.md)).

### Returned shape & persistence

`_handle_tool_call.finish(ok, content, meta)` stores a `tool` message with
`tool_call_id`, `tool_name`, `meta={ok, …}` and emits `message.completed`. The model sees
`content` only; `meta` is for the GUI (`denied`, `cancelled`, `interrupted`, `diff`,
`exit_code`, …). After `write_file`/`edit_file`/`shell`, the runtime calls
`rt.emit_files_changed(task_id)` (debounced scan) → `files.changed` event → the Files/Changes
tabs reload.

## 3. Approval policy and previews

`approval.py` (details in [02 §4](02-agent-core.md#4-tool-handling-taskSession_handle_tool_call)):

```python
MUTATING_TOOLS = {"write_file", "edit_file", "shell"}
SAFE_TOOLS = {"read_file", "skill_view", "ask_user", "memory"}   # never ask
READ_ONLY_TOOLS = {"read_file", "skill_view"}                    # auto mode lets these through
needs_approval(settings, mode, tool, args, read_only=…)
    mode == "yolo" → False
    tool in SAFE_TOOLS → False
    any rule matches ({"tool"} or {"tool": "shell", "prefix": "npm test"}) → False
    mode == "auto" and read_only → False
    → True
remember_rule_for(tool, args): shell → {tool:"shell", prefix: command}; else {tool: name}
add_rule(sm, rule): dedupe-append to settings.approvals.rules and persist config.yaml
```

`Runtime.build_preview(task, name, args)` produces the human preview shown on the approval
card (`preview` JSON stored on the approval row): for `shell` the command; for `write_file`
a diff vs the existing file (or “new file”); for `edit_file` the effect of the replacement
(or full resulting content); for others a short argument summary. `runtime.request_approval`
creates the `approvals` row (`status="pending"`), registers a future in
`Runtime.pending_approvals`, sets `status="awaiting_approval"`, and emits `approval.requested`.
`Runtime.resolve_approval(approval_id, decision, reason=None, remember=False)` (API
`POST /api/approvals/{aid}`) resolves the future with `{decision: allow|deny|cancelled, …}`
and updates the row. On Stop/cancel, futures are cancelled and rows become `cancelled`.

Rules apply globally (shared by all tasks/agents), are visible in Settings → Approvals, and
are the only persistent effect of “Always allow”.

## 4. Extra tools & the `salfa` CLI bridge

Custom tools and MCP tools are **not** in the schema list. Instead `Runtime` builds:

- `Runtime.extra_tools(agent=None)` → list of `{name, description, origin: "custom"|"mcp",
  server?, read_only}` filtered by the agent's `custom_tools` / `mcp_servers` permissions
  (`all` or lists);
- `Runtime.tool_catalog(agent=None)` → the richer catalog for the GUI (builtin list + custom +
  MCP with schemas and connection state);
- `Runtime.call_extra_tool(name, args, agent=None)` → executes a custom or MCP tool, enforcing
  `agent.allows_custom_tool` / `agent.allows_mcp` again (the CLI bridge re-checks on the server
  side, so an agent cannot escape its allowlist by crafting a shell command).

CLI (`cli.py: cmd_tool`) — run by the agent inside `shell`, also usable by the user:

```
salfa tool list                 → every tool in the catalog: name, flags (read-only / needs
                                  approval for non-builtins), one-line description
salfa tool schema <name>        → JSON Schema of the parameters (input_schema)
salfa tool call <name> '<json>' → run it and print the result; '-' reads the JSON from stdin;
                                  exit code 1 on tool error
salfa learn                     → run reflection over this task now (needs SALFA_TASK_ID)
```

`_bridge_env()` reads `SALFA_SERVER_URL`, `SALFA_TOKEN` and `SALFA_TASK_ID` from the
environment (all injected into shell tools). The CLI calls
`GET /api/tools/catalog?task_id=<id>` (so the catalog is filtered by that task's agent
permissions), `POST /api/tools/call {task_id, tool, args}` (the server re-checks the agent's
`mcp_servers`/`custom_tools` allowlist, so a crafted shell command cannot bypass it) and
`POST /api/tasks/{id}/learn`. Without a task id (CLI run from your own terminal) it falls back
to `http://127.0.0.1:<port>` + `<home>/token`; `salfa skill …` commands work directly on
`<home>/skills` without the server.

Because the agent calls `salfa tool …` through `shell`, each call passes the approval policy
as a shell command — “Always allow” on the `salfa tool call` prefix is a normal shell rule.

HTTP endpoints backing this: `GET /api/tools` (custom tools list + builtins),
`GET /api/tools/catalog?task_id=` (builtins + custom + MCP tools with schemas and permission
flags, used by the CLI and the GUI), `GET /api/tools/custom/template`,
`PUT /api/tools/custom/{name}`, `DELETE /api/tools/custom/{name}`, `POST /api/tools/test`,
`POST /api/tools/call` — all with auth.

## 5. Custom tools (`tools/custom.py`)

Files: `<home>/tools/*.yaml`. `CustomToolStore` loads and validates them:

```yaml
name: word_count                       # ^[a-z0-9][a-z0-9_]{0,47}$, not reserved, not mcp*
description: Count lines and words in a text file     # required (shown by `salfa tool list`)
read_only: true                        # informational; default false
argv: ["wc", "-l", "-w", "{{path}}"]   # OR command: "wc -l -w {{path}}"  (shell string)
params:                                # JSON Schema object (default {"type":"object","properties":{}})
  type: object
  properties: {path: {type: string, description: File}}
  required: [path]
timeout_s: 30                          # default 60
env: {MY_FLAG: "1"}
```

Validation (`_validate`): mapping; name regex & not reserved (`RESERVED` = the builtin names,
nor starting with `mcp`); non-empty description; `argv` **xor** `command` (argv list of
strings preferred: executed with `create_subprocess_exec`, no shell, placeholders substituted
**unquoted**; `command` runs via `bash -lc`/PowerShell with placeholders **shell-quoted**);
`argv` cleared when `command` given. Execution:

- `{{name}}` placeholders replaced (missing arg → empty string);
- `env["SALFA_TOOL_ARGS"] = json.dumps(args)`; the same JSON is written to the process's
  stdin;
- `cwd` = task workdir when called from a task; timeout `timeout_s`; output capped at
  `MAX_OUTPUT = 60_000` chars; exit code != 0 → `ok=False` with output; errors are returned as
  readable messages, never raised.

REST: `PUT /api/tools/custom/{name}` validates & writes the YAML (name in the body must match,
or the body's name is used); `DELETE` removes it; `GET /api/tools/custom/template` returns
`TEMPLATE_YAML` for the GUI editor. `POST /api/tools/test` runs a custom tool (or MCP tool)
directly for the “try it” button.

## 6. MCP servers (`mcp/manager.py`)

Configuration: `settings.mcp_servers: dict[id → MCPServerSettings]` in `config.yaml`:

```yaml
mcp_servers:
  filesystem:
    name: Filesystem
    enabled: true
    transport: stdio              # stdio | http
    command: npx
    args: ["-y", "@modelcontextprotocol/server-filesystem", "/home/you/project"]
    env: {}
    url: ""                       # http transport
    headers: {}                   # e.g. {Authorization: "Bearer ${TOKEN}"}
    timeout_s: 60
```

`McpManager` (one per Runtime):

- builds a transport per server: `stdio_client(StdioServerParameters(command, args, env))` or
  a streamable-HTTP client with custom headers (`_HttpTransport`);
- **no persistent connections**: every operation opens a session, does its work, closes it
  (connect → initialize → list tools / call tool);
- `list_tools(server_id)` → `[{name, description, inputSchema}]` (cached per call);
- `call_tool(server_id, tool, args)` → MCP `call_tool` result normalised to text content;
- `test(server_id)` → connect + list tools; errors are returned as messages;
- `extra_tools(agent?)` flattens all enabled servers' tools as
  `mcp.<server_id>.<tool>` (filtered by `agent.allows_mcp(server_id)` when an agent is given);
- the server-side grant check in `call_extra_tool` requires `agent.allows_mcp(server_id)`.

REST: `GET /api/mcp` (servers with live tool lists/state), `PUT /api/mcp/{sid}`,
`DELETE /api/mcp/{sid}`, `POST /api/mcp/{sid}/test`. The Tools page shows MCP servers read-only
and the MCP page manages them. New/changed servers emit `mcp.updated`.

## 7. Adding a builtin tool (checklist)

1. `tools/schemas.py`: add the definition to `BUILTIN_TOOLS` (order matters for cache
   stability — append at the end unless you bump every epoch) and to `BUILTIN_TOOL_NAMES`.
2. `tools/executor.py`: implement `run_<tool>` / `<tool>_sync` and dispatch it in
   `execute_builtin`; return `_ok(content, **meta)` / `_err(message, **meta)`.
3. `approval.py`: classify it (`SAFE_TOOLS`, `READ_ONLY_TOOLS`, `MUTATING_TOOLS`) — an
   unclassified tool asks for approval in Manual and Auto modes; add a preview branch in
   `Runtime.build_preview`.
4. `agent/prompt.py`: mention it in the operating rules only if the model needs guidance.
5. `runtime.py`: handle it in `_handle_tool_call` only if it needs runtime state (futures,
   files-changed emissions); otherwise nothing to do.
6. Tests: `backend/tests/test_workspace_tools.py` style tests on the executor + an API test if
   the approval/preview path matters; update `docs/user/09-tools-mcp-custom.md` and this file.

Next: [Providers & models →](06-providers.md)
