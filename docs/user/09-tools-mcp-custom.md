# 9. Tools, custom tools & MCP servers

Salfa is deliberately frugal with tool schemas, because every tool definition sits at the
front of every request and costs tokens/cache:

- **Built-in tools** are a tiny fixed set, always offered in the same order (except when the
  agent disables some or the task is a quick chat, which gets none).
- **Extra tools** — custom YAML tools and MCP server tools — are *not* in the model's schema
  list. The agent discovers and calls them through the **`salfa` CLI** inside the `shell`
  tool (`salfa tool list`, `salfa tool schema <name>`, `salfa tool call <name> '<json>'`),
  which keeps the prompt small and the prefix cache stable.

The **Tools** page lists the built-ins, lets you create/edit/delete custom tools, and shows
MCP servers (managed on the **MCP servers** page).

## Built-in tools

| Tool | What it does | Approval |
| --- | --- | --- |
| `shell` | Run a shell command in the working directory. Linux/macOS: `/bin/bash -lc` (falls back to `/bin/sh -lc`); Windows: `powershell -NoProfile -NonInteractive -Command`. Timeout `agent.shell.timeout_s` (default 120 s; the model may pass `timeout_ms` up to 600 000). Output is truncated head+tail to `agent.shell.max_output_chars` (default 60 000). | asks unless YOLO / allowed by rule |
| `read_file` | Read a text file: `path` (relative to the working directory or absolute), `start_line`, `max_lines`. Line-numbered output. Refuses binary files and huge files with clear messages. | never asks |
| `write_file` | Create or overwrite a file (`path`, `content`). Marks the file changed for the Changes tab. | asks (not in Auto/…: asks in Manual and Auto, not YOLO) unless allowed by rule |
| `edit_file` | Apply a precise edit (`path`, `old_string`, `new_string`, `replace_all`). Reports a helpful error when `old_string` is missing or ambiguous. | asks unless allowed by rule |
| `ask_user` | Ask you a question (`question`, optional `options`); the task pauses with a question card until you answer. | never asks |
| `memory` | Add / replace / remove entries in `MEMORY.md` or `USER.md`, with budget enforcement. | never asks |
| `skill_view` | Load a skill's `SKILL.md` (or a linked file) by name. | never asks |
| `workflow_complete` | Only when a workflow is bound: mark the current stage complete with a one-line summary. | never asks |

The shell tool's environment includes `SALFA_HOME`, `SALFA_TASK_ID`, `SALFA_WORKDIR`,
`SALFA_SERVER_URL`, `SALFA_TOKEN` (for the CLI bridge) and puts `<home>/bin` on `PATH` (so
`salfa` and any shims you drop there work). Each agent can turn built-ins off in its
*Tools* list; a call to a disabled/unknown tool returns an explanatory error to the model.

> Quick chats get **zero** tools. `workflow_complete` is added only while a workflow is bound
> to the task.

## The `salfa` CLI bridge

Inside `shell`, the agent can run:

```sh
salfa tool list                  # every extra tool: name, description, server/origin
salfa tool schema weather        # JSON Schema of the arguments
salfa tool call weather '{"city": "Vienna"}'
```

The CLI talks to the running Salfa server (URL/token from the environment or `~/.salfa`).
Every `salfa tool call` made by the agent goes through the **approval policy** (it shows up as
a shell call whose command starts with `salfa tool call`, so "Always allow" on that prefix
skips future confirmations) and respects the agent's MCP/custom-tool permissions. Custom tools
are also shown in the model's operating rules so it knows they exist and how to list them.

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
- `read_only: true` marks the tool as non-mutating (it doesn't trigger approval-related change
  scanning); `timeout_s` default 60; output is truncated at 60 000 chars.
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
call is still a shell command, so the approval system applies as described above.

## Which tools an agent gets

On the **Agents** page, each agent chooses:

- **Tools** — which of the seven fixed built-ins it may call (default All).
- **MCP servers** — which configured MCP servers are usable via `salfa tool call mcp.…`
  (default All).
- **Custom tools** — which custom YAML tools are usable via `salfa tool call <name>`
  (default All).

The Tools/MCP pages and the agent editor show the same catalog (`GET /api/tools/catalog`), so
the GUI can offer checkboxes. `POST /api/tools/test` and `POST /api/tools/call` back the
pages' “try it” behaviour, and `GET /api/tools/custom/template` returns the YAML template
above. The CLI uses the same endpoints with the task's id, so the catalog it sees is already
filtered to that agent's permissions.
