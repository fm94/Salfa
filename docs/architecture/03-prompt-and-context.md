# 3. Prompt & context assembly

This is where Salfa's cache-first design lives. Everything a model call receives is built in
two layers:

1. **The frozen prompt epoch** — `system_prompt` + tool schemas, stamped once and stored on the
   task, byte-identical on every request until a new epoch is built.
2. **The append-only conversation** — `active=1` rows from `messages` in `seq` order, with any
   per-message extras (`<referenced-context>`, `<workflow-status>`, compaction summaries)
   *inside* the row that was appended, never patched into older rows.

Files: `agent/prompt.py` (system prompt), `agent/context.py` (request building, token
estimates), `agent/refs.py` (mentions), `runtime.py: build_epoch / _epoch_drifted`.

```mermaid
flowchart TB
    subgraph Epoch["Prompt epoch — frozen, rebuilt only on explicit changes"]
        SYS["system_prompt<br/>identity · rules · standards · memory snapshot<br/>skill index · workflow · custom · environment/location"]
        TOOLS["tool schemas (fixed order)<br/>tools_hash"]
    end
    subgraph Conv["Append-only conversation (active=1 rows in seq order)"]
        M1["user message (+ attachments, @refs, workflow-status)"]
        M2["assistant + tool_calls"]
        M3["tool results"]
        M4["new tail (user / tool result)"]
    end
    SYS --> REQ["build_chat_request()"]
    TOOLS --> REQ
    M1 --> REQ
    M2 --> REQ
    M3 --> REQ
    M4 --> REQ
    REQ -->|to_wire_messages| WIRE["provider request bytes"]
    WIRE --> HIT["prompt cache: identical prefix<br/>reused on the next step"]
```

## 1. The prompt epoch

A task has `prompt_epoch` (int, starts at 1), `system_prompt` (text), `tools_hash` (hash of the
ordered tool names) and a KV record `epoch_meta:<task_id>` holding `memory_hash` and
`skills_hash`.

`Runtime.build_epoch(task_id, bump=True)`:

1. resolves the agent and task kind;
2. for a quick chat: empty memory snapshot, no standards, no skills, no workflow, no git;
3. otherwise reads **fresh** inputs: `memory.snapshot()` (both files), `workspace(task)`,
   git root/branch via `tracker.git_root` + `_read_git_branch`, and the static
   `workflow.PROMPT_INSTRUCTIONS` for regular tasks;
4. calls `build_epoch_payload(...)` → `{system_prompt, tools_hash, tool_count}` where the
   prompt is `build_system_prompt(...)` and the tools are `tools_for_task(agent, kind,
   web_enabled=...)` (workflow tools are appended for regular tasks);
5. stores `system_prompt`, `tools_hash`, `context_window` (from the model spec, default
   128 000) and, when `bump=True`, increments `prompt_epoch`;
6. writes `epoch_meta:<task_id>` = hashes of the memory snapshot and the skill index;
7. emits `task.updated`.

`build_epoch` is called:

| When | bump |
| --- | --- |
| task creation (`create_task`) | `bump=False` (epoch stays 1) |
| **Reload context** (`POST /tasks/{tid}/reload-context`) | `bump=True` |
| changing `extra_dirs` (non-quick) | `bump=True` |
| switching model/provider (`POST /tasks/{tid}/model`) | `bump=True` (via update path) |
| compaction with `refresh = new_epoch`? — compaction keeps the epoch; see below | — |
| memory/skills drift with `memory.refresh = "new_epoch"` | `bump=True` before the next request (`send_message` → `_epoch_drifted`) |

`_epoch_drifted(task)` recomputes the memory+skill hashes and compares with `epoch_meta`;
`send_message` rebuilds the epoch when `memory.refresh == "new_epoch"` and the hashes differ
and the task is not quick. Complex chats (`kind="chat"`) get the complex-chat prompt variant
(no workspace/standards/git/workflow; identity + rules mention complex-chat mode, home-folder
file access and the MCP CLI bridge; memory/skills/custom instructions as configured; Location
shows the default home folder); their tool list comes from `settings.chat.tools` via
`tools_spec_for(..., chat_tools=...)`. With the default `next_task`, existing tasks keep their frozen
snapshot and only *new* tasks pick up changes (this is deliberate: a mid-conversation system
prompt change throws away the provider's prefix cache).

**Invariant:** between two epoch bumps the system prompt string and the tool list are never
modified. `build_chat_request` reads `task["system_prompt"]` verbatim; nothing injects
"current time" or similar per request.

## 2. Quick chats

`build_system_prompt(kind="quick")` returns only the quick-chat prompt
(`agent/prompt.py: build_quick_prompt`):

```python
base = (settings.context.quick_chat_prompt or "").strip()
if settings.web.enabled and "web_search" not in base:
    base += "\n\n" + QUICK_WEB_NOTE      # short note: web_search/web_extract are available
return base + "\n"
```

and `tools_for_task(kind="quick", web_enabled=True)` returns **only the web tools**
(`tools_for_agent(agent, web_enabled=..., only=WEB_TOOL_NAMES)` — so the default agent's
allowlist still applies); with `web.enabled` false it returns `[]`. No identity line, no agent
profile, no rules, no environment/location, no standards, no memory, no skills, no workflow, no
custom instructions. `_epoch_drifted` is always False for quick chats, and `update_task`
refuses `extra_dirs` on them and ignores workflow fields. Quick chats can still carry user
attachments (images native, files inlined), and only serve generated images from their own
attachment storage. The default `context.quick_chat_prompt` mentions
the web tools; configs that stored the pre-web-tools default verbatim are upgraded on load
(`SettingsManager.load` compares against `OLD_QUICK_CHAT_PROMPT`), and custom prompts that
don't mention `web_search` get `QUICK_WEB_NOTE` appended at build time. Because the prompt
plus two web tool schemas is ~600 tokens, quick chats are large enough for provider prompt
caching once the conversation grows — see [Debugging & observability](14-debugging.md) for
cache diagnostics.

### Complex chats

`kind="chat"` is the quick-chat-like middle mode: it is created without a workspace
(`workdir=""`, `extra_dirs=[]`, `workspace=[]`), so `build_system_prompt(kind="chat")` emits
no project standards, no git info, no workspace folders and no workflow section. It keeps
the identity (rewritten for complex-chat mode), the full operating rules with a
complex-chat work rule (no workspace/plan; shell starts in the home folder; file tools accept
absolute/`~` paths anywhere and resolve relative paths against home; pass explicit paths to
grep/glob; MCP servers and custom tools via the `salfa` CLI bridge when shell is enabled),
the agent profile, memory snapshot and skill index when enabled, custom instructions,
environment, and Location with `Default working directory: <home> (no project workspace)`.
Tools come from `tools_for_task(..., chat_tools=settings.chat.normalized_tools())`: the saved
subset of the 11 non-workflow built-ins, still filtered by the agent allowlist and
`web.enabled`; workflow tools are never offered. `_epoch_drifted` works like tasks
(memory/skills drift can bump the epoch when `memory.refresh == "new_epoch"`). The tool list
and prompt are frozen in the epoch, so changing `chat.tools` affects only **new** complex
chats; there is no Reload context button in the chat-like header. Baselines are not created
(no Changes/Review/Workflow tabs), `@references` are not expanded (task-only), PR links and
`extra_dirs` updates are refused, and `task_branches` returns no roots because the workspace
is empty. `Runtime.tool_context` gives complex chats `workdir=Path.home()` with
`allow_any_path=True` (see [05 §1](05-tools.md#1-the-tool-schema-list)).

## 3. The system prompt, section by section

`build_system_prompt` joins the non-empty sections with a blank line and a trailing newline.
Every section is deterministic given its inputs. Order and gates:

| # | Section header (as emitted) | Source | Gated by |
| --- | --- | --- | --- |
| 1 | *(free text)* `You are Salfa, an agentic assistant working directly inside a project…` (complex chats: `You are Salfa in complex-chat mode… no project workspace…`) | constant | `context.identity` |
| 1 | `## Agent profile` — `Name: …`, `Description: …`, then the agent's `soul` markdown | `agents` file | `context.agent_profile` |
| 2 | `## Operating rules` — bullet list (see below) | `prompt.py` | `context.rules` |
| 3 | `## Project standards (AGENTS.md and friends)` + the loaded text or `(none found for this project)` | `load_standards(workdir, settings)` | `context.standards` **and** `standards.enabled` **and** not a complex chat |
| 4 | `# Memory snapshot (frozen at epoch start)` → `## Working memory (notes)` + text or `(empty)` + `## User profile` + text or `(empty)` | `memory.snapshot()` at epoch build | `context.memory` **and** `memory.enabled` |
| 5 | `# Skill index` — `Call skill_view(name) to load a skill's full instructions before using it.` + `- name [category]: description` lines (or `(no skills available)`) | `skills.index(agent=…, disabled, max_items=skills.max_index_items (40), desc_limit=skills.index_desc_limit (160))` | `context.skills` **and** `skills.enabled` |
| 7 | `# Custom instructions` + text | `context.custom_instructions` | non-empty |
| 8 | `## Environment` — `OS: Linux (release)`, `Shell: bash (Linux)` (+ PowerShell hint variant on Windows/macOS), `Date: YYYY-MM-DD HH:MM TZ (Weekday)`, `Git repository: yes/no`, `Git branch: …` (only if a git repo with a readable branch) | `platform`, `datetime.now().astimezone()`, `.git/HEAD` | `context.environment` |
| 9 | `## Location` — `Host: <hostname>`, `Working directory: <path>` + ` (git root: <path>)` when inside a repo (complex chats instead show `Default working directory: <home> (no project workspace)`), and, if extras exist: `Additional workspace folders (multi-root workspace):` with `- name: path — description` lines | task workdir, `extra_dirs`, `Path.home()` for chats, `socket.gethostname()` | `context.location` |
| 10 | `# Execution plan (Workflow tab)` + static instructions for `workflow_plan` / `workflow_update` (mandatory first action for regular tasks) | `workflow.PROMPT_INSTRUCTIONS` | regular tasks only (not quick chats or complex chats); the live plan is NOT in the epoch |

The order is fixed: identity → profile → rules → standards → memory → skills → custom
instructions → environment → location → execution plan. It is **cache-friendly**: stable
identity and rules first, then project context, and the volatile tail (host name, working
directory, date, git branch) at the end so a date rollover or workdir move only invalidates
the smallest possible prefix; the execution-plan rule is deliberately the very last section so
the model reads the mandatory `workflow_plan`-first instruction last. Within one prompt epoch
the bytes are frozen at epoch build. The stronger cache invariants (unchanged prefix across
requests, frozen tool list, tail-only appends on memory edits, manual reload bumps the epoch)
are listed in §7.

### The operating rules bullets

Generated in `build_system_prompt`; the list always contains (when `context.rules` is on),
in this order:

1. **workdir scope** — work in the working directory; paths in file tools are relative to
   it; other workspace folders are listed under Location and are reachable with
   `<folder-name>/…` paths, absolute paths, or as shell `workdir`;
2. **answer from what you already have** — questions about the workspace or session itself
   (how many folders are open, the working directories, the model, the date, what a file you
   already read contains) are answered from the prompt and the conversation — no filesystem
   scans, database queries or app-source reading for them; an ambiguous request gets the most
   likely reading answered (and named), or one clarifying question via `ask_user`, instead of
   investigating every interpretation;
3. **read before you edit** — locate code with `grep`/`glob`, read with `read_file`, trace
   symbols to definitions, never invent files/symbols/APIs/imports, check the manifest
   (`pyproject.toml` / `package.json` / `Cargo.toml` / `go.mod`) before assuming a dependency;
4. **make changes with tools, not prose** — `edit_file` for targeted changes (exact, unique
   `old_string`, never with `N<TAB>` prefixes), `write_file` for new files/rewrites, no
   printed code blocks as a substitute, match style, no drive-by refactors, add required
   imports; after a failed edit use the closest-lines hint, never repeat the same failing call,
   rewrite the enclosing function/file after two failed edits;
5. **batching** — batch independent work into a single step (issue several
   read_file/grep/glob calls together — consecutive read-only calls run concurrently),
   don't re-read files that haven't changed, one focused edit over many tiny edits, only
   serialize dependent calls;
6. **shell hint + statelessness** — OS syntax hint plus “cwd/env changes do not persist
   between commands — pass `workdir` or chain with `&&`”;
7. **output contract** — large outputs are truncated head+tail with the full text saved to a
   file named in the note (read that file or narrow the command); never assume a command
   succeeded — check exit codes and output;
8. **finish the job** — the deliverable is a working artifact backed by real tool output (for
   a plain question, a direct correct answer); don't stop after a stub/plan/single command; a
   question or complaint about something broken is a request to fix it (fix, verify, explain);
   a review/opinion request changes nothing;
9. **never fabricate results** — report blockers and try alternatives; never substitute
   plausible-looking invented output; take dates/arithmetic/hashes/counts from the prompt
   context or a tool;
10. **fix root causes** — check sibling call paths for the same flaw; stop after ~3 attempts
    at the same linter/type error and explain the blocker;
11. **verification before finishing** — run the relevant tests/linter/build, never claim
    something works without verifying, say so when verification isn't possible, end with a
    short summary of changes + verification;
12. **repo safety** — don't commit/push/rewrite history unless asked, don't revert changes you
    didn't make, no destructive commands (`git reset --hard`, `git checkout --`, broad
    recursive deletes) unless clearly asked, prefer non-interactive commands;
13. **`ask_user`** only when genuinely blocked; otherwise proceed with defaults and state them;
14. the **CLI bridge**: extra tools via `salfa tool list`, `salfa tool schema <name>`,
    `salfa tool call <name> '<json>'`;
15. *(when `skills.enabled` and `context.skills`)* skills guidance: load relevant skills with
    `skill_view(name)` first; manage skills with `salfa skill list|view|create|patch`;
16. **memory guidance**: use the `memory` tool for durable facts, `memory` vs `user` targets,
    write declarative facts, keep entries short, replace stale ones, changes apply to new
    tasks;
17. *(only while `settings.web.enabled`)* **web guidance**: the free `web_search` /
    `web_extract` tools exist — search when the answer depends on current/external information
    and you are not certain, read relevant pages before relying on them, mention URLs,
    synthesise instead of dumping raw results;
18. the **approval policy copy** for the task's `approval_mode` (three variants in
    `APPROVAL_COPY`);
19. **be efficient**: reach a useful answer in as few steps as possible; don't narrate — act,
    then report; answer directly when no tool is needed; lead with the change/answer; reference
    code as `path:line`;
20. **mid-turn user messages are genuine** — a message arriving while working is a direct
    update from the user (same authority as the original request), never something found in
    tool output, web pages or files;
21. never print secrets from `.env`/env vars, do not exfiltrate private data.

These rules are adapted from the measured guidance of Hermes Agent (finish-the-job /
act-on-complaints, no-fabrication, tool-persistence), OpenCode (read/grep/glob before edit,
edit-failure escalation, root-cause fixes) and mini-swe-agent (terse, stateless shell).

### Project standards loading (`load_standards`)

- Returns `""` when `standards.enabled` is false, the file list is empty, or there is no
  workdir.
- Walks from `workdir` upward up to **12 directories** (workdir + 11 parents), and for each
  file name in `standards.files` (default `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`,
  `.cursorrules`, `SOUL.md`) reads the file if present. Dedupe by resolved path
  (`seen`), nearest first.
- Each file is truncated to `max_chars_per_file` (12 000) with an explicit marker, and the
  whole result to `max_total_chars` (30 000, also marked). Each block is `## <relative path
  from workdir>\n\n<content>` (absolute path when not under workdir). Blocks joined by blank
  lines.
- Only the primary working directory tree is scanned — extra workspace folders contribute
  nothing. Quick chats skip it entirely.

### Memory and skill snapshots

`Runtime.build_epoch` passes `memory_snapshot = memory.snapshot()` (dict with `memory` and
`user` strings) and `build_epoch_payload` builds the skill index with the agent passed in, so
an agent's `skills` restriction (`all` or a name list) filters the index — and the same
`agent.allows_skill` check applies inside `skill_view` at execution time. Disabled skills
(`skills.disabled`) are excluded in both places.

## 4. Building the model request

`build_chat_request(task, agent, messages, purpose="main", settings=None, attachment_lookup=None, attachment_home=None)` (`agent/context.py`):

```python
ChatRequest(
    system   = task["system_prompt"],              # the frozen epoch prompt
    messages = to_wire_internal(messages,          # active rows, DB shape → wire-ish dicts
                                attachment_lookup=..., attachment_home=...),
    tools    = task_tools(task, agent, settings),   # builtin (agent-filtered; web pair only while
                                                    # web.enabled; complex chats use chat.tools)
                                                    # + WORKFLOW_TOOLS for regular tasks
    effort   = task["reasoning_effort"],            # None = provider default
    max_tokens = None, temperature = None,
    purpose  = "main",
)
```

`build_epoch_payload` and `_step_once` pass `settings`, so the `tools` parameter of every
request in an epoch matches the `tools_hash` stored at epoch build. Without `settings` (tests,
direct callers) `task_tools` includes the web tools.

`to_wire_internal(rows, attachment_lookup=..., attachment_home=...)` maps DB rows to the
internal message dicts all clients accept:

| DB row | Internal dict |
| --- | --- |
| `user` | `{role: "user", content}` (content already contains any `<referenced-context>` / `<attachments>` / `<workflow-status>` blocks and, for compaction summaries, the summary text). When the message has image attachments in `meta.attachments`, content becomes a multimodal list `[{type:"text", text}, {type:"image_url", image_url:{url:"data:<mime>;base64,…"}}, …]` — only the newest **3** user images across active history are attached natively (`MAX_NATIVE_IMAGES`); older ones keep their text hint. Missing/unreadable files silently stay text-only. |
| `assistant` | `{role: "assistant", content, tool_calls?}` + `reasoning?` |
| `tool` | `{role: "tool", content, tool_call_id, tool_name}` — normalised to each provider's wire format by the client (OpenAI: `tool_call_id`; Anthropic: a `tool_result` block inside a user message) |

Only rows with `active=1` are listed (`db.list_messages(task_id, active_only=True)`): the
compacted head, queued/steer messages waiting for promotion, removed pending messages and
deleted rows never reach the model.

Each provider client then converts the internal shape to its protocol — most importantly
`openai_compat.to_wire_messages(req, reasoning_passthrough=…)`:

- user content lists are passed through as OpenAI content parts (`text` + `image_url` data
  URL); `anthropic.to_anthropic_messages` maps the image part to
  `{type:"image", source:{type:"base64", media_type, data}}`; `responses._convert_input` maps
  it to `{type:"input_image", image_url}`. Provider APIs that reject image parts return their
  error unchanged (no automatic text fallback);
- assistant messages keep `tool_calls` in OpenAI form (`[{id, type:"function", function:{name,
  arguments}}]`) — the DB already stores that shape;
- `reasoning` is sent back as `reasoning_content` on every assistant turn when
  `reasoning_passthrough` is true — which is when the model's `reasoning_mode` is `deepseek`-like
  /`auto` and the request has tools (DeepSeek requires the thinking to be echoed while tool
  calling; other providers ignore or accept it; `anthropic` maps it to thinking blocks);
- an assistant message with empty content, no tool calls and no reasoning is skipped.

**Cache note:** stored user content never changes; only the wire representation of an image
becomes text-only once three newer images exist, so the prefix from that old message onward
changes at that point (Hermes' replay-window trade-off, bounded request size). Images on the
newest user message never alter earlier cached messages.

## 5. What gets injected *along the way* (not in the system prompt)

These are stored **inside the affected message row**, i.e. at the tail of the conversation, so
the cached prefix before it is untouched:

| Injected text | Where | Produced by | Stored in |
| --- | --- | --- | --- |
| `<referenced-context>` with `@path` / `@path#symbol` code blocks | appended to the user message when it is sent | `runtime.expand_references` (`agent/refs.py` parses, `runtime` resolves & formats) | the message `content`; `meta.refs = [{path, root, symbol, line, missing?}]` |
| `<attachments>` block (`[Image attached: …]`, `<file name=…>` text, binary path note) | appended at send time from validated `attachment_ids` (all modes) | `attachments.attachments_block` in `Runtime.send_message` | the message `content`; `meta.attachments = [public rows]` (images additionally become native wire parts) |
| `<workflow-status>` progress block | appended at the tail of every user message when the task has a plan | `send_message` → `workflow.status_text(task.workflow)` | the message `content` |
| `## Context summary (earlier conversation compacted)` | a new `user` message, inserted at compaction time; older rows become `active=0` | `compact_task` | `content`, `meta = {kind: "summary", removed, fallback, model, manual}` |
| `User answered: …` / approval outcomes / tool output | `tool` role messages | `_handle_tool_call.finish()` | `content`, `meta = {ok, denied?, cancelled?, interrupted?, …}` |
| `(interrupted)` partial assistant text | assistant message on Stop | `_step_once` cancellation handler | `meta.interrupted = true` |
| Steering messages | promoted user message at the tail | `_promote` | `meta.steer/pending/promoted_at` |

The GUI hides these blocks when rendering a user bubble: `cleanUserContent` in `ChatTab.tsx`
strips `<referenced-context>…</referenced-context>`, `<workflow-status>…</workflow-status>` and
`<attachments>…</attachments>`
from the displayed text and renders ref chips from `meta.refs` instead. The stored `content`
(the truth the model saw) is what is replayed in later turns.

### `@reference` parsing (`agent/refs.py`)

- Token regex: `(?<![\w@/.])(@[A-Za-z0-9_][\w./\\-]*)(?:#([A-Za-z_$][\w$]*))?` — an `@` at
  start or after whitespace, a path-like run, optional `#symbol`.
- `runtime.expand_references` resolves each token: `_split_root_path` picks the workspace root
  (`name/path` for extra folders or plain `path` for the primary one); skips non-files,
  binary files (NUL in first 8 KB) and unreadable files; for `#symbol` finds the definition
  block with `find_symbol_block` (language-agnostic regex + brace/indent scanning; returns a
  line range) — a missing symbol records `missing: true` and is not injected; truncates to
  12 000 chars per reference and 48 000 total; builds blocks `@<display>#<sym> (lines a-b)\n
  ```<ext>\n<body>\n``` `; wraps them in `<referenced-context>…</referenced-context>` separated
  by blank lines and appends after the user text.
- Meta entries feed the chips; the token itself stays in the text as the user typed it.

## 6. Token estimates & context snapshot

`agent/context.py` also provides the cheap estimates used by compaction decisions and the UI:

- `estimate_tokens(text)`, `estimate_messages_tokens(msgs)` (`util.py`: ~4 chars per token with
  per-message overhead);
- `estimate_prompt_tokens(task, agent, msgs)` = system prompt + messages + JSON of the tool
  schemas;
- `context_snapshot(task, settings, agent, msgs)` = `{tokens: max(real_context_tokens, est),
  window: task.context_window or 128000, ratio, threshold: compaction.auto_threshold,
  auto_compact: enabled and tokens ≥ threshold·window}`.

`real_context_tokens` (`tasks.context_tokens`) is the `input_tokens` (prompt size) the
provider reported on the last main call — the accurate number that anchors the meter; it is
reset to an estimate after a compaction and updated by `record_usage`. See
[04](04-tokens-and-compaction.md).

## 7. Cache invariants (do not break these)

1. **Never edit `system_prompt` or the tool list mid-epoch.** Anything new goes through
   `build_epoch(bump=True)`.
2. **Never insert or reorder messages inside the history.** Promotion of queued/steer messages
   creates a new row at the end (and deletes the inactive shadow row). Compaction deactivates
   a prefix and appends a summary row. Editing an old message is not part of the design (the DB
   supports it for internal tooling only).
3. **Per-message extras are appended to the new message**, at the tail (`@refs` block,
   `<workflow-status>`).
4. **Deterministic serialisation.** `build_chat_request` produces the same JSON for the same
   inputs — no random ids, no dict-order drift, stable tool order (`BUILTIN_TOOLS` order —
   web tools skipped while `web.enabled` is false — plus `WORKFLOW_TOOLS` last for regular
   tasks), stable message key sets.
5. **Volatile facts are stamped once** (date/time, git branch, host, memory, skills,
   standards, execution-plan instructions). They change only on `Reload context` or another
   epoch bump. The live task plan is kept out of the epoch on purpose.
6. **Tools never live in the system prompt** — they are the separate `tools` parameter, which
   providers cache together with the system prompt prefix.

When you add a feature that wants to put something into the prompt, ask: *is this constant for
the whole task or does it change while the task runs?* Constant → an epoch section (with a
`context.*` gate if user-visible). Changing → append it to the next user/tool message or start
a new epoch explicitly.

Next: [Tokens, usage & compaction →](04-tokens-and-compaction.md)
