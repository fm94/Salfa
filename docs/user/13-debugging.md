# 13. Debugging: requests, responses & prompt cache

Salfa can record **every model call** of a task — exactly what was sent to the provider and
exactly what came back — and show it in the task's **Debug** tab. This is the tool for
answering questions like *“what did the agent actually see?”*, *“was my reference/context
really injected?”*, *“why did the provider return that?”* or *“why is the cache rate 0%?”*.

## Enabling capture

**Settings → Agent & compaction → Debug — request & response capture**:

| Field | Key | Default | Meaning |
| --- | --- | --- | --- |
| Capture model requests | `debug.enabled` | off | While on, every task and quick chat gets a **Debug** tab and every model call is recorded. |
| Captures kept per task | `debug.max_entries` | 30 | Older captures beyond this are pruned (1–500). |
| Max payload size (KB) | `debug.max_chars` (bytes) | 400 | Cap per stored request and per response; larger payloads are truncated with a visible `…[truncated at N chars]` marker (2 000–5 000 000 bytes). |

Press **Save debug settings**. The tab appears immediately for all open tasks (in the tab bar:
Chat · Files · Changes · Review · Workflow · **Debug**). Turning capture off hides the tab from
the GUI but keeps existing captures until you clear them or delete the task. Quick chats show
two tabs while capture is on — **Chat** and **Debug** — so their requests (quick-chat prompt,
the `web_search`/`web_extract` schemas, messages) and responses are inspectable too.

Auxiliary captures: the `title` entry shows the auto-title call. Reasoning gateways can spend
the whole budget thinking even with effort `off`, so Salfa gives the title call a 512-token
budget and retries once with 1 536 tokens when a reply ended truncated without text — a
single `title` capture shows the attempt that produced the title (or the error if it fell
back to the message-derived title).

The Debug tab shows the exact request and response as syntax-highlighted JSON (keys, strings,
numbers, booleans/null and punctuation):

- **Capture list** (left): one row per model call — `#n`, the purpose (`main` for chat turns;
  `title`, `compaction`, `reflection` for the auxiliary calls), status (`ok`, `error`,
  `cancelled`), time, latency, attempt number, provider/model and payload sizes
  (↑ request, ↓ response). New captures appear live as the agent runs; the newest is selected
  automatically.
- **Detail** (right) with three views:
  - **Request** — the exact wire request: method, URL, headers (secrets redacted — see below)
    and the JSON body. For OpenAI-compatible providers that body is `model`, `stream`,
    `stream_options`, `messages` (system prompt first, then the whole history, with
    `<referenced-context>` and `<workflow-status>` blocks already appended), `tools` (the full
    schemas), `reasoning_effort` and any provider extras. The **system prompt here is the
    complete injected context**: identity, agent profile, operating rules, environment,
    location/workspace folders, `AGENTS.md` standards, memory snapshot, skill index, workflow
    instructions (static; the live plan is in `task.workflow`, not the epoch), custom
    instructions. Anthropic/Copilot/mock requests are shown in their own wire
    shape. The system prompt text does **not** contain the tool schema definitions — those
    are sent only in the separate top-level `tools` array (and `messages[0].content` only
    mentions tools in its behavioural rules and the CLI bridge hint), so there is no
    duplicate tool-definition token cost in the prompt. Workflow instructions and the two
    workflow tool schemas appear only when the task's Workflow toggle is on.
  - **Response** — the assembled result: `text`, `reasoning`, `tool_calls`, `usage`
    (including `cached_tokens`), `finish_reason`, the HTTP status — or the `error` (HTTP body
    for 4xx/5xx, timeout, stream error, cancellation).
  - **Stream events (N)** — the raw response chunks in arrival order, exactly as parsed from
    the provider stream (SSE `data:` objects), or the raw string for non-JSON lines.
- **Copy view** copies the currently shown JSON to the clipboard — ideal for pasting into a
  bug report.
- **Clear** deletes all captures of this task (captures are also removed when the task is
  deleted).

Captures are stored in SQLite (`debug_log` table in `state.db`), capped per task, and never
leave your machine.

## What is (and is not) recorded

- **Recorded**: every model request of the task and its provider — main chat turns (including
  retries with `attempt` > 1 and the request that hit a context-length error), plus auxiliary
  calls: task **title** generation, **compaction** summaries and **learning reflection**.
- **Redacted**: the `Authorization`, `x-api-key`, `api-key`, `x-goog-api-key`, `Cookie` and
  `Proxy-Authorization` headers are stored as `***`. API keys never appear in a capture.
- **Not recorded**: shell commands, file contents read by tools or HTTP traffic of
  `web_search`/`web_extract` — those are visible as ordinary tool messages in the *next*
  request's message list and on the Chat tab's tool cards.

## Why does the cache rate show 0%?

The status bar's **cache** segment is `cached_tokens / input_tokens` summed over the session;
each turn's number comes from the provider's own usage report. Things to know:

1. **Providers only cache prompts above a minimum size.** DeepSeek-style gateways typically
   need a few hundred tokens before the first cache block exists — a tiny conversation
   (a short quick chat, a first greeting) legitimately reports `cached_tokens: 0`. Verified
   against a DeepSeek gateway: a ~600-token prompt started hitting 512 cached tokens from the
   second/third turn on; a ~70-token prompt never cached.
2. **Some providers never report cached tokens** (or don't cache at all). The counter only
   reflects what the provider's `usage` object says (`prompt_cache_hit_tokens`,
   `prompt_tokens_details.cached_tokens` or Anthropic's `cache_read_input_tokens`).
3. **Regular tasks with a frozen prompt epoch normally reach 90 %+ from the second turn.**
   Salfa keeps the cache prefix valid by rebuilding the system prompt + tool list only at an
   epoch boundary and keeping history strictly append-only.
4. **What legitimately resets the cache** (the next request re-sends a different prefix):
   switching **model/provider**, **compaction**, changing workspace folders, toggling the
   **Workflow** switch or the per-chat **Skills** selection (both rebuild the prompt epoch),
   toggling **Web access** (the tool list changes) — for existing tasks the Web-access change
   applies when the prompt epoch is rebuilt (new task, model switch or toggling
   Workflow/Skills). The task workflow plan updates live without a new epoch. Changing only the
   **reasoning effort** or the approval mode does *not* reset it.
5. **How to check**: open the Debug tab and look at a `main` capture's **Response** view —
   `usage.cached_tokens` and `usage.input_tokens` are exactly what the provider reported. Compare
   two consecutive turns: the second request's `messages` should start byte-identical to the
   first one (the Debug *Request* views make this obvious: same system prompt, same tools, the
   first turn's messages followed only by new ones).

## Quick recipes

- **“Is my `@file` reference in the prompt?”** — send a message with `@src/app.py`, open
  Debug → latest `main` → *Request*: the last user message ends with the
  `<referenced-context>` block.
- **“What does the agent know about the workspace?”** — Debug → *Request* → search the system
  prompt for the `## Location` / `## Environment` sections.
- **“Why did the run fail?”** — the failed call is in the list with status `error`; *Response*
  shows the provider's error body (rate limit, context length, auth, timeout) and the attempt
  number tells you whether a retry followed.
- **“Which tool schemas were offered?”** — *Request* → `tools` array (or the `tools` names in
  the mock provider's capture).
- **“Did compaction run and what summary did it produce?”** — look for a `compaction` capture
  (its *Response* holds the handoff summary).

## API

The GUI uses the same endpoints, handy for scripts:

- `GET /api/tasks/{tid}/debug` → `{enabled, entries: [{id, purpose, provider_id, model,
  attempt, status, latency_ms, created_at, request_chars, response_chars}]}`
- `GET /api/tasks/{tid}/debug/{entry_id}` → `{entry: {…, request: {url, headers, body},
  response: {…}}}`
- `DELETE /api/tasks/{tid}/debug` → clears the task's captures

Live events: `debug.recorded` (a new capture arrived) and `debug.cleared` are pushed over the
WebSocket while capture is enabled.

See also: [Settings reference](10-settings-reference.md) ·
[Troubleshooting](12-troubleshooting.md)
