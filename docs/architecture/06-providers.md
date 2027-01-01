# 6. Providers & models

Everything that talks to an LLM lives under `providers/`. The rest of the backend only knows
two abstractions: **`ChatRequest`** (what to send) and the **client protocol** (how to stream
it back).

Files: `providers/base.py` (types, usage, errors, cost), `providers/openai_compat.py`,
`providers/responses.py` (OpenAI Responses API client), `providers/anthropic.py`,
`providers/copilot.py`, `providers/mock.py`,
`providers/registry.py` (choosing a client, model specs, discovery, test), `auxiliary.py`
(auxiliary routing), `presets.py` (provider presets + heuristics), `config.py`
(`ProviderSettings`, `ModelSpec`).

```mermaid
flowchart LR
    A["task/agent model spec"] --> B["registry.py<br/>resolve provider + model"]
    B --> C{"provider type"}
    C --> D["openai_compat.py<br/>SSE, reasoning dialects"]
    C --> E["anthropic.py<br/>Messages API"]
    C --> F["copilot.py<br/>token exchange + endpoint routing"]
    F -.-> D
    F -.-> R["responses.py<br/>OpenAI Responses SSE"]
    F -.-> E
    C --> G["mock.py<br/>deterministic tests"]
    D --> H["normalise usage<br/>input · cached · output · reasoning"]
    E --> H
    F --> H
    G --> H
    H --> I["ProviderError classification<br/>retryable · context_length · rate_limit"]
    H --> J["cost: provider-reported → model pricing<br/>→ models.dev catalog"]
```

## 1. Core types (`providers/base.py`)

```python
@dataclass
class ChatRequest:
    system: str
    messages: list[dict]          # [{role: user|assistant|tool, content, tool_calls?, reasoning?, tool_call_id?, tool_name?}]
                                  # user content is str, or a multimodal list [{type:"text",text}, {type:"image_url",image_url:{url}}]
    tools: list[dict] = []        # OpenAI-style function schemas
    effort: str | None = None     # off | low | medium | high | max  (None = provider default)
    max_tokens: int | None = None
    temperature: float | None = None
    purpose: str = "main"         # main | title | compaction | reflection | skill_assist …
```

**Client protocol** — every client implements:

```python
async def stream_chat(model: dict, req: ChatRequest) -> AsyncIterator[dict]:
    # yields {"type": "text", "text": str}
    #        {"type": "reasoning", "text": str}
    #        {"type": "tool_call_delta", "index": int, "arguments_delta": str, ...}   (optional)
    # and finally exactly one
    #        {"type": "done", "finish_reason": str, "usage": Usage, "tool_calls": [{id, name, arguments}]}

async def complete(model: dict, req: ChatRequest) -> dict:
    # default (BaseClient): drain stream_chat → {"text", "reasoning", "tool_calls", "usage", "finish_reason"}
```

`Usage = {"input_tokens", "cached_tokens", "output_tokens", "reasoning_tokens"}` plus optional
`cost_usd` when the provider reports one; `empty_usage()` is the zero dict. Helpers:
`normalize_openai_usage(raw)` (keeps gateway costs via `reported_cost_usd`: `cost`,
`total_cost`, `cost_usd`, `total_price`, `cost_details.upstream_inference_cost`),
`extract_copilot_cost(chunk)` / `copilot_cost_usd(nano_aiu)` (Copilot's top-level
`copilot_usage.total_nano_aiu`, 1e11 nano AIU = $1), `compute_cost(model, usage)`
(`pricing.input_per_m`, `pricing.cached_input_per_m` (defaults to input), `pricing.output_per_m`
→ USD), `extract_error_message(body)` and `classify_http_error(status, body, provider_name)`.
Per-model pricing for CommandCode / Copilot when the model has no `pricing` in config.yaml
comes from `salfa/pricing.py` (`PricingCatalog` over models.dev, cached in
`<home>/cache/models_dev.json`, 24 h TTL) — see
[04 §Usage accounting](04-tokens-and-compaction.md#usage-accounting).

Every client also provides `complete(model, req)` — a thin wrapper that drains `stream_chat`
and returns `{text, reasoning, tool_calls, usage, finish_reason}` — used by auxiliary calls
(title, compaction, reflection), the provider **Test** button and a few tools.

### Error classification

`ProviderError(message, code, retryable, status, detail)` — the only exception type provider
code raises. `classify_http_error` maps:

| Condition | code | retryable | User-facing message |
| --- | --- | --- | --- |
| body mentions context length / too many tokens / `context_length_exceeded` / “prompt is too long” … | `context_length` | no | “The conversation is larger than this model's context window. Compact the context and try again.” → `_step_once` compacts and retries |
| 401 / 403 | `auth` | no | “Authentication failed for X. Check the API key…” |
| 402 | `billing` | no | “X reports insufficient balance/billing for this key.” |
| 404 | `not_found` | no | “Not found on X: check the model id and base URL.” |
| 429 | `rate_limit` | **yes** | “X rate-limited the request. Retrying shortly…” |
| ≥ 500 | `server` | **yes** | “X had a server error (N).” |
| 400 | `bad_request` | no | “X rejected the request: <detail>” |
| other | `http` | status ≥ 500 | generic |
| network/timeout (httpx) | `network` / `timeout` | yes | connection error text |

`_step_once` retries retryable errors up to 3 attempts with backoff `min(8, 1.5·attempt)`
seconds, only while nothing has been streamed yet.

## 2. `ProviderSettings` and model specs

`config.yaml`:

```yaml
providers:
  commandcode:
    name: CommandCode
    type: openai                  # openai | anthropic | copilot | mock
    base_url: https://api.commandcode.ai/v1
    api_key: ${SALFA_COMMANDCODE_API_KEY}     # written by SettingsManager into .env
    enabled: true
    max_tokens_param: max_tokens  # or max_completion_tokens for some gateways
    extra_body: {}                # merged into every request body
    models:
      - id: deepseek/deepseek-v4.1-flash
        label: DeepSeek V4.1 Flash
        context_window: 1000000
        max_tokens: 8192
        reasoning_mode: deepseek  # none | deepseek | openai | auto
        pricing: {input_per_m: 0, cached_input_per_m: 0, output_per_m: 0}
        enabled: true
```

- `ProviderSettings` (Pydantic) holds `id`, `name`, `type`, `base_url`, `api_key` (never
  serialised: settings JSON exposes `api_key_set` instead), `models: list[ModelSpec]`,
  `max_tokens_param`, `extra_body`, `enabled`. `SettingsManager` stores the actual key in
  `<home>/.env` as `SALFA_<ID>_API_KEY` and keeps `${SALFA_<ID>_API_KEY}` in `config.yaml`;
  a literal `${VAR}` entered by the user stays a literal reference; `api_key = "__clear__"`
  deletes the stored key (used by Copilot Disconnect).
- `ProviderSettings.model(id)` returns the model spec dict or `None`; `resolve_model(cfg, id)`
  in the registry falls back to a synthetic spec `{id, context_window: 128000, max_tokens:
  8192, reasoning_mode: infer_reasoning(cfg.type, id)}` for models typed by hand.
- `reasoning_mode` drives the wire dialect (see below). `discover_models` infers it
  (`infer_reasoning`: names containing reasoner/r1/thinking/o1/o3/o4 → openai/deepseek-ish;
  default none) and fills limits via `default_model_limits` + context windows reported by the
  provider's `/models` response when present.

## 3. OpenAI-compatible client (`openai_compat.py`)

Used for `type: openai` — DeepSeek, CommandCode, OpenRouter, OpenAI, Gemini (OpenAI-compatible
endpoint), Ollama, LM Studio and almost every gateway. Also the engine behind Copilot.

**Request** (`build_body(cfg, model, req)`):

```json
{
  "model": "<model id>",
  "messages": [...],            // via to_wire_messages(req, reasoning_passthrough)
  "stream": true,
  "stream_options": {"include_usage": true},
  "tools": [...],               // only when req.tools is non-empty
  "max_tokens": 8192,           // cfg.max_tokens_param; req.max_tokens > model.max_tokens
  "temperature": 0.x,           // only when reasoning_mode == "none"
  "...": "extra_body merged",   // then reasoning_effort / _extra thinking fields
}
```

- **`to_wire_messages`**: prepends `{"role": "system", "content": system}`; user messages as
  `{role, content}` (a multimodal list is passed through as `text` + `image_url` parts with
  data URLs); assistant messages as `{role, content, tool_calls?, reasoning_content?}`
  — `reasoning_content` is echoed (when the mode is `deepseek` **and** tools are present) as
  DeepSeek requires, clipped by `clip_reasoning_for_replay` to a deterministic head+tail window
  of at most 1,600 characters (`" "` if the stored text is empty) so replayed chain-of-thought
  does not grow quadratically across long tool loops; tool messages as `{role: "tool", tool_call_id, content}`; assistant
  messages with empty content/tool_calls/reasoning are skipped. Field order is fixed →
  byte-stable prefix.
- **`effort_for(mode, effort)`** → wire fields:

  | `reasoning_mode` | `off` | `low` | `medium` | `high` | `max` |
  | --- | --- | --- | --- | --- | --- |
  | `deepseek` | `_extra.thinking = {type: "disabled"}` | `reasoning_effort: "low"` | `"high"` | `"high"` | `"max"` |
  | `openai` / `auto` | – | `"low"` | `"medium"` | `"high"` | `"high"` |
  | `none` | – | – | – | – | – |

  `_extra` is merged into `extra_body` (`extra.update(extra_merge)`).
- **Streaming** (`stream_chat`): `POST {base_url}/chat/completions` with `Authorization: Bearer
  <key>`, `Accept: text/event-stream`; iterates `resp.aiter_lines()`:
  - `data: [DONE]` ends the stream; other non-`data:` lines ignored;
  - each JSON chunk: `choices[0].delta.content` → `{"type":"text"}`;
    `delta.reasoning_content` (or `delta.reasoning`) → `{"type":"reasoning"}`;
    `delta.tool_calls[]` accumulated by `index` (`id`, `function.name`, `function.arguments`
    fragments) and optionally yielded as `tool_call_delta`; `choices[0].finish_reason` saved;
    `chunk.usage` normalised with `normalize_openai_usage` (prompt_tokens, cached tokens,
    completion tokens, reasoning tokens);
  - at the end yields one `done` event with `finish_reason` (default `tool_calls` if calls else
    `stop`), `usage` (or zeros), and assembled `tool_calls: [{id, name, arguments}]`.
  - Non-2xx → `classify_http_error(status, body, cfg.name)`; httpx timeout/transport errors →
    retryable `ProviderError`.
- `complete()` drains the same stream into one result dict (used by aux calls, discovery tests
  and the provider **Test** button).

## 4. Anthropic client (`anthropic.py`)

`type: anthropic` (`https://api.anthropic.com`, or a proxy base URL; the endpoint is
`{base}/v1/messages`, tolerating a base that already ends in `/v1` or `/v1/messages`):

- **Request** (`build_body`): headers `x-api-key`, `anthropic-version: 2023-06-01`,
  `content-type: application/json`. Body: `model`, `max_tokens` (required; `req.max_tokens` or
  `min(model.max_tokens or 8192, 32000)`), `stream: true`, `system` as a list of text blocks
  (the block carries `cache_control: {type: "ephemeral"}`), `tools` mapped from the OpenAI
  function schemas to `{name, description, input_schema}` with `cache_control` on the last
  tool, `temperature` when set, and `messages`. No OpenAI-style `reasoning_effort`/`thinking`
  fields are sent; reasoning blocks in the response are still surfaced as reasoning events
  (see below).
- **Message conversion** (`to_anthropic_messages`): user messages become text blocks; a
  multimodal user content list maps `text` parts to text blocks and `image_url` data URLs to
  `{type:"image", source:{type:"base64", media_type, data}}` (http(s) image URLs become
  `source:{type:"url", url}`);
  assistant messages become text + `tool_use` blocks (input parsed from the JSON arguments);
  tool results become `tool_result` blocks inside a **user** message (`tool_use_id`); adjacent
  same-role messages are merged (the API requires alternation); the last content block gets
  `cache_control: {"type": "ephemeral"}` so Anthropic's prompt caching applies to the
  conversation prefix too.
- **Streaming** (`stream_chat`): parses Anthropic SSE —
  `message_start` (input tokens, `cache_read_input_tokens`), `content_block_start`
  (`text` / `tool_use` / `thinking`), `content_block_delta` (`text_delta` → `text`;
  `thinking_delta` → `reasoning`; `input_json_delta` → accumulated tool arguments),
  `content_block_stop`, `message_delta` (stop_reason mapped: `tool_use`→`tool_calls`,
  `max_tokens`→`length`, `end_turn`/`stop_sequence`→`stop`, + output tokens) →
  one `done` event with normalised usage and `tool_calls`.

## 5. GitHub Copilot (`copilot.py`)

Auth flow (RFC 8628 device flow against GitHub, using the public Copilot OAuth client id):

```
POST https://github.com/login/device/code   {client_id, scope: "read:user"}
  → {device_code, user_code, verification_uri, expires_in, interval}
POST https://github.com/login/oauth/access_token  {client_id, device_code, grant_type}
  → {access_token: "ghu_…"} | {error: authorization_pending | slow_down | expired_token | access_denied}
POST https://api.github.com/copilot_internal/v2/token   Authorization: token ghu_…
  → {token: "<short-lived copilot token>", expires_at, endpoints: {api: "https://api.githubcopilot.com"}}
GET  {copilot api}/models   Authorization: Bearer <copilot token> + Copilot headers → model list
```

- `start_device_flow()` → `{device_code, user_code, verification_uri, expires_in, interval}`;
  `poll_device_flow(device_code)` → `{status: "ok", access_token}` or
  `{status: "pending"|"slow_down"|"expired"|"denied"|"error", message}`;
  `copilot_user(gh_token)` → GitHub login for display (cached per token; `clear_token_cache()`
  drops both token and user caches).
- `fetch_copilot_token(gh_token, force=False)` caches `{token, expires_at, base_url}` in a
  module-level dict with a 60 s safety margin. The token exchange uses
  `COPILOT_AUTH_HEADERS` (the VS Code editor identity that has always worked against
  `api.github.com/copilot_internal/v2/token`).
- **API identities:** inference and `/models` use `COPILOT_PROFILES["cli"]` first
  (`Copilot-Integration-Id: copilot-developer-cli`, `Editor-Version: copilot/1.0.70`,
  `Openai-Intent: conversation-agent`, `X-GitHub-Api-Version: 2026-08-01`) which receives the
  full subscription model catalog and full long-context limits. `COPILOT_PROFILES["vscode"]`
  (`vscode-chat`) is the fallback for accounts where the CLI identity is rejected.
  `api_headers(profile, extra)` merges provider `extra_headers` on top.
- **Model catalog + routes (`copilot_models`, `_parse_models`):** `GET {api}/models` with
  `X-GitHub-Api-Version: 2026-08-01`; tries the CLI profile and falls back to VS Code on
  rejection/empty. Models with `policy.state == "disabled"`, non-chat capabilities, or only
  unsupported endpoints (e.g. `/embeddings`) are dropped. Each surviving entry keeps
  `{id, api, context_window?, max_tokens?, reasoning?}` where `api` is chosen from
  `supported_endpoints` in priority order `/v1/messages` → `/responses` →
  `/chat/completions` (`route_for_endpoints`). `route_for_model` reads the stored `api` field;
  legacy model specs without it were always chat-capable and default to `chat`.
- **`CopilotClient` routing:** on each call it gets the exchanged token and builds the
  route-specific client:
  - `chat` → `OpenAICompatClient` via `copilot_config(cfg, token, base_url, profile=…)`;
  - `responses` → `ResponsesClient` (`providers/responses.py`, base URL = API root) with
    `store: false`, `instructions` for the system prompt, flat Responses `tools`, input
    items (`input_text` / `output_text` / `function_call` / `function_call_output`), and
    `reasoning: {effort, summary}` from `ChatRequest.effort`; it maps
    `response.output_text.delta`, `response.reasoning_summary_text.delta` /
    `response.reasoning_text.delta`, `response.function_call_arguments.delta`,
    `response.output_item.done` and `response.completed` (usage incl. cached/reasoning tokens
    and Copilot cost) to Salfa's text/reasoning/tool_call_delta/done events;
  - `messages` → `AnthropicClient` subclass with base URL `{api}/v1`, using
    `Authorization: Bearer <copilot token>` + Copilot headers instead of `x-api-key`.
  It retries once with a refreshed token on auth errors (before any event streamed), retries
  legacy GPT-5+-like specs on `responses` if chat rejects them, and falls back from the CLI to
  the VS Code identity on retryable HTTP errors.
- REST: `POST /api/providers/copilot/device`, `POST /api/providers/copilot/poll`
  (`{device_code, provider_id}`), `GET /api/providers/copilot/status?provider_id=`,
  `POST /api/providers/copilot/disconnect` (clears the key with `api_key: "__clear__"`). The
  provider key stored in `.env` is the GitHub token (`ghu_…`). The GUI's **Connect GitHub
  account** button works on a new unsaved draft: it auto-saves the provider, runs the flow,
  updates the panel from the poll response, then auto-discovers and imports the model catalog.
- Tests inject `transport=httpx.MockTransport(...)` into the flow functions or set
  `copilot._transport_override` so `copilot_models()` in the registry never hits GitHub;
  `test_features_batch2.py` covers chat / responses / messages routing, model parsing and the
  VS Code identity fallback.

## 6. Mock provider (`mock.py`)

`type: mock` — deterministic, no network, used by every test and the e2e suite. Directives are
matched on the last user message (or the system prompt for the two markers):

| Directive | Behaviour |
| --- | --- |
| `mock:edit <path> <content>` | `write_file` tool call (`\n` escapes become newlines; a trailing newline is added) |
| `mock:shell <command>` | `shell` tool call |
| `mock:ask <question>` | `ask_user` tool call |
| `mock:memory <text>` | `memory` tool call adding `<text>` to `memory` |
| `mock:wfplan <goal> :: <step> \| <step>` | `workflow_plan` tool call (the appended `<workflow-status>` is stripped first) |
| `mock:wfupdate <step_id> <status> [note]` / `mock:wfupdate {json}` | `workflow_update` tool call |
| `mock:wfadd <after\|-> :: <step> \| <step>` | `workflow_update` with `add_steps` (+ `insert_after`) |
| `mock:show <path>` | final answer text `Here is the image.\nMEDIA:<path>` (inline screenshot tests) |
| `mock:slow <seconds> <text>` / `mock:slow <seconds> mock:reason <text>` | streams `<text>` in 4-char chunks spread over `<seconds>` (steer/queue/stream tests); with `mock:reason` first streams slow reasoning (40 % of the time) then the text (60 %) |
| `mock:burst [mock:reason] <text>` | one single `text` delta after 0.15 s (smooth reveal/finish tests); `mock:reason` also emits reasoning |
| `mock:inline <thinking> | <answer>` | streams `<think>…</think><answer>` in 7-char chunks through the content channel (tests `ThinkSplitter`) |
| `mock:reason` anywhere in the message | adds the reasoning text “Thinking about the request.” streamed in small chunks |
| `[reflection]` in the system prompt | returns a fixed reflection JSON (learning tests) |
| `[skill-creator]` in the system prompt | returns a fixed draft inside a fence tagged `skill` (skill assistant tests) |

Fallbacks: after a `tool` result → `Done — <tool>: <preview>`; `purpose="title"` → `Mock: …`;
otherwise `Mock reply: <last user text ≤ 500 chars>`. Usage is estimated from the text lengths.
There are no commands for read_file or errors — tests that need those use a fake transport.

## 7. Registry (`providers/registry.py`)

- **Responses wire**: `responses._convert_input` maps multimodal user content to
  `input_text` + `input_image` (`image_url` = the data URL or URL) parts; tools are flat
  function definitions.
- `get_client(cfg)` → `CopilotClient` (type `copilot`), `AnthropicClient` (`anthropic`),
  `MockClient` (`mock`), else `OpenAICompatClient`.
- `fetch_models(cfg)` → list of model ids: OpenAI-style `GET {base}/models` (Bearer key);
  Anthropic `GET {base}/v1/models` (`x-api-key`); Copilot `copilot_models(key)`; mock returns
  its fixed list. Errors surface as `ProviderError` with a helpful message (e.g. Copilot without
  a connected GitHub account).
- `discover_models(cfg, existing=None)` → candidate list
  `[{id, context_window, max_tokens, reasoning, api?, known}]`:
  calls `fetch_models`, reads reported context windows/limits (Copilot's `capabilities.limits`
  and `supported_endpoints` → `api` route; generic `/models` payload fields like
  `context_length`, `context_window`, `top_provider.context_length` when present),
  applies `default_model_limits(model_id)` heuristics, `infer_reasoning`, and marks models
  already in `existing`. The `api` route is persisted on `ModelSpec.api` in `config.yaml` and
  copied into the runtime model dict. The API endpoint `POST /api/providers/discover` accepts
  a draft or saved provider config, fills the Copilot base URL default, and returns the list.
- `test_provider(cfg, model_id=None)` → performs a tiny `complete()` (“Reply with OK”,
  max_tokens 5) and returns `{ok, error?}` — backing **Test** in the provider editor.
- Resolution of the task's model happens in `Runtime.create_task` and `Runtime.set_task_model`
  (see [02](02-agent-core.md)); the auxiliary routing is in `auxiliary.py`:

```python
resolve_aux(settings, purpose, task):
    if auxiliary.<purpose> disabled → None
    if auxiliary.<purpose>.provider and .model are set and exist → that target
    elif task has provider_id/model → the task's own model, effort = aux.reasoning_effort or task.reasoning_effort
    else → None            # aux_complete raises ProviderError(code="no_model")

aux_complete(settings, purpose, task, system, user_text, max_tokens):
    target = resolve_aux(...)
    client = get_client(target.provider)
    req = ChatRequest(system, [user user_text], tools=[], effort=target.effort,
                      max_tokens=max_tokens or min(model.max_tokens or 4096, 8192), purpose=purpose)
    out = await client.complete(target.model, req); out += {provider_id, model_id}

aux_complete_vision(settings, task, image_data_url, question, system=""):
    same routing for purpose="vision"; user content is a multimodal list
    [{type:"text", text:question}, {type:"image_url", image_url:{url:data_url}}]; default effort "low"
```

Callers: title generation (`max_tokens=40`), compaction (`summary_max_tokens`), reflection
(`2500`).

### Outbound TLS trust (`salfa/tls.py`)

`httpx` defaults to certifi's fixed public-CA bundle, which ignores corporate root CAs
installed in the OS store on work machines → `[SSL: CERTIFICATE_VERIFY_FAILED] certificate
verify failed: unable to get local issuer certificate (_ssl.c:1006)`. Every Salfa httpx client
now passes `verify=httpx_verify()` (providers, `fetch_models`, Copilot device flow, update
checks/downloads, web extraction/SearXNG, pricing refresh, CLI bridge):

1. `SALFA_INSECURE_TLS=1` → `CERT_NONE` context (logs a warning).
2. `SALFA_CA_BUNDLE` / `SSL_CERT_FILE` / `REQUESTS_CA_BUNDLE` → stdlib
   `ssl.create_default_context()` plus `load_verify_locations(cafile=…)`.
3. Otherwise `truststore.SSLContext(PROTOCOL_TLS_CLIENT)` → OS trust store (Windows CryptoAPI,
   macOS Keychain, Linux system OpenSSL), cached per environment config; `True`
   (httpx/certifi) only if `truststore` cannot be imported.

`ssl_hint(exc)` walks the exception chain for `SSLCertVerificationError` / issuer errors and
appends corporate-proxy guidance to `ProviderError` messages. `packaging/salfa.spec` explicitly
lists truststore's conditional OS backend modules (`_windows`, `_macos`, `_openssl`) so the
frozen binaries include them. `tests/test_tls.py` covers the default OS-store context, env
precedence/caching, a real private-CA HTTPS handshake (openssl + local server), the provider
SSL hint, and an AST guard requiring `verify=` on every `httpx.*` call.

## 8. Presets (`presets.py`)

`PRESETS`: CommandCode, OpenRouter, OpenAI, Anthropic, Gemini, GitHub Copilot
(`type: copilot`, base `https://api.githubcopilot.com`), Ollama (`http://localhost:11434/v1`),
LM Studio (`http://localhost:1234/v1`) and Custom (`base_url: ""`), each with
`{id, name, type, base_url, api_key_env, description, docs, extra_headers?, extra_body?,
max_tokens_param?, models: [{id, context_window, max_tokens, reasoning, pricing?}]}`. The
standalone **DeepSeek endpoint preset was removed**; DeepSeek models remain available through
CommandCode or a Custom OpenAI-compatible provider. `/api/meta` ships `PRESETS` verbatim; the
ProvidersSettings preset flow prefills the draft form — **including `extra_headers` /
`extra_body`** as JSON textareas (mirrored in `lib/types.ts: Preset`).

**CommandCode zero data retention (ZDR).** The `commandcode` preset carries
`extra_headers: {"x-cmd-zdr": "1"}`. That header is CommandCode's Provider API switch for ZDR:
requests route only to upstreams that retain nothing (no prompt/completion storage, no
training); if the model has no ZDR-capable upstream the request fails with
`422 cmd_zdr_no_providers` rather than falling back. Existing configs receive the header
once through a **one-shot config migration**: `Settings.migrations: list[str]` records applied
ids; `SettingsManager.load()` calls `_migrate()`, which for
`is_commandcode_provider(provider_id, base_url)` (id `commandcode` or host
`*.commandcode.ai`) and no existing `x-cmd-zdr` key (case-insensitive) sets the header, appends
`"commandcode-zdr"` to `migrations` and persists `config.yaml`. A header the user already
configured is left untouched, and removing the header later is respected because the
migration never runs again. Clients already merge `ProviderConfig.extra_headers` into every
request (`OpenAICompatClient._headers`, Anthropic, Copilot), so nothing else changes;
`capture_request` records the header in the Debug tab.

## 9. Adding a provider type (checklist)

1. `providers/<name>.py`: implement a client with `stream_chat` (and optionally `complete`),
   yielding the standard events; raise only `ProviderError` (use `classify_http_error`).
2. `config.py`: extend the `ProviderSettings.type` Literal and any extra fields.
3. `providers/registry.py`: branch in `get_client`, `fetch_models`/`discover_models` if it has
   a model list, and `_copilot_model_list`-style helpers if auth differs.
4. `providers/base.py`: add handling in `effort_for`/body building only if your dialect needs
   it — prefer a dedicated client over branching the OpenAI one.
5. `presets.py`: optional preset.
6. GUI: `ProvidersSettings.tsx` type select & auth panel (the `copilot` type shows the
   connect button — copy that pattern for new auth flows).
7. Tests: `backend/tests/test_providers.py` with `httpx.MockTransport` or a tiny fake
   SSE server; keep it offline.

Next: [Memory, skills & learning →](07-memory-skills-learning.md)
