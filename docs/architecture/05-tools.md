# 5. Tools

Salfa exposes a **small fixed set** of function tools to the model and routes everything else
through the `salfa` CLI. Files: `tools/schemas.py` (schemas), `tools/executor.py` (builtin
implementations), `web.py` + `web_worker.py` (free web search & page extraction),
`tools/custom.py` (YAML tools), `mcp/manager.py` (MCP), `approval.py` (policy), `runtime.py`
(orchestration, CLI bridge, previews, catalog).

```mermaid
flowchart LR
    A["assistant message: tool_calls[]"] --> B{"_run_tool_batch"}
    B -->|"consecutive parallel-safe calls<br/>read_file · grep · glob · skill_view · web_* · vision_analyze · subagent<br/>shell when no approval is required"| C["_handle_parallel_reads<br/>asyncio.gather — rows persisted in call order"]
    B -->|"write/edit · memory · ask_user · workflow_plan/update<br/>MCP/custom · process_manage · calls needing approval"| D["_handle_tool_call<br/>sequential barrier"]
    C --> P["_prepare_call: JSON parse<br/>+ repair_tool_call (+ note)"]
    D --> P
    P --> Q{"guardrail: identical call<br/>already returned same result 3×?"}
    Q -- blocked --> R["tool message ok=false, guardrail=true"]
    Q -- ok --> S["approval gate (approval.py)<br/>auto mode: read-only pass"]
    S --> T["execute_builtin → tools/executor.py"]
    T --> U["limit_output: head+tail cap<br/>full text spilled to file"]
    U --> V["tool message + WS message.completed"]
```

## 1. The tool schema list

`tools/schemas.py` defines `BUILTIN_TOOLS` in a fixed order (`BUILTIN_TOOL_NAMES`):

`shell`, `process_manage`, `read_file`, `write_file`, `edit_file`, `grep`, `glob`, `vision_analyze`, `ask_user`,
`memory`, `skill_view`, `web_search`, `web_extract` — the web pair is filtered out whenever
`settings.web.enabled` is false (`WEB_TOOL_NAMES`) — plus `WORKFLOW_TOOLS` (`workflow_plan`,
`workflow_update`), appended last only while the task's `workflow_enabled` toggle is on (quick
chats never get them). Quick chats normally get only the web pair; `skill_view` joins them
only when the chat has selected skills (non-empty `skills_enabled`).

`vision_analyze` looks at a local image inside the workspace (PNG/JPEG/GIF/WebP/PPM; PPM is
converted to PNG with a stdlib-only encoder in `tools/vision.py`) by calling the auxiliary
`vision` target (default: the task model) with an OpenAI-style `image_url` data URL and
returning only the text analysis; usage is logged under purpose `vision`. It sits in
`SAFE_TOOLS` (never triggers approval) and is excluded from subagent tool sets.

`grep` (regex/literal content search with `include` glob filters) and `glob` (path search) are
first-class read-only tools (OpenCode's read/grep/glob trio): they replace dozens of
`shell: grep -rn …` calls, inherit the search skip list
(`.git`, `node_modules`, `.venv`, `__pycache__`, `dist`, `build`, …), cap previews at 2 000
chars per line and are auto-approved in *auto* mode because they sit in `READ_ONLY_TOOLS`.

**Why the file tools stay (token budget).** The 13 core schemas serialise to ~10.9 KB of JSON;
with `subagent` ~12.4 KB, with the two workflow tools ~13.3 KB at most (≈ 3.4k tokens) —
identical bytes on every request, so it is a cache hit; a default task (subagent on, workflow
off) sends ~12.4 KB (~3.1k tokens) of tool schemas and **zero** tool-definition text inside
the system prompt (the prompt only names tools in its rules and CLI bridge hint).
`read_file` + `write_file` + `edit_file` + `grep` + `glob` are ~5.7 KB. Dropping the file tools
in favour of shell would save only a cached prefix slice while costing more in practice: every
`cat`/`sed`/`python` edit adds an extra model round trip (extra latency + a fresh uncached
step), and `write_file`/`edit_file` are what produce hunk-level change review, approval previews
and reliable revert. Turn count is reduced through the prompt rules and the loop instead
(independent calls in one step run in parallel — OpenCode-style — don't re-read unchanged
files, act instead of narrating) — fewer steps is both faster and cache-friendlier, because
each step re-sends a prefix that is mostly cached.

**Parallel tool execution (OpenCode parity).** `_run_tool_batch` groups consecutive calls that
are safe to run at once: `READ_ONLY_TOOLS` (`read_file`, `grep`, `glob`, `skill_view`,
`web_search`, `web_extract`), `vision_analyze`, `subagent`, and `shell` calls for which the
current approval policy requires no user decision (`_is_parallel_call`). They execute through
`asyncio.gather` and their tool rows are persisted in the original call order, so the
transcript stays deterministic. Writes/edits, `memory`, `ask_user`, workflow tools,
`process_manage`, MCP/custom tools and any call that needs an approval card remain sequential
barriers; `shell` batches in *ask*/*auto* mode fall back to sequential approval handling.

```python
def tools_for_task(agent, *, kind="task", web_enabled=True, subagents_enabled=False,
                   workflow_enabled=False, skills_enabled=False):
    if kind == "quick":
        only = set(WEB_TOOL_NAMES) | ({"skill_view"} if skills_enabled else set())
        return tools_for_agent(agent, web_enabled=web_enabled, only=only)
    tools = tools_for_agent(agent, web_enabled=web_enabled)
    if subagents_enabled and agent.allows_tool("subagent"):
        tools = [*tools, *SUBAGENT_TOOLS]
    if workflow_enabled:
        tools = [*tools, *WORKFLOW_TOOLS]
    return tools

def tools_for_agent(agent, *, web_enabled=True, only=None):
    out = []
    for t in BUILTIN_TOOLS:
        name = t["function"]["name"]
        if only is not None and name not in only: continue
        if not web_enabled and name in WEB_TOOL_NAMES: continue
        if agent.allows_tool(name): out.append(t)
    return out
```

- **Quick chats** pass `only=WEB_TOOL_NAMES` (plus `skill_view` only when the chat has a
  non-empty selected skill index), so they get `web_search` + `web_extract` (while
  `web.enabled` and the agent allows them) and nothing else by default — no shell, files,
  memory, skills or workflow tools. The runtime rejects a model call to any other tool
  (`_handle_tool_call` / `_handle_parallel_reads`), so a stale epoch cannot use one.
- **Tasks** get the agent-filtered builtins + `SUBAGENT_TOOLS` while subagents are enabled +
  `WORKFLOW_TOOLS` only while `task.workflow_enabled` is on. `workspace(task)` returns `[]`
  for quick chats, which makes task branches, PR links, `extra_dirs` updates and
  `@references` inapplicable.
- **Skill selection**: `TaskContext`/`ToolContext.skills_enabled` carries the per-chat
  selection (`_skills_selection(task)`; quick chats with `None` become `[]`). `skill_view`
  refuses any name outside that selection and the prompt only lists selected skills; regular
  tasks still expose `skill_view` as a schema (agent filter permitting) so an explicit
  selection can load bodies, while quick chats only get the schema when their selection is
  non-empty. Empty selection removes the `# Skill index` section, rules mention and (for
  quick chats) the schema.
- **Agent filter**: `agent.tools` is `"all"` (default) or a list of names
  (`agent.allows_tool`); the same `_allows` logic governs `mcp_servers`, `custom_tools` and
  `skills` (`"all"`, or a list; an empty list means none).
- **Setting gate**: `web.enabled` (default true) decides whether the two web schemas are
  offered. It is read at epoch build (`build_epoch_payload` → `tools_spec_for(..., web_enabled=...)`)
  and on every request (`task_tools(task, agent, settings)` in `_step_once`
  / `estimate_prompt_tokens`), so the epoch's `tools_hash` matches the request. Toggling it
  starts a different tool list — it applies to new tasks, or to an existing task once its
  prompt epoch is rebuilt (model switch, workflow/skills toggle, API reload-context); until
  then a web call is rejected by the runtime gate (`WEB_TOOL_NAMES` check). Without a `settings`
  argument, `task_tools` includes the web tools.
- **Subagent gate**: `tools_for_task(..., subagents_enabled=True)` appends `SUBAGENT_TOOL` for
  regular tasks. `subagents_enabled_for(task, agent, settings)` is true only when
  `kind=="task"`, `settings.subagents.enabled`, `task.subagents_enabled` and
  `agent.allows_tool("subagent")`; quick chats never get it. `tools_for_subagent` exposes the
  agent-filtered builtins minus `{subagent, ask_user, memory, workflow_plan, workflow_update, vision_analyze}`.
  The desktop/new-task checkbox and Settings → Subagents feed `task.subagents_enabled` and
  `settings.subagents.max_parallel` (clamped 1–10, default 3).
- **Workflow gate**: `workflow_enabled` (task column, default 0) controls the two workflow
  schemas, the `# Execution plan (Workflow tab)` prompt section and `<workflow-status>` tail
  blocks together; `PATCH /api/tasks/{tid} {"workflow_enabled": bool}` or creating with
  `workflow_enabled: true` rebuilds the epoch. Runtime handlers reject workflow calls when the
  flag is off (and always for quick chats).
- **Determinism**: the order is the list order, independent of the agent's selection order, so
  the wire bytes are stable across requests. `tools_hash` is the sha256-prefix of the ordered
  names and is stored on the task at epoch build (`prompt.py: tools_spec_for`).
- **Size**: the 13 base schemas are ~10.9 KB of JSON (~2.7k tokens, counted once in the cached
  prefix); adding `subagent` adds ~1.5 KB when the feature is on, the two workflow tool
  schemas ~2.4 KB while workflow planning is on (max ~13.3 KB / ~3.4k tokens); a default task
  (subagent on, workflow off) sends ~12.4 KB. MCP/custom tools never enter the schema list (their existence is mentioned in the
  operating rules, and the agent calls them through the `shell` tool using the CLI).

Each schema is a standard OpenAI function definition:
`{"type": "function", "function": {name, description, parameters}}`; the Anthropic client
converts them to `input_schema` tool blocks. The shared name sets (`WEB_TOOL_NAMES`,
`WORKFLOW_TOOL_NAMES`) live in `tool_sets.py` and are imported by `tools/schemas.py` and the
runtime. Attachments are **not** tool schemas: images/text files ride on the user message
itself (see [03 §4](03-prompt-and-context.md#4-building-the-model-request) and
[02 §1](02-agent-core.md#1-starting-a-turn-runtimesend_message)).

**Workspace paths (`_resolve` / `_display_path`).** `ToolContext.extra_roots` holds the
additional workspace folders (name → Path) of a multi-root task, filled by
`Runtime.tool_context` from `Runtime.workspace(task)`. Every file tool (`read_file`,
`write_file`, `edit_file`, `grep`, `glob`) and the shell `workdir` argument accept:

- relative paths inside the primary working directory (`src/app.py`);
- `<folder-name>/…` paths into an additional workspace folder (`salfa/backend/app.py`) — the
  name is the one shown in the Location prompt section; if the primary directory really has a
  file at that relative path it wins (use an absolute path to disambiguate);
- absolute paths inside any workspace folder.

Anything else fails with `path escapes the workspace: … (allowed roots: …)`. Tool output
names primary files workdir-relative and extra-folder files as `<folder-name>/<rel>`
(`_display_path`), so every path returned by `glob`/`grep` can be passed straight back to
`read_file`. Walking an extra folder with `grep`/`glob` matches `include`/path patterns
against both `<folder>/<rel>` and `<rel>`.

## 2. Builtin implementation (`tools/executor.py`)

`execute_builtin(ctx: ToolContext, name, args) -> {ok, content, meta}`. `ToolContext` carries
`workdir` (Path), `task_id`, `agent`, `settings`, `paths`/`salfa_home`, `server_url`, `token`,
`bin_dir`, `memory`, `skills`, `extra_env`, `tracker`, `extra_roots` (name → Path for extra
workspace folders), `spill_dir` (built by
`Runtime.tool_context`; `spill_dir = <home>/cache/tool-output/<task_id>`), etc.

Two companion modules keep the executor lean:

- **`tools/output.py`** — the output contract shared by every tool that can produce a lot of
  text: `MAX_LINES = 2 000`, `MAX_BYTES = 50 KiB`, `limit_output(text, max_lines, max_bytes,
  spill_dir, label)` keeps a **head + tail** excerpt joined by
  `[... output truncated: N lines / N chars cut — full output saved to <path>]` and writes the
  complete text into a spill file under `spill_dir` (mini-swe-agent's pattern). Callers get
  `.text`, `.truncated`, `.saved_path` and `.meta()` (`{truncated, output_path, …}`).
- **`tools/repair.py`** — `repair_tool_call(name, args) -> (name, args, notes)`: conservative
  alias/coercion repair of malformed tool calls before validation (name aliases like
  `bash → shell`, parameter aliases like `file_path → path`, scalar coercions, JSON-encoded
  list/dict decoding, dropping unknown keys on closed schemas). Notes are surfaced in the tool
  result as a `<tool-repair>` block (see [02 §4.2](02-agent-core.md)).

### `shell` — `run_shell`

- Arguments: `command` (required non-empty string), optional `workdir` (relative to the
  working directory, `<folder-name>/…` for an extra workspace folder, or absolute — must stay
  inside the workspace), optional `timeout_ms`
  (clamped 1 000–600 000), optional `background` (boolean).
- Background mode (`background: true`): spawns the same shell argv/cwd/environment through
  `ProcessRegistry.spawn` (`processes.py`), returns immediately with `Running in background.`
  + `process_id`/`pid`/`command`/`workdir`/`status: running` (`meta.background`,
  `meta.process_id`, `meta.status`), and the model continues its turn. Output is merged
  stdout+stderr into `<home>/cache/processes/<task_id>/<process_id>.log`; metadata lives in
  the `processes` SQLite table. `meta.exit_code` is `None` so the background start does not
  count as a verification run.
- **Foreground timeout → background (OpenCode semantics).** If a foreground command is still
  running when its timeout fires, `run_shell` **adopts** it into `ProcessRegistry` instead of
  killing it: the process group stays alive, the already-captured output is written to the
  process log, the existing drain tasks keep appending through the registry append hook, and
  the tool result returns immediately with `process_id`/`pid`/`status: running`, partial
  output and a notice (`meta.background=True`, `meta.backgrounded_on_timeout=True`,
  `meta.timeout=True`, `meta.exit_code=None`). The notice tells the model not to start another
  copy and that completion will be reported. With no process registry (direct executor tests)
  the old kill-group fallback remains.
- **Completion notices (OpenCode `<background-result>`).** When a tracked process exits without
  being killed, `ProcessRegistry` reads its log and calls `Runtime._on_process_finished`. The
  runtime appends a user-role message with `meta.kind = "background_result"` and content
  `<background-result kind="shell" id="…" state="completed" command="…" exit_code="…">…</background-result>`
  (output capped to 12 KB head+tail with spill; `</background-result>` escaped). If the task
  worker is running, the message is queued (`active=0`, `queued=true`) and promoted at the
  next turn boundary via `_promote_queued`; if the task is idle, it becomes active and the
  worker auto-resumes. `poll`/`log`/`wait`/`kill` that observe a finished process mark the
  session aware and drop any pending queued notice for that process, so fetching the result
  through `process_manage` never produces a duplicate notification.
- Process management — `process_manage`: `action` (`list`, `poll`, `log`, `wait`, `kill`),
  optional `process_id` (required except `list`), optional `timeout_ms` for `wait` (default
  30 000, clamped 600 000). `poll` returns status + new output since the last poll; `log`
  returns the full log; `wait` returns when the job exits or the timeout fires (`timed_out:
  true` + partial output) and its `exited`/`exit_code: 0` result counts toward the
  verification ledger when the command looks like a verification command. `kill` terminates
  the process group (`SIGTERM`, then `SIGKILL` after 3 s). Actions are scoped to the calling
  task. In *auto* approval mode read actions (`list`/`poll`/`log`/`wait`) bypass approval
  (like `READ_ONLY_TOOLS`) while `kill` asks; `process_manage` is not in `SAFE_TOOLS`.
  Registry events `process.updated` (ephemeral) drive the GUI running strip; `Runtime.task_detail`
  and `GET /api/tasks/{tid}/processes` expose the rows; `POST /api/tasks/{tid}/processes/{pid}/kill`
  backs the GUI stop button. Starting a new server marks stale `running` rows as `lost`;
  server shutdown kills all tracked processes; deleting a task stops its jobs and removes
  their log directory.
- Timeout: `agent.shell.timeout_s` (default 120 s) unless `timeout_ms` is given (max 600 000).
  At the timeout the command moves to the background with its partial output (see above);
  only when no process registry is available does it get killed by process group with
  `exit_code: null` + `meta.timed_out = true`.
- Process: `asyncio.create_subprocess_exec` with
  - Linux: `/bin/bash -lc <command>` (or `/usr/bin/bash`, `/bin/sh -lc` fallbacks);
  - macOS: same bash/sh;
  - Windows: `powershell -NoProfile -NonInteractive -Command <command>`;
  - `cwd` = `workdir` arg or the task's working directory, `stdin = DEVNULL`,
    `start_new_session=True` (POSIX process group so a timeout can `killpg(SIGKILL)` the whole
    tree).
- Environment (`build_shell_env`): inherited env + `ctx.extra_env` + **non-interactive
  defaults applied with `setdefault`** (`PAGER=cat`, `GIT_PAGER=cat`, `MANPAGER=cat`, `LESS=-R`,
  `PIP_PROGRESS_BAR=off`, `PIP_DISABLE_PIP_VERSION_CHECK=1`, `TQDM_DISABLE=1`,
  `GIT_TERMINAL_PROMPT=0`, `GIT_EDITOR=true`, `NO_COLOR=1` — the same set mini-swe-agent ships
  so a pager or credential prompt never hangs a command) + `SALFA_HOME`, `SALFA_TASK_ID`,
  `SALFA_WORKDIR`, `SALFA_SERVER_URL`, `SALFA_TOKEN` (when known) and `PATH` prefixed with
  `<home>/bin` (contains the `salfa` CLI shim). Secrets read from `<home>/.env` are **not**
  exported into `os.environ`, so only variables actually present in the server's environment
  are inherited; `SALFA_TOKEN` is injected for `shell` alone because the `salfa` CLI bridge
  needs it (custom tools and MCP servers get the inherited environment minus `SALFA_TOKEN`).
- Result: `exit_code: N\n` followed by `stdout` + `stderr` (or `(no output)`), capped **head +
  tail** by `limit_output` with the default 30 000-char budget (`agent.shell.max_output_chars`)
  — the overflow is spilled to `<home>/cache/tool-output/<task_id>/shell-*.txt` and named in
  the note (previously the output was simply cut, losing the tail where failures usually
  are). `meta` carries `exit_code`, `duration_ms`, `truncated` (and `output_path` when
  spilled), `timeout`, `cwd`. `ok` reflects `exit_code == 0` and not timed out.

### `read_file` — `read_file_sync`

- Args: `path` (relative to workdir or absolute), `start_line` / `end_line` with **OpenCode
  aliases** `offset` / `limit` (either spelling accepted; a negative `offset` means “last N
  lines”), 1-based. `must_exist=False` in path resolution so a miss can suggest close matches
  (`Did you mean: …`, difflib cutoff 0.55).
- Output: `Read file <rel>, lines a-b of <total>` header, then `N<TAB>content` lines. Pages are
  capped at **50 KiB / 2 000 lines**; a truncated page ends with
  `[Output truncated. Continue reading with start_line: N]` and `meta {next_line, truncated}`.
  An `offset` past EOF returns the tail with a “past the end” note; a single line longer than
  50 KiB is shown as its first 2 000 chars with an explicit notice.
- Refuses binary files (NUL bytes) and directories (the error points at `glob`/`shell`); empty
  files say so explicitly. `ok=False` with the reason in `content` on failure (never raises to
  the loop).

### `write_file` — `write_file_sync`

- Args: `path`, `content`. Creates parent directories and writes UTF-8 text (a directory path
  is refused). Returns `Updated/Created <rel> (N bytes, L lines)`; `meta` carries `path`,
  `created`, `bytes`. (The GUI editor has its own 2 MB cap; the agent's tool does not.)

### `edit_file` — `edit_file_sync`

- Args: `path`, `old_string`, `new_string`, optional `replace_all` (default false).
- The file is read/written with `newline=""` so **CRLF vs LF line endings survive an edit
  byte-for-byte**.
- **Progressive match tiers** (`_locate_edit`, aimed at the failure modes real models hit):
  1. `exact` — literal substring;
  2. `crlf` — LF `old_string` against a CRLF file (the replacement is converted to CRLF);
  3. `unicode` — typographic quotes/dashes/non-breaking spaces normalised to ASCII
     (length-preserving `str.translate`, so spans map back 1:1);
  4. `lines` — whole-line match ignoring trailing whitespace and typographic variants, keeping
     the file's EOL style;
  5. `gutter+N` — strips `N<TAB>`/`N|` line-number prefixes pasted from `read_file` output,
     then retries the tiers above (and the replacement is de-guttered too when it carries the
     same prefixes).
  Non-exact matches are reported in the result (`matched after normalizing line endings (CRLF)
  …`) and in `meta.tier` so the model double-checks the boundary.
- **Errors carry repair hints**: a miss returns `old_string was not found in <rel>` plus
  `Closest lines in the file:` (up to 12 numbered context lines around the two most similar
  file lines, difflib ≥ 0.55) and, when the snippet looks like read_file output, a note about
  the line-number prefixes. Multiple matches without `replace_all` return
  `old_string appears N times in <rel>` plus `Matches:` with line numbers
  (`L41: …`) and the `replace_all: true` hint. An empty `old_string` explains to use
  `write_file` and says “Do not re-send this call unchanged.”
- **Idempotent retry**: if `old_string` is gone but `new_string` (≥ 8 chars) is already in the
  file, the result is `ok=True, meta.already_applied=true` (“No changes needed … appears
  already applied”) instead of an error, so a duplicated call doesn't push the model into a
  re-read loop. `new_string == old_string` is still refused.
- Success: `Edited <rel>: replaced N occurrence(s).` with `meta {path, replaced, tier}`. The
  Changes tab / Files diff shows the actual diff afterwards (files are rescanned on
  `files.changed`).

### `grep` — `grep_sync`

- Args: `pattern` (regex by default, `literal: true` for plain text), `path` (dir or file,
  default the whole workspace — primary working directory plus extra workspace folders),
  `include` (glob filter: `*.py`, `*.{ts,tsx}`, comma lists),
  `case_sensitive` (default true), `limit` (default 100, max 500).
- Walks the tree with `os.walk`, skipping `SEARCH_SKIP_DIRS` (`.git`, `.hg`, `.svn`,
  `node_modules`, `.venv`, `venv`, `__pycache__`, `target`, `dist`, `build`, `.next`,
  `coverage`, …) and symlinked dirs **and symlinked files** (a symlink inside the workspace
  cannot expose files outside it), files > 2 MiB, binary files (NUL byte sniff) and more than
  20 000 files. Results are formatted grouped per file in OpenCode style:
  `Found N matches` / `<rel>:` / `  Line L: <preview>` (previews clipped around the match at
  2 000 chars), with `(Results are truncated: …)` and `meta.truncated` when `limit` is hit.
  Invalid regex → `ok=False, Invalid regex pattern: …`. Runs in a worker thread.

### `glob` — `glob_sync`

- Args: `pattern` (e.g. `**/*.py`; a pattern without `/` matches the basename anywhere),
  `path` (default the whole workspace), `limit` (default 100, max 500).
- Same skip list and bounds as `grep`; hidden files/dirs are skipped unless the pattern
  mentions a dot-file/dot-dir. Paths are **workdir-relative** for the primary folder and
  `<folder-name>/…` for extra workspace folders (so a returned path can be passed straight to
  `read_file`), sorted, one per line; `No files found` when empty; `meta {files, truncated}`.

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

### `web_search` — `run_web_search` (free, keyless)

- Args: `query` (required, non-empty after whitespace squash, ≤ 500 chars), optional `limit`
  (clamped 1–20; default `web.max_results` = 8).
- Returns JSON `{"query", "backend", "results": [{position, title, url, description}]}`
  (`meta`: `backend`, `engine`, `results` count). Empty results come back `ok=True` with a
  `note` telling the model to retry with a shorter query. `WebError`s → `_err(message)`.
- Gated twice: `settings.web.enabled` (executor returns a clear error) and the runtime's
  `WEB_TOOL_NAMES` check.
- Backend: `salfa/web.py: web_search()` with `web.search_backend` = `auto` (ddgs → SearXNG) /
  `ddgs` / `searxng` (details in §2.1 below).

### `web_extract` — `run_web_extract` (free, no API key)

- Args: `urls` (required: list of 1–5 URL strings; a bare string is accepted; extras are
  dropped and reported in `dropped`), optional `char_limit` (default
  `web.extract_max_chars` = 15 000, clamped 1 000–100 000).
- Returns compact JSON `{"results": [...]}` — each entry either
  `{url (final URL after redirects), title, content, chars, truncated}` or `{url, error}`.
  `meta = {urls, ok, errors}`; `ok=False` when every URL failed (the model still gets the
  per-URL error messages in `content`).
- Per-URL failures never raise; only a missing/empty `urls` list is an error.

## 2.1. Free web access implementation (`web.py`, `web_worker.py`)

The design mirrors Hermes' free web stack (keyless metasearch package + optional SearXNG) and
adds Salfa's own extractor.

**Search — `web_search(query, *, limit, cfg, transport=None, ddgs_runner=None)`**

- `_run_ddgs_subprocess` spawns `sys.executable -m salfa.web_worker` (stdin JSON request →
  stdout JSON envelope, `asyncio.create_subprocess_exec`, new session/process group) and waits
  at most `web.timeout_s + 10` s; on timeout it kills the whole process group. The subprocess
  isolation exists because `ddgs`' native HTTP client (`primp`) can block while holding the GIL
  — a thread timeout would never fire. If `ddgs` is not importable the error message says so
  and suggests `pip install ddgs` or SearXNG.
- `web_worker._search` runs `DDGS(timeout=min(12, timeout-2)).text(query, max_results=limit,
  backend=web.search_engines or "auto", region, safesearch)`; results must have absolute
  `http(s)` URLs (relative engine redirect stubs are dropped); when the first strategy yields
  nothing usable it retries once with an explicit engine list
  (`duckduckgo,brave,startpage,yahoo,mojeek`). Errors are returned as `{"ok": false, "error"}`.
- `_searxng_search` — `GET {web.searxng_url}/search?q=…&format=json&pageno=1` via httpx
  (`transport` injectable), results sorted by `score` desc; HTTP 403 and non-JSON responses get
  tailored messages (enable `search.formats: [html, json]`); the SearXNG URL is the user's own
  instance so it is *not* subject to the public-URL guard.
- `auto` mode tries ddgs and, if it fails or is not installed and `searxng_url` is set, falls
  back to SearXNG; `ddgs` / `searxng` raise with the collected reasons when their backend
  fails. `_clean_results` normalises (squash whitespace, title ≤ 300, description ≤ 600,
  dedupe by URL, `position` 1..n, cut to `limit`).
- Tests: `ddgs_runner` fakes the subprocess; `httpx.MockTransport` fakes SearXNG.

**Extraction — `web_extract(urls, *, cfg, char_limit, transport=None, resolver=None)` →
`extract_url`**

1. **SSRF guard** — `validate_public_url(url, allow_private=cfg.allow_private_urls,
   resolver=None)`: `normalize_http_url` (adds `https://` to bare hosts, IDNA, drops
   fragments, rejects non-http(s) schemes and URLs with embedded credentials); hostnames are
   resolved via `socket.getaddrinfo` (in a thread; injectable `resolver` for tests) and every
   resolved IP must be global unicast — loopback, private, link-local, multicast, reserved,
   unspecified and IPv4-mapped IPv6 addresses are refused. Cloud metadata hosts
   (`metadata.google.internal`, `metadata.goog`, …) and IPs (`169.254.169.254`, `169.254.170.2`,
   `100.100.100.200`, `fd00:ec2::254`, …) are refused **even when `allow_private_urls` is on**;
   `localhost`/`*.localhost` need `allow_private_urls`.
2. **Fetch** — one `httpx.AsyncClient(follow_redirects=False, transport=transport)`; redirects
   are followed manually up to `MAX_REDIRECTS = 5`, and **every hop is re-validated** by the
   SSRF guard (a public page redirecting to `http://10.0.0.7/` is refused as
   `redirect blocked: …`). Timeout `web.timeout_s`; body read from `aiter_bytes` capped at
   `MAX_PAGE_BYTES = 2 MB` (`clipped` note appended); HTTP ≥ 400 → error entry with `status`;
   charset from the `Content-Type` header, then a `<meta charset>` sniff, then UTF-8.
3. **Convert** — `text/html` → `html_to_markdown(html, base_url)`; `text/*`, JSON, XML,
   `+json`/`+xml` → text as-is; missing content type → sniff (`<html>` → markdown else text);
   `application/pdf` (or `%PDF-` magic) → error “PDF documents are not supported … download
   with the shell tool”; other binaries → “unsupported content type”.
4. **Truncate** — `head_tail(text, limit)`: ≤ limit → unchanged; otherwise 70 % head + 30 %
   tail of `limit − 180` chars with an explicit footer (`…[truncated: showing A+B of N chars —
   call web_extract with a larger char_limit (max 100000) for more]`); `chars` is the full
   length, `truncated` the flag. `web_extract` also enforces a `MAX_TOTAL_CHARS = 60 000`
   budget across the 5 URLs (per-page budgets shrink to the remainder; a tiny remainder yields
   a “budget reached” entry).

`html_to_markdown` (stdlib `html.parser`, no third-party parser): `_TreeBuilder` builds a small
dom (`_Node` tag/attrs/children, void tags, tolerant end-tag matching), then picks the
container — a non-hidden `<article>` with ≥ 200 chars of text, else `<main>` or `[role=main]`
≥ 200 chars, else `<body>` — and renders markdown blocks: headings (`#`…), paragraphs,
`strong`/`em`/`del`, links (`` `[text](https://example.com/path)` ``, in-page/`javascript:`
links degrade to text), images (`` `![alt](https://example.com/img.png)` ``, src resolved
against the page URL), inline `code`, fenced `pre` (language from
`class="language-x"`), blockquotes (`> `), nested ordered/unordered lists, simple tables (first
`th` row gets the `| --- |` separator), `hr`, `dl`. Dropped entirely: `script`, `style`,
`nav`, `footer`, `aside`, `form` controls, `iframe`/media/`svg`, `head` metadata and anything
`hidden`, `aria-hidden="true"` or `display:none`/`visibility:hidden`. Text nodes collapse
whitespace; blank lines collapse to one; trailing spaces are stripped. Title comes from
`<title>` (fallback: first `<h1>`).

**Why the SSRF guard matters:** the model can be tricked (prompt injection in a page, a user
message) into extracting `http://169.254.169.254/…` or an internal admin URL; refusing
private answers and re-checking redirects keeps `web_extract` from becoming an internal
network probe.

**Limits summary**: 5 URLs/call · 2 MB/page · 60 000 chars/call · redirects ≤ 5 · search
results ≤ 20 · search subprocess cap `web.timeout_s + 10` s · PDFs unsupported.

**Tests** (`tests/test_web.py`, 18 cases): URL normalisation, SSRF guard (literal IPs,
hostnames, metadata with `allow_private`, localhost, DNS failure), HTML→markdown structure and
`article`/`main` preference, extract with `httpx.MockTransport` (HTML, plain, JSON, PDF, 404,
image, >budget truncation, 2 MB clip), redirect following & private-redirect blocking, extract
limits/budget, `head_tail`, `_clean_results`, ddgs runner injection & clamping, SearXNG
parsing/403/non-JSON, auto fallback order, worker envelope parsing, executor JSON payloads,
disabled-setting errors, schema/approval/prompt gating. Live-network behaviour was verified
manually (real ddgs search + docs.python.org extraction).

### `vision_analyze`

Handled by `TaskSession._handle_vision_analyze` (runtime.py): validates the image path inside
the workspace, encodes it (`tools/vision.py`), calls `auxiliary.aux_complete_vision` with the
`auxiliary.vision` target (defaults to the task model), logs usage under purpose `vision`, and
returns the analysis text. Images never enter the conversation history.

### `workflow_plan` / `workflow_update`

Handled by `TaskSession._handle_workflow_plan` / `_handle_workflow_update` (see
[08](08-workflows-engine.md)).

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
MUTATING_TOOLS = {"write_file", "edit_file", "shell"}                       # approval.py
# both sets live in tools/schemas.py (imported by approval.py and server/api.py):
SAFE_TOOLS = {"read_file", "skill_view", "ask_user", "memory", "vision_analyze",
              "workflow_plan", "workflow_update", "web_search", "web_extract"}             # never ask
READ_ONLY_TOOLS = {"read_file", "skill_view", "web_search", "web_extract"}  # auto mode lets these through
needs_approval(settings, mode, tool, args, read_only=…)
    mode == "yolo" → False
    tool in SAFE_TOOLS → False
    any rule matches ({"tool"}, {"tool": "shell", "prefix": "npm test"},
                      or {"tool": "shell", "prefix": <cmd>, "exact": true}) → False
    mode == "auto" and read_only → False
    → True
remember_rule_for(tool, args): shell → {tool:"shell", prefix: command, exact: true}; else {tool: name}
add_rule(sm, rule): dedupe-append to settings.approvals.rules and persist config.yaml
```

Shell prefix rules are checked strictly: `exact` (what “Always allow” stores) matches only the
same command text; a hand-written prefix matches an identical command or one with extra
arguments, but never when the suffix contains shell control/expansion characters
(`;`, `&`, `|`, `$`, `(`, `)`, `<`, `>`, backticks, newlines). `read_only=true` is trusted only for built-in read-only tools
and user-authored custom tools; **MCP `readOnlyHint` annotations are ignored** and MCP calls
always require approval in Auto mode.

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
  (`all` or lists); MCP tools are always reported non-read-only (server annotations are not
  trusted for approval);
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
as a shell command — “Always allow” on `salfa tool call …` stores that exact shell command; the
server-side bridge then applies the tool's own approval rule (custom tools declared
`read_only: true` in the user's YAML pass, MCP tools always ask).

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
read_only: true                        # user-authored config: non-mutating, skips approval in Auto mode (default false)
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

> **Lazy SDK import:** the official `mcp` SDK is imported inside the manager methods, never at
> module import time. Importing it costs ~450 ms and ~20 MB RSS (protocol model trees), and
> most installs have no MCP servers configured — server startup stays lean and the SDK loads
> on first MCP discovery/call. `tests/test_mcp.py::test_mcp_sdk_is_imported_lazily` guards this.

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
   stability — append at the end unless you bump every epoch) and to `BUILTIN_TOOL_NAMES`; put
   it in `SAFE_TOOLS` if it never needs approval and in `READ_ONLY_TOOLS` if it has no side
   effects. If it should be conditionally offered (like the web tools), add it to a
   `*_TOOL_NAMES` set, extend `tools_for_agent/tools_for_task` with a flag, and thread that
   flag through `task_tools`, `build_chat_request`, `estimate_prompt_tokens`,
   `build_epoch_payload` (`tools_spec_for`) plus a runtime execution gate in
   `_handle_tool_call`.
2. `tools/executor.py`: implement `run_<tool>` / `<tool>_sync` and dispatch it in
   `execute_builtin`; return `_ok(content, **meta)` / `_err(message, **meta)`. Long-running
   or network work should use the async form (`async def run_<tool>`), like the web tools.
3. `approval.py`: `MUTATING_TOOLS` for side-effecting ones (anything not in `SAFE_TOOLS` asks
   in Manual/Auto modes); add a preview branch in `Runtime.build_preview` if the arguments
   deserve a rendered preview.
4. `agent/prompt.py`: mention it in the operating rules only if the model needs guidance (the
   web rule is emitted only while `settings.web.enabled`).
5. `runtime.py`: handle it in `_handle_tool_call` only if it needs runtime state (futures,
   files-changed emissions, feature gates); otherwise nothing to do.
6. Tests: `tests/test_workspace_tools.py` style tests on the executor (+ `tests/test_web.py`
   for the web pattern: pure helpers with fake transport/resolver/runner, then wiring) + an
   API test if the approval/preview path matters; update `docs/user/09-tools-mcp-custom.md`
   and this file.

Next: [Providers & models →](06-providers.md)
