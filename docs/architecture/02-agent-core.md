# 2. The agent core

**Salfa's agent core is its own implementation** — there is no LangChain, LlamaIndex, AutoGen,
CrewAI, OpenAI Agents SDK or similar under the hood. It lives in `runtime.py` (`Runtime` +
`TaskSession`) and is built directly on `asyncio`, the provider clients in `providers/`, and the
SQLite message store. This chapter walks through it from start to finish.

```
Runtime (one per server process)
 ├─ sessions: dict[task_id → TaskSession]      one per task that has ever run in this process
 ├─ pending_approvals: dict[approval_id → Future]
 ├─ pending_questions: dict[question_id → Future]
 ├─ events: EventBus                            publish → subscriber queues (WS) + events table
 ├─ _bg: set[Task]  ·  _reflections: dict[task_id → Task]
 └─ stores: agents, memory, skills, workflows, tracker(changes), review, mcp, tools_custom

TaskSession (per task)
 ├─ worker: asyncio.Task | None       the _main coroutine while a turn is running
 ├─ stop_requested: bool
 ├─ live: {stream_id, content, reasoning} | None   current stream snapshot (served in task detail)
 └─ steps_since_turn: int             model steps in the current user turn (max_steps)
```

Try it mentally against `backend/salfa/runtime.py`: `class TaskSession` starts at the
`StepLimitExceeded` marker, `Runtime.send_message` / `stop_task` / `resume_task` /
`resolve_approval` / `answer_question` / `promote_queued` are the public entry points.

## 1. Starting a turn: `Runtime.send_message`

`send_message(task_id, text, mode=None, …)` does, in order:

1. **Expand `@references`** (`expand_references`): parses `@path` / `@path#symbol` tokens
   against the workspace roots, appends a `<referenced-context>` block to the text, returns
   `(expanded_text, refs_meta)`. Unknown paths are skipped; unknown symbols are recorded with
   `missing: true` (the UI strikes those chips through). Limits: 12 000 chars per reference,
   8 references, 48 000 chars total.
2. **Append `<workflow-status>`** when the task has a workflow bound (see [08](08-workflows-engine.md)).
3. Decides how to store the message:
   - Task **idle**: a new **active** `user` message is inserted (`seq` = next), `meta` carries
     `refs` (and `steer`/`queued` flags when relevant), `epoch` = current `prompt_epoch`.
     Title generation is scheduled if `title_source == "auto"` and there is no user message yet.
   - Task **running**: the message is stored **inactive** (not visible to the model yet) with
     `meta.steer = true, meta.pending = true` (steer mode) or `meta.queued = true`. A WS
     `message.created` informs the GUI (pending chip).
4. If the task is idle → `status = "running"`, WS `task.updated`, `TaskSession.start()`.

`start()` creates the worker `asyncio.Task(self._main())` unless one is already running and
resets `steps_since_turn`.

## 2. The worker loop: `TaskSession._main`

```
try:
    status ← "running"
    while not stop_requested:
        _promote_steers()                       # pending steers → active messages at the tail
        last ← last_active_message()
        if last is None or (last.role == "assistant" and no tool_calls):
            if not _promote_queued(): break     # nothing queued → turn finished
            steps_since_turn ← 0; continue
        await _step_once()                      # one model call (+ its tool batch)
        steps_since_turn += 1
        if steps_since_turn ≥ max_steps: raise StepLimitExceeded
    status ← "idle"
except CancelledError:      on_worker_cancelled()        # user pressed Stop
except StepLimitExceeded:   fail_run(code="step_limit")
except ProviderError:       fail_run(code=exc.code, retryable=…)
except Exception:           fail_run(code="internal")
finally:                    after_worker()                # emits run.finished, schedules reflection
```

Key points:

- **The loop is driven by message roles, not by a plan.** After `_step_once` stores an
  assistant message with `tool_calls`, the tool messages are appended (inside
  `_handle_tool_call`), the last active message is now a `tool` message, so the next iteration
  calls `_step_once` again. When the model answers with no tool calls, the last active message
  is an assistant message without tool calls → the turn ends unless a queued message is
  promoted.
- **Steers are promoted at the top of every iteration** — i.e. at the next *step boundary*,
  before the next model call — so the model sees them mid-run.
- **Queued messages** are promoted only when the assistant would otherwise end the turn. The
  loop then continues as a new user turn (with a fresh `steps_since_turn`).
- **`max_steps`** (`agent.max_steps`, default 100) counts model calls per user turn. Hitting
  it raises `StepLimitExceeded` → task `error` with “Reached the step limit…”; a new message
  or Resume continues.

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
req = build_chat_request(task=task, agent=agent, messages=msgs)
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
          emit run.retrying {attempt, message}; sleep min(8, 1.5·attempt); retry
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

for tc in tool_calls: await _handle_tool_call(task, agent, tc)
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
- Steps that happen only on the first user message: title generation is scheduled by
  `send_message` (not in `_step_once`).

## 4. Tool handling: `TaskSession._handle_tool_call`

Called once per tool call of the assistant message, sequentially (tool batches are not run in
parallel — deterministic order, and approvals are answered in order).

```
emit tool.started {tool_call_id, name, args}                     # ephemeral
parse arguments JSON → on error: finish(ok=False, "Tool call rejected: invalid JSON…")

finish(ok, content, meta={}) =
    db.add_message(role="tool", content, tool_call_id, tool_name=name,
                   meta={ok, …}, epoch=task.prompt_epoch)
    emit message.completed {message}

1. name == "workflow_complete" → _handle_workflow_complete(...)   (see 08)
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
       read_only = name in READ_ONLY_TOOLS = {read_file, skill_view, web_search, web_extract}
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
6. execute: result = await execute_builtin(rt.tool_context(task), name, args)
   finish(result.ok, result.content, result.meta)
   if name in {write_file, edit_file, shell}: await asyncio.to_thread(rt.emit_files_changed, task_id)
```

### Approval policy (`approval.py`)

```python
MUTATING_TOOLS = {"write_file", "edit_file", "shell"}                 # approval.py
SAFE_TOOLS     = {"read_file", "skill_view", "ask_user", "memory",  # tools/schemas.py
                  "workflow_complete", "web_search", "web_extract"}
READ_ONLY_TOOLS = {"read_file", "skill_view", "web_search", "web_extract"}   # tools/schemas.py

def needs_approval(settings, mode, tool, args, *, read_only):
    if mode == "yolo": return False
    if tool in SAFE_TOOLS: return False
    for rule in settings.approvals.rules:         # {"tool": "shell", "prefix": "npm test"} or {"tool": "write_file"}
        if rule_matches(rule, tool, args): return False
    if mode == "auto" and read_only: return False
    return True
```

So: **Manual** (`ask`) asks for every write/edit/shell; **Auto** additionally lets
read-only tools (`read_file`, `skill_view`, `web_search`, `web_extract`) through; **YOLO**
never asks. Both web tools sit in `SAFE_TOOLS`, so they never trigger an approval card in any
mode — and `GET /api/tools` reports them with `read_only: true` from `READ_ONLY_TOOLS`. `remember_rule_for` derives the
“Always allow” rule: for `shell` it is `{tool: "shell", prefix: <the exact command>}`, for
anything else `{tool: <name>}` (this is also how `salfa tool call …` gets whitelisted via its
shell command prefix).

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
`run.finished {task_id, status}`, and — if the task ended `idle`, wasn't stopped by the user,
and learning mode/trigger allow — calls `schedule_reflection(task_id)`.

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
| **Title generation** | first user message of a task with `title_source="auto"` | `_generate_title` → `aux_complete(sm, "title", …)` | `max_tokens=512` (reasoning gateways may spend the budget thinking even with effort `off`); if the reply ended `finish_reason="length"` without text, retried once with 1 536 tokens; `Runtime.TITLE_SYSTEM` asks for only the title (≤ 6 words); strips `Title:`/`Name:` prefixes, quotes (incl. typographic), bullets and a trailing period, caps at 60 chars; usage logged per attempt; falls back to the first words of the message on any error; updates the task only if still `title_source == "auto"`. |
| **Reflection (learning)** | `after_worker` (mode/trigger per settings) or `learn_now(task_id)` | `run_reflection(rt, task, scope="turn"|"task", explicit=…)` | see [07](07-memory-skills-learning.md); deduplicated per task via `_reflections`. |
| **Compaction** | inside `_step_once` (auto threshold) or API `POST /compact` | `compact_task` | see [04](04-tokens-and-compaction.md). |
| **Self-update** | API `POST /api/update/apply` | `update.apply_update` | subprocess pipeline, optional process restart (see [12](12-changes-review-update.md)). |
| **MCP connect/test** | API / `salfa tool list` | `mcp/manager.py` | connections opened per call/test, not kept warm. |

## 8. What the agent core does *not* do

- It does not plan or decompose tasks on its own (that's what [workflows](08-workflows-engine.md)
  and the prompt's operating rules are for).
- It does not run tool calls in parallel or speculative loops.
- It does not mutate the system prompt or tool list between steps — only a new epoch (explicit
  rebuild, compaction, model switch, workflow/workspace change) does that.
- It does not hide provider errors; they are classified (`providers/base.py`), retried when
  retryable, and otherwise surfaced verbatim in the task.

Next: [Prompt & context assembly →](03-prompt-and-context.md)
