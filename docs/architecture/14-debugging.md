# 14. Debugging & observability

How Salfa records model traffic for the **Debug** tab, how captures flow from the provider
clients into SQLite and the GUI, and how to use them to diagnose prompt caching, context
injection and provider errors.

Files: `config.py` (`DebugSettings`), `providers/base.py` (capture helpers), every provider
client (`capture=` kwarg), `auxiliary.py`, `runtime.py` (`debug_capture` / `finish_debug`, `_step_once`,
`_generate_title`), `agent/compact.py`, `agent/learning.py`, `db.py` (`debug_log`),
`server/api.py` (debug routes), `frontend/src/tabs/DebugTab.tsx`.

```mermaid
flowchart LR
    A["provider stream_chat(capture=…)<br/>capture_request / capture_response"] --> B["capture dict<br/>request · response · events · usage · error"]
    B --> C["finish_debug() → db.add_debug_log"]
    C --> D[("debug_log table")]
    D --> E["GET /api/tasks/{tid}/debug"]
    E --> F["DebugTab — Request · Response · Stream events"]
```

## 1. Settings

```python
class DebugSettings(_Model):
    enabled: bool = False
    max_entries: int = 30      # per task; oldest pruned on insert
    max_chars: int = 400_000   # cap per stored request and per response payload
```

`settings.debug` is a normal settings section (GUI card *Debug — request & response capture*
in Settings → Agent & compaction; `PATCH /api/settings {"debug": {...}}`). It is read live:
`Runtime.debug_capture()` checks `settings.debug.enabled` on every model call, so toggling it
takes effect for the very next call of every running task.

## 2. Capture protocol (provider clients)

Clients accept an optional mutable `capture: dict` keyword on `stream_chat` and `complete`:

```python
client.stream_chat(model, req, capture=capture)   # openai_compat, anthropic, copilot, mock
client.complete(model, req, capture=capture)
```

Helpers in `providers/base.py`:

```python
_SECRET_HEADERS = {"authorization", "x-api-key", "api-key", "x-goog-api-key",
                   "cookie", "proxy-authorization"}
redact_headers(headers)                       # value → "***" for those names
capture_request(capture, *, url, headers, body, method="POST")
    # → capture["request"] = {"method", "url", "headers": redact_headers(headers), "body"}
capture_response(capture, payload)            # → capture["response"] = payload
```

Both helpers are no-ops when `capture is None` — the normal path costs nothing.

What each client records:

| Client | Request `body` | Response payload |
| --- | --- | --- |
| `OpenAICompatClient.stream_chat` | the exact dict passed to `httpx` (`build_body`: model, stream, stream_options, messages, tools, max_tokens, reasoning_effort / thinking extras) | `{http_status, raw_events, finish_reason, usage, tool_calls, text, reasoning}` — `raw_events` is every parsed SSE `data` chunk in order (strings for non-JSON lines), capped at 5 000 entries |
| `OpenAICompatClient.stream_chat` errors | — | HTTP ≥ 400 → `{http_status, error: <body ≤ 4 000 chars>}`; stream `error` chunk → `{http_status, raw_events, error}`; timeout / connection → `{error}`; `ProviderError` raised afterwards as usual |
| `AnthropicClient.stream_chat` | `build_body` output (Anthropic messages/tools/thinking) | same envelope with the Anthropic SSE events (`message_start`, `content_block_delta`, …) |
| `CopilotClient.stream_chat` | routes by model `api` to `OpenAICompatClient`, `ResponsesClient`, or the Copilot Anthropic client (the derived Copilot base URL/token + redacted Copilot headers appear in the capture) | same |
| `MockClient.stream_chat` | synthetic `{provider: "mock", model, stream, effort, max_tokens, purpose, system, messages, tools: [names]}` | `{http_status: 200, raw_events, finish_reason, usage, tool_calls, text, reasoning}` (the mock wraps `_stream_chat` to tee every yielded event) |
| `complete(...)` (all clients) | same as streaming (aux calls) | same |

`aux_complete(..., capture=capture)` forwards the dict to `client.complete` and stamps
`capture["provider_id"]` / `capture["model"]` with the resolved auxiliary target.

## 3. Runtime lifecycle

```python
# Runtime
debug_capture(task, purpose="main", *, provider_id="", model="", attempt=1) -> dict | None
    # None when settings.debug.enabled is false; else a mutable dict:
    # {task_id, purpose, provider_id, model, attempt, started, request: None, response: None}

finish_debug(capture, *, status="ok", error=None, latency_ms=None) -> entry | None
    # caps request/response JSON at debug.max_chars (appends "…[truncated at N chars …]"),
    # inserts into debug_log (pruning to debug.max_entries), emits "debug.recorded"
```

`TaskSession._step_once` creates one capture per attempt inside the retry loop:

```
attempt += 1
capture = rt.debug_capture(task, "main", provider_id=…, model=…, attempt=attempt)
try:
    async for ev in client.stream_chat(model, req, capture=capture): …
    rt.finish_debug(capture, status="ok", latency_ms=…)      # then break
except ProviderError as exc:
    rt.finish_debug(capture, status="error", error=exc.message, latency_ms=…)
    # retry / compaction-retry as before → the next attempt gets its own capture
except asyncio.CancelledError:
    rt.finish_debug(capture, status="cancelled", error="cancelled", …)
    raise
```

So a turn that retried after a 429 produces two entries (`attempt` 1 and 2, the first with
status `error`); a context-length error followed by automatic compaction produces the 4xx
entry, the `compaction` aux entry, and the next `main` attempt with the compacted history.

Auxiliary call sites — each creates and finishes its own capture:

| Purpose | Location | Trigger |
| --- | --- | --- |
| `title` | `Runtime._generate_title` | first message of an auto-titled task; one capture is reused across the optional retry, so the entry shows the final attempt (`max_tokens` 512, retry 1 536 on truncated reasoning-only replies; refusal-like titles are discarded and the first-message fallback is used) |
| `compaction` | `agent/compact.py` (`compact_task`) | automatic threshold compaction, manual Compact, context-length retry |
| `reflection` | `agent/learning.py` (`run_reflection`) | learning trigger / Learn now |

If a task is deleted while a capture is pending, `finish_debug` drops it (`db.get_task` is
None); `Database.delete_task` removes the task's `debug_log` rows.

## 4. Persistence

```sql
CREATE TABLE IF NOT EXISTS debug_log (
  id TEXT PRIMARY KEY,              -- dbg_…
  task_id TEXT NOT NULL,
  created_at REAL NOT NULL,
  purpose TEXT NOT NULL DEFAULT 'main',
  provider_id TEXT NOT NULL DEFAULT '',
  model TEXT NOT NULL DEFAULT '',
  attempt INTEGER NOT NULL DEFAULT 1,
  latency_ms INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'ok',   -- ok | error | cancelled
  request TEXT NOT NULL DEFAULT '',    -- JSON text of capture["request"]
  response TEXT NOT NULL DEFAULT '',   -- JSON text of capture["response"]
  request_chars INTEGER NOT NULL DEFAULT 0,   -- stored text lengths
  response_chars INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_debug_log_task ON debug_log(task_id, created_at);
```

`Database.add_debug_entry(...)` inserts and then deletes rows beyond
`ORDER BY created_at DESC, rowid DESC OFFSET max_entries` for that task.
`list_debug_entries(task_id)` selects metadata + char counts only (no payloads);
`get_debug_entry(task_id, id)` parses `request`/`response` JSON back;
`clear_debug_entries(task_id)` returns the deleted count. Captures are stored already-capped
strings (not re-serialised), so a truncated payload keeps its `…[truncated …]` marker verbatim.

## 5. Events & API

| Kind | Name | Payload |
| --- | --- | --- |
| WS event (ephemeral) | `debug.recorded` | `{entry: <metadata + char counts>}` — the GUI bumps `debugVersion` |
| WS event (ephemeral) | `debug.cleared` | `{task_id}` |
| REST | `GET /api/tasks/{tid}/debug` | `{enabled: bool, entries: [metadata…]}` (oldest → newest) |
| REST | `GET /api/tasks/{tid}/debug/{entry_id}` | `{entry: {…metadata, task_id, request: {…}\|null, response: {…}\|null}}` (404 when unknown) |
| REST | `DELETE /api/tasks/{tid}/debug` | `{ok: true, cleared: n}` (emits `debug.cleared`) |

Payloads are deliberately **not** pushed over the WebSocket — only the small metadata entry
is; the GUI fetches the full capture on selection. `GET /api/tasks/{tid}` is unchanged.

## 6. Frontend

- `lib/types.ts`: `DebugSettings`, `DebugEntryMeta`, `DebugEntry`; `TabId` gains `'debug'`;
  `SettingsData.debug`.
- `lib/api.ts`: `debugEntries`, `debugEntry`, `clearDebug`.
- `lib/store.ts`: `debugVersion` counter bumped by `debug.recorded` / `debug.cleared`.
- `tabs/TaskView.tsx`: the **Debug** tab button (`data-testid="tab-debug"`) exists only while
  `settings.debug.enabled` — in regular tasks next to the other tabs, and in **quick chats**
  as one of two tabs (Chat · Debug; quick chats have no tab bar while capture is off). The
  effective-tab `effTab` falls back to Chat when the tab was open while capture got disabled.
- `tabs/DebugTab.tsx`: two panes — capture list (reloads on mount, on `debugVersion` changes
  and via *Refresh*) and detail. Detail offers three views over the selected capture:
  **Request** (`entry.request`), **Response** (`entry.response` without `raw_events`) and
  **Stream events** (`entry.response.raw_events`, numbered `── event N ──`). JSON is displayed
  with `JSON.stringify(…, null, 2)` in a wrapping monospace `<pre>` (long system prompts wrap
  instead of scrolling sideways) and syntax-highlighted by a tiny JSON tokenizer (`dbg-tok-*
  key|string|number|bool|null|punct` spans; event headers stay plain). *Copy view* puts the
  shown text on the clipboard; *Clear* deletes the task's captures. When capture is off a
  banner explains that existing captures stay visible.
- `pages/SettingsPage.tsx`: `DebugSection` card (`debug-enabled` switch, `debug-max-entries`,
  `debug-max-chars` in KB) saved through the normal settings patch.

## 7. Prompt-cache diagnostics (what the Debug tab tells you)

The cache numbers everywhere in the GUI come from one place: the provider's `usage` object.

- `normalize_openai_usage` (`providers/base.py`) maps `prompt_tokens` / `completion_tokens`,
  and reads cached tokens from `prompt_tokens_details.cached_tokens`,
  `prompt_cache_hit_tokens` (DeepSeek) or `cache_read_input_tokens`, capped at the prompt
  size; reasoning tokens from `completion_tokens_details.reasoning_tokens`.
- `AnthropicClient` sums `input_tokens + cache_read_input_tokens +
  cache_creation_input_tokens` and stores `cache_read_input_tokens` as `cached_tokens`.
- `Runtime.record_usage` adds them to the task totals (`tokens_in`, `tokens_cached`), stores
  the last turn's usage (`last_usage.cache_rate = cached / input`) and emits `usage.updated`.
  The status bar shows `tokens_cached / tokens_in` (session) and the last turn in the tooltip.

Measured behaviour on a DeepSeek-style gateway (CommandCode, `deepseek/deepseek-v4.1-flash`)
that explains typical results:

| Prompt size | `cached_tokens` on repeat |
| --- | --- |
| ~70 tokens (old quick chat, no tools) | 0 — below the provider's cache threshold |
| 640 tokens | 512 from the second identical request |
| ~600 tokens (quick chat now that it carries the two web tool schemas) | 0, 0, 0, 0, **640, 768** on turns 6–7 → starts hitting once the history grows past ~780 tokens |
| ~2 300 tokens (regular task, full epoch prompt + 9 tools) | 2 176 on turn 2 (≈95 %) |
| ~2 600–2 800 tokens (real task over the runtime loop) | 2 560 per turn (92–95 %) |

So a 0 % reading is usually **provider-side**: prompts below the cache threshold are never
cached, some providers don't report cached tokens at all, and gateways may cache only some
prefix blocks. Salfa's contribution is keeping the prefix stable:

- the system prompt and tool list are frozen per epoch and rebuilt only by `build_epoch(bump=True)`
  (model switch, workflow/skills toggle, API reload-context, workflow binding, workspace
  folder change, memory refresh `new_epoch`, compaction header);
- history is append-only; per-message extras are appended at the tail;
- **reasoning effort and approval mode changes do not bump the epoch** — `update_task` only
  sets `reasoning_effort`/`approval_mode` columns, and `build_chat_request` reads them per
  request. The system prompt and `tools` stay byte-identical, so the cache keeps working
  (verified: effort can be switched between turns and the next turn still reports the cached
  prefix);
- toggling `web.enabled` changes the tool list — existing tasks pick it up after Reload
  context, and the tools hash changes (a cold cache), as documented in 05.

Use the Debug tab to confirm: compare the *Request* view of two consecutive `main` captures —
same `messages[0]` (system) and same `tools` array, and the earlier capture's messages are a
prefix of the later one. If not, something rebuilt the epoch (or compaction ran); the
Response view then shows exactly what the provider reported as `cached_tokens`.

## 8. Tests & extending

- `backend/tests/test_batch3.py`: `test_debug_capture_records_request_and_response`,
  `..._shows_injected_context_and_tool_roundtrips`, `..._disabled_records_nothing`,
  `..._records_provider_errors` (redaction + error message), `..._pruning_and_api_endpoints`
  (max_entries, GET/GET-one/404/DELETE, task deletion), `..._setting_toggles_via_settings_api`,
  `test_openai_client_capture_redacts_auth_and_records_raw_events`.
- `e2e/tests/app.spec.ts`: “debug tab: captures requests (system prompt, history) and
  responses when enabled”.
- New provider client: accept `capture: dict | None = None` on `stream_chat`/`complete`, call
  `capture_request(...)` once with the exact wire body and headers, collect raw events while
  parsing, then `capture_response(...)` on success and on every error path. `complete()` should
  forward `capture` to `stream_chat` when it wraps it.

## 9. Security notes

- Secrets never reach `debug_log`: header values are redacted by name before capture; API keys
  live only in provider headers/providers/`.env`.
- Captures can contain project file contents (tool results) and user messages — treat
  `state.db` as sensitive as the conversations themselves; captures are capped and pruned, and
  `DELETE /api/tasks/{tid}/debug` removes them on demand.
- Debug capture is off by default; cost is one extra dict per call plus one SQLite insert.

See also: [05 Tools](05-tools.md) · [03 Prompt & context](03-prompt-and-context.md) ·
[09 Server/API](09-server-api-realtime.md) · [10 Frontend](10-frontend.md) ·
[11 Persistence](11-persistence.md)
