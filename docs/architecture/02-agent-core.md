# 2. The agent core

**Salfa's agent core is its own implementation** — there is no LangChain, LlamaIndex, AutoGen,
CrewAI, OpenAI Agents SDK or similar under the hood. It lives in `runtime.py` (`Runtime` +
`TaskSession`) and is built directly on `asyncio`, the provider clients in `providers/`, and the
SQLite message store. This chapter walks through it from start to finish.

```mermaid
stateDiagram-v2
    [*] --> idle
    idle --> running: send_message / resume
    running --> awaiting_approval: mutating tool needs approval
    awaiting_approval --> running: allow / deny
    running --> awaiting_input: ask_user
    awaiting_input --> running: answer / dismiss
    running --> idle: final answer, nothing queued
    running --> error: ProviderError / internal
    error --> running: resume
    running --> interrupted: server restart
    interrupted --> running: resume
```

```mermaid
flowchart TD
    A["_main loop iteration"] --> B["_promote_steers()"]
    B --> C{"last active msg is<br/>assistant without tool_calls?"}
    C -- yes --> D{"verify nudge due?<br/>(edit without passing test)"}
    D -- yes --> S["_step_once()"]
    D -- no --> E{"queued message?"}
    E -- yes --> S
    E -- no --> F["status = idle → run.finished"]
    C -- no --> G["_begin_turn() on first step"]
    G --> S
    S --> H["steps_since_turn += 1<br/>budget checkpoint at 80%?"]
    H --> I{"steps_since_turn ≥ max_steps?"}
    I -- yes --> J["tool-free wrap-up step (no_tools)<br/>then idle"]
    I -- no --> A
```

```
Runtime (one per server process)
 ├─ sessions: dict[task_id → TaskSession]      one per task that has ever run in this process
 ├─ pending_approvals: dict[approval_id → Future]
 ├─ pending_questions: dict[question_id → Future]
 ├─ events: EventBus                            publish → subscriber queues (WS) + events table
 ├─ _bg: set[Task]  ·  _branch_cache: dict[root → (ts, info)]
 ├─ stores: agents, memory, skills, tracker(changes), review, mcp, tools_custom

TaskSession (per task)
 ├─ worker: asyncio.Task | None       the _main coroutine while a turn is running
 ├─ stop_requested: bool
 ├─ live: {stream_id, content, reasoning} | None   current stream snapshot (served in task detail)
 ├─ steps_since_turn: int             model steps in the current user turn (max_steps)
 ├─ no_tools: bool                    final wrap-up step built without tools
 └─ per-turn ledgers                  _tool_stats (repeat guardrail), _edited_paths/_verify_ok_step
                                      (verify nudge), _length_streak/_empty_streak (continuations),
                                      _web_calls, _budget_warned, _verify_nudges
```

Try it mentally against `backend/salfa/runtime.py`: `class TaskSession` (just below the
module-level agent-loop constants and nudge texts) holds the loop state; `Runtime.send_message`
/ `stop_task` / `resume_task` /
`resolve_approval` / `answer_question` / `promote_queued` are the public entry points.

## 1. Starting a turn: `Runtime.send_message`

`send_message(task_id, text, mode=None, attachment_ids=None, …)` does, in order:

1. **Validate attachments** (`attachment_ids`): max 8 ids, each must belong to the task, not
   already sent, total ≤ 40 MB. Image rows stay image attachments; text/PDF/Office rows carry
   their extracted `text_content` (extraction happens at upload). After the same checks as
   text-only messages, the stored user message gets an `<attachments>` block appended
   (`[Image attached: name (mime, size)]`, `<file name=…>` with extracted text, or a binary
   path note), and `meta.attachments` stores the public rows for the GUI. The rows are bound
   to the message `seq` (`db.bind_attachments`) whether the message is sent, queued or
   steered; queued/steer promotion rebinds them to the new active `seq`.
2. **Expand `@references`** (`expand_references`, regular tasks only — quick chats have no workspace):
   parses `@path` / `@path#symbol` tokens against the workspace roots, appends a
   `<referenced-context>` block to the text, returns `(expanded_text, refs_meta)`. Unknown
   paths are skipped; unknown symbols are recorded with `missing: true` (the UI strikes
   those chips through). Limits: 12 000 chars per reference, 8 references, 48 000 chars total.
3. **Append `<workflow-status>`** at the tail for regular tasks with a workflow plan (see [08](08-workflows-engine.md)); quick chats never have one.
4. Decides how to store the message:
   - Task **idle**: a new **active** `user` message is inserted (`seq` = next), `meta` carries
     `refs`, `attachments` (and `steer`/`queued` flags when relevant), `epoch` = current
     `prompt_epoch`. Title generation is scheduled if `title_source == "auto"` and there is
     no user message yet.
   - Task **running**: the message is stored **inactive** (not visible to the model yet) with
     `meta.steer = true, meta.pending = true` (steer mode) or `meta.queued = true`. A WS
     `message.created` informs the GUI (pending chip).
5. If the task is idle → `status = "running"`, WS `task.updated`, `TaskSession.start()`.

Assistant and tool messages run through `Runtime.attach_message_images(...)` right after they
are persisted (assistant inside `finish`, tool results in both `finish` and the parallel-read
batch): local image paths from `MEDIA:` lines, local Markdown image links and tool-result
`image_path`/`screenshot_path` JSON fields are copied into `<home>/attachments/<task>/`,
inserted as `attachments` rows (`source="generated"|"tool"`), recorded in `meta.images`
(including `source_path`) and broadcast with the updated `message.completed` event. Failed
tool results are skipped; quick chats only accept paths already inside their own attachment
directory. `to_wire_internal` later turns the newest 3 user images into native content parts.

`start()` creates the worker `asyncio.Task(self._main())` unless one is already running and
resets `steps_since_turn`.

Every tool result and assistant answer is persisted first and then passed through
`attach_message_images` so local image references become inline `meta.images`; the tool
enforcement gates in `_handle_tool_call` / `_handle_parallel_reads` reject calls outside the
conversation's tool set (quick: web tools only; tasks: agent-filtered builtins + optional
`subagent` + workflow tools; `workflow_plan`/`workflow_update` refuse quick chats; `subagent`
is refused unless the task's `subagents_enabled` flag and `settings.subagents.enabled` are on
and the agent allows it). Tool paths come from
`Runtime.tool_context`: regular tasks use `workdir` (plus `extra_dirs` roots, containment
enforced with `ensure_within`); quick chats have no workspace and are not offered file or
shell tools. Custom tools (`call_extra_tool`) and approval previews use the same
`_task_fs_root`; approval gating applies to tasks.

## 2. The worker loop: `TaskSession._main`

```
try:
    status ← "running"
    while not stop_requested:
        _promote_steers()                       # pending steers → active messages at the tail
        last ← last_active_message()
        if last is None or (last.role == "assistant" and no tool_calls):
            if _maybe_verify_nudge(last): continue   # unverified code edit → one reminder
            if not _promote_queued(): break     # nothing queued → turn finished
            _turn_started ← False; steps_since_turn ← 0; continue
        if not _turn_started: _begin_turn()     # reset per-turn guardrails/ledgers
        await _step_once()                      # one model call (+ its tool batch)
        steps_since_turn += 1
        if no_tools: no_tools ← False           # the tool-free wrap-up step just ran
        if steps_since_turn ≥ max_steps:
            if not _start_final_summary(max_steps): break
            continue                            # one tool-free summary call, then idle
        if max_steps ≥ 4 and not _budget_warned and steps_since_turn ≥ int(max_steps·0.8):
            _budget_warned ← True; _append_budget_checkpoint(used, max_steps)
    status ← "idle"
except CancelledError:      on_worker_cancelled()        # user pressed Stop
except ProviderError:       fail_run(code=exc.code, retryable=…)
except Exception:           fail_run(code="internal")
finally:                    after_worker()                # emits run.finished, schedules reflection
```

Key points:

- **The loop is driven by message roles, not by a plan.** After `_step_once` stores an
  assistant message with `tool_calls`, the tool messages are appended (inside
  `_run_tool_batch`), the last active message is now a `tool` message, so the next iteration
  calls `_step_once` again. When the model answers with no tool calls, the last active message
  is an assistant message without tool calls → the turn ends unless a queued message is
  promoted (or a verify nudge was due).
- **Steers are promoted at the top of every iteration** — i.e. at the next *step boundary*,
  before the next model call — so the model sees them mid-run.
- **Queued messages** are promoted only when the assistant would otherwise end the turn. The
  loop then continues as a new user turn (with a fresh `steps_since_turn` and fresh ledgers).
- **`max_steps`** (`agent.max_steps`, default 100) counts model calls per user turn. Reaching it
  no longer fails the run: `_start_final_summary` appends a synthetic user nudge and performs
  **one tool-free call** (`no_tools=True` → the request is built with `tools=[]`) asking for a
  concise wrap-up; the task then returns to `idle`. Any tool calls the model still emits on
  that step are answered with `ok=false, tools_disabled=true` so the transcript stays valid.
  At ~80 % of the budget (only when `max_steps ≥ 4`) a **checkpoint notice** is appended to the
  latest tool message (``[SYSTEM NOTICE — iteration budget checkpoint]``; persisted with
  `db.append_message_content`, `message.updated` emitted) telling the agent to save progress.
  The earlier step-limit error path (`code="step_limit"`) is gone.
- **Verify nudge** (`agent.verify_nudge`, default `true`): a small in-memory ledger records
  successful `write_file`/`edit_file` calls that touch non-documentation paths
  (`_edited_paths`, `_last_edit_step`) and successful verification-looking shell commands
  (`_verify_ok_step`; `_looks_like_verify_command` matches pytest, `python -m unittest/compileall/py_compile`,
  `node --check`, npm/pnpm/yarn test|build|lint, cargo/go/make/mvn/gradle/dotnet,
  jest/vitest/mocha, tsc, eslint/ruff/flake8/mypy/pyright, shellcheck, golangci-lint, rspec,
  phpunit, **native builds/runtimes** (`g++`, `gcc`, `clang`, `c++`, `cmake`, `ninja`,
  `msbuild`, `rustc`, `zig`, `Rscript`, `R CMD check`, `julia`, `java`, `javac`, `kotlinc`,
  `swift`, `valgrind`) — **and ad-hoc checks**: an interpreter invocation (`python3 - <<'EOF'`,
  `python3 app.py`, `node -e …`, `bash …`) whose command mentions an edited file or module
  stem, such as the inline property tests agents write for a single-file script). Native
  compiler/valgrind recognition prevents false nudges after a C/C++/Rust/R edit is already
  built and tested. If the model ends its
  turn after an edit without a passing verification run, `_maybe_verify_nudge` appends one
  synthetic user message (`meta: {kind: "nudge", nudge: "verify"}`) and the loop runs again.
  `.md`/`.txt`/`.rst`/`.csv`/`.adoc` edits are ignored; at most one nudge per turn; disabled
  (`verify_nudge: false`) in the backend test fixtures and the e2e server config so scripted
  mock turns keep their exact shapes.

### Promotion (`_promote`)

Queued/steer messages are stored **inactive** where the user typed them. To activate one,
`_promote` inserts a **new active row at the end of the transcript** (same content, same
`meta` with `pending/queued: false` and `promoted_at`), deletes the inactive row, and emits
`message.deleted` (old seq) + `message.created` (new message). Why: the conversation the model
sees is strictly append-only — inserting a user message earlier in history would change the
prefix and invalidate the prompt cache; deleting the shadow row keeps the UI free of
duplicates, so the promoted message simply appears as a normal active user message at the end
of the transcript.

`Runtime.promote_queued(task_id, seq)` (API `POST /api/tasks/{tid}/queue/{seq}/promote`) lets
the user promote a pending message manually; if the task is idle it also starts the worker.
Background completion notices use the same inactive/queued mechanism: when a tracked process
finishes while the worker is active, `Runtime._on_process_finished` stores the
`<background-result>` message inactive (`meta.queued = true`); `_promote_queued` activates it
at the next turn boundary. When the task is idle the notice is stored active and starts the
worker immediately (auto-resume), unless the model already observed that process through
`process_manage` (`_on_process_awaited` drops the pending queued notice).

## 3. One model step: `TaskSession._step_once`

```
task ← db.get_task(task_id)                      # re-read: it may have changed
agent ← rt.agent_for(task)
msgs ← db.list_messages(task_id, active_only=True)

# a) automatic compaction
if compaction.enabled:
    snap = context_snapshot(task, settings, agent, msgs)
    if snap.auto_compact:  await compact_task(rt, task); reload task & msgs

# b) resolve provider + model (error code "model_missing" when not configured)
# c) build the request — deterministic from (task, agent, msgs)
req = build_chat_request(task=task, agent=agent, messages=msgs,
                         tools=[] if self.no_tools else None)   # wrap-up step offers no tools
client = get_client(provider_cfg)

stream_id ← new_id("stream")
self.live ← {stream_id, content: "", reasoning: ""}
emit run.started {stream_id}                    # ephemeral

loop (attempts):
    stream client.stream_chat(model, req)
      text events      → ThinkSplitter.feed → route(channel, piece)
      reasoning events → route("reasoning", piece)
      done event       → ThinkSplitter.flush, remember done
    route(): append to text_parts/reasoning_parts + self.live
             emit message.delta {stream_id, channel, delta}   # ephemeral
    break
  on ProviderError:
      context_length & not retried & compaction enabled:
          compact (manual) → rebuild msgs + req → retry (compact_retry)
      retryable & attempt < 3 & nothing streamed yet & not stopping:
          emit run.retrying {attempt, message}; sleep 2^attempt s (2 s, 4 s) + 0–0.5 s jitter, cap 30 s; retry
      else: raise
  on CancelledError:
      if partial text/reasoning: persist assistant message meta{interrupted, stream_id}; emit message.completed
      raise

self.live ← None
content = joined text, reasoning = joined reasoning, tool_calls = normalized done.tool_calls
meta = {finish_reason, latency_ms, provider_id, model, stream_id}
msg ← db.add_message(role="assistant", content, reasoning, tool_calls, usage, meta, epoch)
emit message.completed {message, stream_id}
rt.record_usage(task, usage, purpose="main", latency_ms, model)   # task totals + usage_log

# d) recoverable stops (no tool calls, tools offered): continue instead of ending empty-handed
finish = done.finish_reason or "stop"
if finish == "length" and not no_tools:
    _length_streak += 1; if ≤ 2: add user nudge (kind=nudge, nudge=length, meta) and return
    else: raise ProviderError(code="output_limit")
if not content.strip() and not reasoning and finish in ("stop", "tool_calls") and not no_tools:
    _empty_streak += 1; if ≤ 2: delete the empty assistant row (message.deleted) + nudge(empty); return
    else: raise ProviderError(code="empty_response")

if tool_calls:
    no_tools → one tool message per call: "Tools are disabled on the last step…" {tools_disabled}
    else     → await _run_tool_batch(task, agent, tool_calls)
```

Details that matter:

- **`self.live`** is the server-side snapshot of the in-flight stream; `GET /api/tasks/{id}`
  returns it as `stream` so a page opened mid-run catches up. It is cleared on completion/error.
- **`ThinkSplitter`** (`agent/think.py`) moves a leading `<think>…</think>` / `<thinking>`
  block out of streamed `content` deltas into the `reasoning` channel (handles tags split
  across deltas, flushes the tail at `done`). Providers that return reasoning in their own
  channel (DeepSeek `reasoning_content`, Anthropic thinking blocks) bypass the splitter.
- **Tool call normalisation** (`_normalize_tool_calls`) ensures every call has an `id`
  (`call_…` if the provider omitted it), a `name` and an `arguments` JSON string (parsed dicts
  are re-serialised; invalid JSON is preserved so tool handling can report a parse error).
- **Empty stream** (a provider that ends without a `done` event) is tolerated: `done` defaults
  to `finish_reason="stop"`, empty usage, no tool calls.
- **Cancellation** stores whatever was streamed as an `assistant` message with
  `meta.interrupted = true` (shown as *(interrupted)*, no historical value lost), and marks
  the tool loop as stopped via the cancellation itself.
- **Recoverable stops → nudges** (OpenCode-style continuations): a reply cut off by the output
  limit gets a synthetic user message (`meta: {kind: "nudge", nudge: "length"}`) asking the
  model to continue exactly where it left off (max 2 continuations per turn; a third raises
  `ProviderError(code="output_limit")`). An empty reply (no text, no reasoning, no tool calls)
  has its blank assistant row deleted and gets an `empty` nudge (max 2; then
  `code="empty_response"`). Both counters reset on any normal reply. Nudge rows appear in the
  transcript as normal `user` messages with `meta.kind="nudge"` and are counted by the loop
  like any other model step.
- **Retry backoff** is exponential with jitter: `min(30, 2·2^(attempt-1)) + rand(0, 0.5)` s.
- Steps that happen only on the first user message: title generation is scheduled by
  `send_message` (not in `_step_once`).

## 4. Tool handling: tool-call repair, batches and guardrails

### 4.1 Batch runner: `TaskSession._run_tool_batch`

One assistant message's tool calls are grouped into **runs of consecutive parallel-capable
calls** (`READ_ONLY_TOOLS = {read_file, grep, glob, skill_view, web_search, web_extract}` plus
`subagent`):

- a run of **≥ 2** calls goes to `_handle_parallel_reads`: every call is prepared/validated,
  `tool.started` is emitted in call order, the calls execute **concurrently** (`asyncio.gather`
  over `execute_builtin` for reads, `agent/subagent.py → run_subagent` for subagents),
  and the `tool` result rows are persisted **in the original call order**;
- `subagent` calls in one step are capped at `subagents.max_parallel` (default 3, max 10):
  calls over the limit are persisted as errors with `meta.limit_reached` instead of launching;
- a single read-only/subagent call, and every other call (`shell`, `write_file`, `edit_file`,
  `ask_user`, `memory`, `workflow_plan`, `workflow_update`, MCP/custom tools), runs through
  `_handle_tool_call` as a **sequential barrier** — approvals and questions are answered one at
  a time in order, and a write is visible to the next call.

### 4.1.1 Subagents: `agent/subagent.py → run_subagent`

A delegated child conversation shares the parent task's workspace, agent profile,
provider/model and approval policy, but starts with an empty message list:

- The brief is `args.prompt` + optional `args.context` (labelled `## Additional context`) as
  the only user message; the system prompt is built fresh by
  `build_subagent_system_prompt` (compact subagent identity + sandboxed rules + project
  standards / memory / skill snapshot / custom instructions / environment / location; no
  workflow plan). Child messages are kept only in memory — nothing is persisted in the
  parent transcript except the final `subagent` tool result.
- Child tools: `tools_for_subagent(agent, web_enabled=…)` = the parent agent's allowed
  builtins minus `ask_user`, `memory`, `vision_analyze` and all workflow tools, and never `subagent` itself —
  no recursion, no user questions, no global memory edits. Consecutive read-only child calls
  run concurrently too; child writes/shell are sequential.
- Child tool approvals: `needs_approval` uses the parent task's `approval_mode`; when an
  action needs approval, the child calls `rt.request_approval(parent_task, "<parent call id>-<step>-<i>-<id>", …)`,
  so an **approval card appears on the parent task**; `allow` / `deny` / remember rules apply
  exactly like a direct parent tool call. A denied action returns the reason inside the child
  conversation so it can adapt.
- Loop: `_call_model` retries retryable `ProviderError`s (3 attempts, jittered backoff),
  records each call with `purpose="subagent"` (debug captures too), streams thinking via
  `ThinkSplitter`, and runs up to `min(settings.agent.max_steps, SUBAGENT_MAX_STEPS=40)` steps. It
  handles tool calls, parallel read-only child batches, length/empty continuations; the final
  text is capped at `MAX_RESULT_CHARS=16_000` and returned as
  `{ok, content, meta: {subagent, description, steps, duration_ms, tokens_in, tokens_out, files_touched}}`.
  If the child touched files/shell, the runtime calls `emit_files_changed(parent_task)` once
  after it finishes (not per child write).
- Usage: `Runtime.record_usage(..., purpose="subagent")` logs a `usage_log` row and adds the
  tokens/cost to the task totals **without** overwriting `context_tokens` / `last_usage`
  (those keep tracking the main conversation's context meter); Statistics shows a
  **Subagents** purpose row.
- Nesting is prevented by both schema filtering and the child `allowed_names` check; a child
  that calls `subagent` receives a tool error inside its own loop.

This gives the speed of parallel reads without breaking the deterministic transcript: replayed
history always has results in the same order as the calls, which keeps the prompt-cache prefix
stable.

### 4.2 Tool-call repair: `tools/repair.py → repair_tool_call(name, args)`

Before validation, every call is passed through an unambiguous, conservative repair pass
(`_prepare_call`):
- **name aliases** for common cross-provider names (`bash`/`sh`/`terminal` → `shell`,
  `read`/`view`/`open` → `read_file`, `write`/`create` → `write_file`,
  `edit`/`patch`/`replace` → `edit_file`, `search`/`find_in_files` → `grep`, `find`/`ls` → `glob`,
  …) plus `functions.`/`default_api:`/`tool.` prefixes stripped;
- **parameter aliases** (`file_path`/`filename`/`file` → `path`, `cmd` → `command`,
  `cwd`/`dir`/`directory` → `workdir`, `oldString`/`oldText` → `old_string`,
  `newString`/`newText` → `new_string`, `replaceAll` → `replace_all`, `startLine`/`offset` →
  `start_line`, `endLine`/`limit` → `end_line`, …);
- **scalar coercions** (`"5"` → `5` for integer args, `"false"` → `false` for booleans,
  single URL string → `[url]` for `web_extract`, JSON-encoded list/dict strings decoded);
- **unknown keys dropped** when the tool's schema is closed.

Repairs are never silent: the tool result is prefixed with a `<tool-repair>…</tool-repair>`
block naming each change (e.g. `There is no "bash" tool, so this ran as "shell"`), so the model
learns the real schema.

### 4.3 Guardrails and loop ledgers

- **Repeated-call guardrail** (`_tool_sig` = `name + canonical JSON args`, `_tool_stats`
  per turn): the 3rd identical call with the same result gets an inline note appended
  (`[Note: identical call repeated 3 times …]`); from the 4th identical call on the call is
  **not executed** — the tool result is `ok=false, guardrail=true` with “Not run again: this is
  attempt N of the exact same call…”. A successful `write_file`/`edit_file`/`shell` resets the
  streaks of all *other* signatures (progress). Web tools are also capped at 50 calls per turn.
- **Verification ledger** (`_verification_ledger`) feeds the verify nudge described in §2.
- **Segment budget checkpoint** at 80 % of `max_steps` (§2).

### 4.4 Serial path: `TaskSession._handle_tool_call`

```
name, args, parse_err, notes ← _prepare_call(tc)     # JSON parse + repair_tool_call
emit tool.started {tool_call_id, name, args}                     # ephemeral
on parse error: finish(ok=False, "Tool call rejected: invalid JSON…")

finish(ok, content, meta={}) =
    _verification_ledger(name, args, ok, meta)
    db.add_message(role="tool", _with_notes(content, notes), tool_call_id, tool_name=name,
                   meta={ok, …}, epoch=task.prompt_epoch)
    emit message.completed {message}

1. name == "workflow_plan" → _handle_workflow_plan(...); name == "workflow_update" → _handle_workflow_update(...)   (see 08)
1b. name == "vision_analyze" → _handle_vision_analyze(...)   (image path → auxiliary vision call → text analysis)
2. name not in BUILTIN_TOOL_NAMES → finish(False, "Unknown tool … use the salfa CLI …")
2b. name in WEB_TOOL_NAMES (web_search | web_extract) and not settings.web.enabled
       → finish(False, "Web access is disabled — enable it in Settings …")
3. not agent.allows_tool(name) → finish(False, "Tool `x` is not enabled for agent …")
4. name == "ask_user":
       create question row (question, options ≤ 8)
       fut = Future(); pending_questions[q.id] = fut
       status ← "awaiting_input"; emit question.requested
       answer = await fut                    # resolved by POST /api/questions/{qid}
       status ← "running"; emit question.resolved
       None (cancelled) → finish(False, "cancelled", {cancelled})
       else → answer_question(q.id, answer); finish(True, "User answered: …")
5. approval gate:
       read_only = name in READ_ONLY_TOOLS = {read_file, grep, glob, skill_view, web_search, web_extract}
       if needs_approval(settings, task.approval_mode, name, args, read_only):   (approval.py)
           preview = await asyncio.to_thread(rt.build_preview, task, name, args)
           decision = await rt.request_approval(task, tool_call_id, name, args, preview)
               → creates approvals row (status pending), pending_approvals[a.id]=Future,
                 status ← "awaiting_approval", emit approval.requested
               → resolved by POST /api/approvals/{aid} {decision: allow|deny, reason, remember}
                 (future result {decision: allow|deny|cancelled, reason, remember})
           if not allow:
               cancelled → finish(False, "approval cancelled", {cancelled})
               denied    → finish(False, "The user denied this action. Reason: …", {denied})
           if remember: add_rule(sm, remember_rule_for(name, args))
6. repeated-call guardrail check (_guardrail_block) → blocked: finish(False, msg, {guardrail: true})
7. execute: result = await execute_builtin(rt.tool_context(task), name, args)
   if the same call already produced this result twice: append the "identical call repeated" note
   finish(result.ok, content_out, result.meta)
   _note_tool_result(name, sig, content_base, ok, meta)
   if name in {write_file, edit_file, shell}: await asyncio.to_thread(rt.emit_files_changed, task_id)
```

### Approval policy (`approval.py`)

```python
MUTATING_TOOLS = {"write_file", "edit_file", "shell"}                 # approval.py
SAFE_TOOLS     = {"read_file", "grep", "glob", "skill_view", "ask_user", "memory", "vision_analyze",
                  "workflow_plan", "workflow_update", "web_search", "web_extract"}
READ_ONLY_TOOLS = {"read_file", "grep", "glob", "skill_view", "web_search", "web_extract"}   # tools/schemas.py

def needs_approval(settings, mode, tool, args, *, read_only):
    if mode == "yolo": return False
    if tool in SAFE_TOOLS: return False
    for rule in settings.approvals.rules:         # {"tool": "write_file"} or {"tool": "shell", "prefix": ...}
        if rule_matches(rule, tool, args): return False
    if mode == "auto" and read_only: return False
    return True
```

So: **Manual** (`ask`) asks for every write/edit/shell; **Auto** additionally lets
built-in read-only tools (`read_file`, `grep`, `glob`, `skill_view`, `web_search`, `web_extract`)
and user-authored custom tools marked `read_only: true` through; **YOLO** never asks. Both web
tools sit in `SAFE_TOOLS`, so they never trigger an approval card in any mode — and
`GET /api/tools` reports them with `read_only: true` from `READ_ONLY_TOOLS`. MCP tools are
forced to `read_only=false` regardless of the server's `readOnlyHint`. `remember_rule_for`
derives the “Always allow” rule: for `shell` it is
`{tool: "shell", prefix: <the exact command>, exact: true}`, for anything else
`{tool: <name>}`. Hand-written shell prefix rules remain possible in settings but never match
commands that append shell control operators (`;`, `&`, `|`, `$`, `(`, `)`, `<`, `>`, backticks
or newlines), so a rule for `npm test` cannot approve `npm test; evil`.

### Previews (`Runtime.build_preview`)

Before asking, the runtime computes a compact human-readable preview for the approval card:
for `shell` the command rendered as a monospace line; for `write_file` a unified diff against
the current file (or “new file” + first lines); for `edit_file` a diff of `old_string →
new_string` or the whole file after applying; for `skill_view`/`ask_user`/`memory` a summary
of arguments. The preview is stored on the approval row and shown in the card
(`DiffView` for diffs).

### Stopping and cleanup

`Runtime.stop_task` → `TaskSession.stop()` sets `stop_requested` and cancels the worker.
`on_worker_cancelled`:

1. every pending approval → future cancelled, row `cancelled` (“Task stopped by the user”),
   `approval.resolved`;
2. every pending question → future cancelled, `question.resolved`;
3. pending **steers become queued** (so the user's text is not lost — they will be promoted
   when the task runs again);
4. `repair_dangling_tool_calls` — for an assistant message with `tool_calls` that lacks
   matching `tool` rows, inserts `tool` messages `ok=false, interrupted=true`
   (“Tool call was interrupted before it produced a result.”). This keeps the API message
   sequence valid (every tool call must have a result);
5. `status ← "idle"`.

`after_worker` (always runs in `finally`): clears `session.worker`, `session.live`, emits
`run.finished {task_id, status}`. It does **not** schedule any learning — reflection is
manual-only (`learn_now` / `POST /api/tasks/{tid}/learn`).

### Failure path: `fail_run`

Sets `status="error"`, stores `error` text (and `error_code` in the payload), emits
`run.error {message, code, retryable, detail}` and `task.updated`. The GUI shows the red
banner with **Resume**. Retryable provider failures were already retried up to 3 times inside
`_step_once` (see above) before reaching this.

### Resume and server restarts

- `Runtime.resume_task(task_id)`: runs `repair_dangling_tool_calls`, refuses if the worker is
  already running, sets `status="running"`, emits `task.updated`, `session.start()`.
- On boot, `Runtime.startup()` calls `db.reset_running_tasks()` (tasks left in
  `running`/`awaiting_*` by a previous process become `interrupted`) and
  `db.cancel_all_pending()` (stale approval/question rows are cancelled). The user can Resume;
  the loop re-reads state from the DB and continues.
- The live `asyncio.Task`s do not survive a restart; only DB state does. `TaskSession` objects
  are recreated lazily by `Runtime.session(task_id)`.

## 5. Questions (`ask_user`)

- `db.create_question(task_id, tool_call_id, question, options)` → row `questions` with
  `status="pending"`.
- `Runtime.answer_question(qid, answer)` resolves the future (`None` if dismissed/cancelled);
  the API endpoint accepts `{answer}` or `{cancelled: true}`.
- The question and the user's answer become part of the tool result content (`User answered:
  …`), so the model sees them in the next step.
- While waiting, the task status is `awaiting_input`; a stopped/cancelled task cancels
  questions and the tool result says the question was cancelled.

## 6. Parallel tasks and concurrency model

- Each task has its own `TaskSession` and therefore its own `worker` `asyncio.Task` and
  provider stream; tasks never share mutable turn state. Running N tasks = N concurrent
  coroutines on the single loop — I/O-bound (HTTP streams, subprocesses via asyncio), so this
  scales to many tasks easily.
- Shared state is safe because everything on the loop is cooperative: the only awaits inside
  `_step_once` / `_handle_tool_call` are I/O (provider stream, approval/question futures,
  subprocess), and DB writes are synchronous between awaits.
- `Runtime.emit` can be called from any coroutine; the EventBus puts the envelope into every
  subscriber queue (non-blocking `put_nowait`, bounded queue with oldest-drop) and persists
  persistent event types to the `events` table.
- The default `send_mode` for messages sent while running comes from `agent.send_mode` or the
  per-request `mode` (`steer`|`queue`); the composer's Queue/Steer toggle sends it.

## 7. Background jobs

| Job | Trigger | Function | Notes |
| --- | --- | --- | --- |
| **Title generation** | first user message of a task with `title_source="auto"` | `_generate_title` → `aux_complete(sm, "title", …)` | `max_tokens=512` (reasoning gateways may spend the budget thinking even with effort `off`); if the reply ended `finish_reason="length"` without text, retried once with 1 536 tokens; `Runtime.TITLE_SYSTEM` is channel-agnostic (conversations and coding tasks, greetings get a descriptive title too) and asks for only the title (≤ 6 words); strips `Title:`/`Name:` prefixes, quotes (incl. typographic), bullets and a trailing period, caps at 60 chars; refusal-like replies (`No coding task provided`, `No task`, `N/A`, `none`, `untitled`, `not applicable` — `_BAD_TITLE_RE`) are discarded so the first-message fallback is kept; usage logged per attempt; falls back to the first words of the message on any error; updates the task only if still `title_source == "auto"`. |
| **Reflection (learning)** | `after_worker` (mode/trigger per settings) or `learn_now(task_id)` | `run_reflection(rt, task, scope="turn"|"task", explicit=…)` | see [07](07-memory-skills-learning.md); deduplicated per task via `_reflections`. |
| **Compaction** | inside `_step_once` (auto threshold) or API `POST /compact` | `compact_task` | see [04](04-tokens-and-compaction.md). |
| **Self-update** | API `POST /api/update/apply` | `update.apply_update` | subprocess pipeline, optional process restart (see [12](12-changes-review-update.md)). |
| **MCP connect/test** | API / `salfa tool list` | `mcp/manager.py` | connections opened per call/test, not kept warm. |
| **Background shell completion** | tracked process exit (background mode or foreground timeout adoption) | `ProcessRegistry._monitor` → `Runtime._on_process_finished` | appends a user-role `<background-result>` message; queued while the worker runs (promoted at the next turn boundary) and auto-resumes an idle task; `process_manage` results that already observed the exit drop the duplicate notice via `_on_process_awaited` |

## 8. What the agent core does *not* do

- It does not plan or decompose tasks by itself (the agent does so with the
  `workflow_plan` tool; see [08](08-workflows-engine.md)).
- It does not run write/edit, approval-gated, `process_manage`, workflow, `ask_user` or
  MCP/custom tool calls in parallel. Consecutive read-only calls, `vision_analyze`, `subagent`
  calls and `shell` calls that require no approval (YOLO or an allow rule) run concurrently
  through `_handle_parallel_reads`; everything else is a sequential barrier (§4.1). A long
  foreground `shell` call that hits its timeout is adopted into the tracked background job
  registry instead of being killed, so the model continues and gets a `<background-result>`
  notice on completion; other tasks and subagents continue independently.
- It does not mutate the system prompt or tool list between steps — only a new epoch (explicit
  rebuild, compaction, model switch, workspace change) or the tool-free wrap-up step
  (`tools=[]` on the final step) changes the request shape.
- It does not hide provider errors; they are classified (`providers/base.py`), retried when
  retryable, and otherwise surfaced verbatim in the task.

Next: [Prompt & context assembly →](03-prompt-and-context.md)
