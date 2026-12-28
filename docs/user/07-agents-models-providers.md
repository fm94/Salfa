# 7. Agents, providers & models

## Agents

An **agent** is a reusable persona/configuration for tasks. The default agent exists from the
start; create more on the **Agents** page (New agent / edit / delete). Fields:

| Field | What it does |
| --- | --- |
| **Name** | Shown in the sidebar task header and in the prompt (“Agent profile”). |
| **Description** | One line about the agent's purpose. |
| **Soul / instructions** | Markdown text injected as the agent's profile — its role, style, rules (“you are a careful reviewer; never touch migrations; always run tests”). |
| **Provider / Model** (optional) | Default model for this agent's tasks (`inherit` = the global default model). A task can override it in the header model picker. |
| **Reasoning effort** (optional) | Default reasoning effort for the agent's tasks (off / low / high / max; `provider default` lets the provider decide). Any task can override it at any time from the **effort chip** in the task header — see [Tasks & chat](02-tasks-and-chat.md). |
| **Approval mode** (optional) | Default approval mode for its tasks; a task can change it. |
| **Tools** | Which of the built-in tools are offered: `shell`, `read_file`, `write_file`, `edit_file`, `grep`, `glob`, `ask_user`, `memory`, `skill_view`, `web_search`, `web_extract`. The selector starts on **All**; click *All* off to choose specific tools (nothing selected = no tools). `web_search`/`web_extract` are also gated by Settings → Web access. |
| **MCP servers** | Which configured MCP servers this agent may call through the CLI bridge — **All** by default; click *All* off to allow only specific servers. |
| **Custom tools** | Which custom YAML tools the agent may call — **All** by default, or a specific selection. |
| **Skills** | Which skills are exposed in the agent's skill index / `skill_view` — **All** by default, or a specific selection. |
| **Memory** | Whether the memory snapshot is injected for this agent. |

Agents are stored as Markdown files in `<home>/agents/`. The agent's profile, tool
restrictions, model defaults and memory switch are all read into the **prompt epoch** when a
task starts, which is why changing an agent affects new tasks (and existing tasks after
*Reload context*).

> The model actually used by a task: task override (header model picker) → agent default →
> Settings → Models & auxiliary → *Default model*. If nothing is configured, the agent shows
> an error asking you to add a provider.

## Providers

**Settings → Providers** lists your provider endpoints. Each provider has:

| Field | Meaning |
| --- | --- |
| Name | Label shown in pickers. |
| Type | `openai` (OpenAI-compatible Chat Completions; the default for almost every gateway), `anthropic` (Messages API), `copilot` (GitHub Copilot, sign-in instead of a key), `mock` (local test provider). |
| Base URL | API endpoint root, e.g. `https://api.commandcode.ai/v1`, `https://api.deepseek.com`, `https://openrouter.ai/api/v1`, `http://localhost:11434/v1`. Filled by presets. |
| API key | Stored in `~/.salfa/.env` as `SALFA_<ID>_API_KEY`; the GUI never shows it again (it only shows “set”). You may type `${ENV_VAR}` to reference an environment variable instead of a literal key. |
| Max tokens param | Usually `max_tokens`; some gateways expect `max_completion_tokens`. |
| Extra headers (JSON) | Headers sent with every request — e.g. CommandCode's `x-cmd-zdr: 1` (zero data retention). Prefilled by presets. |
| Extra body (JSON) | Extra fields merged into every request body. |
| Enabled | Disable instead of deleting to keep the key. |
| Models | The model list for this provider (ids, context window, max output, reasoning mode, pricing). |

**Presets** fill type/base URL/suggested model for CommandCode, OpenRouter, OpenAI,
Anthropic, Gemini, GitHub Copilot, Ollama and LM Studio; pick *Custom* for anything else.
(The standalone DeepSeek endpoint preset was removed — DeepSeek models are served through
CommandCode, or add `https://api.deepseek.com` as a Custom OpenAI-compatible provider.)

**CommandCode and zero data retention (ZDR)** — the CommandCode preset ships with
`x-cmd-zdr: 1` in *Extra headers*, so every request runs only on ZDR-capable upstreams: no
prompt or completion storage, no training. CommandCode providers you already had receive the
header once automatically when Salfa starts (existing configs are migrated; a header you set
yourself is left alone). To turn ZDR off, edit the provider and remove `x-cmd-zdr` from
*Extra headers* — the migration is one-shot and won't add it back. If the chosen model has no
ZDR-capable upstream the request fails with `422 cmd_zdr_no_providers`; pick another model
or remove the header. On models where ZDR isn't included it can route to a different,
sometimes more expensive upstream, and costs follow that upstream's rates.

### Buttons

- **Test** — sends a tiny “reply OK” request with the selected/first model and reports success
  or the provider's error message (auth, billing, model not found…).
- **Discover models** — asks the provider for its model list (for providers without a
  `/models` endpoint, or when a key is missing, you get a clear error), enriches entries with
  context window, max output, capability flags and a detected **reasoning mode**, and lets
  you pick which ones to add to the provider with checkboxes (search/filter box included).
  Works on an unsaved provider draft too — pick models before saving.
- **Fetch models / Add model manually** — add a model id by hand (and edit context window,
  max output, reasoning mode, pricing fields per model in the provider editor).
- **Delete provider.**

### Reasoning modes and effort

Each model carries a **reasoning mode** (`reasoning_mode`, auto-detected when discovering,
editable per model):

| Mode | Meaning | Effort handling |
| --- | --- | --- |
| `none` | Plain model; no thinking parameters sent. | effort ignored |
| `deepseek` | DeepSeek-style thinking models: sends `reasoning_effort` and disables thinking when effort is `off` (extra body `thinking: {type: disabled}`). | `off` → no thinking · `low` → `low` · `high`/`medium` → `high` · `max` → `max` |
| `openai` | OpenAI reasoning models (`reasoning_effort`). | `low`/`medium`/`high` sent as-is, `max` → `high`, `off` ignored |
| `auto` | Like `openai` for effort, but accepts `reasoning_content` / `reasoning` in responses too. | as above |

Reasoning effort is resolved per task: task override → agent default → Settings default →
provider default (nothing sent). Thinking that a model returns is displayed separately:
`reasoning_content` (DeepSeek and many gateways), `reasoning` deltas, Anthropic thinking
blocks, and `<think>…</think>` inline blocks all land in the turn's collapsed **Thought** bar
(one thinking section per question, holding the reasoning of every round), never mixed into
the answer text.

### GitHub Copilot

- Add provider → **GitHub Copilot** preset → **Save provider** → **Connect GitHub account**.
- A device code and `https://github.com/login/device` are shown/linked; enter the code in the
  browser, authorise, and come back — Salfa polls until the flow completes, stores the GitHub
  token as the provider key, and verifies it can obtain a Copilot API token. **Copy code** is
  in the card; errors (expired code, access denied, no Copilot subscription) are shown
  inline.
- Requests then go to `https://api.githubcopilot.com` with a short-lived Copilot token
  (cached and refreshed automatically, including the Copilot request headers).
- *Discover models* lists the models available to your subscription.
- **Disconnect** removes the stored token (`api_key: "__clear__"` on save).

## Models & auxiliary: per-purpose routing

Settings → **Models & auxiliary**:

- **Default model** — the provider/model used when neither the task nor the agent sets one.
- **Auxiliary models** — three small background jobs can use their own (cheaper/faster)
  provider + model + reasoning effort:

  | Purpose | When it runs | Default effort |
  | --- | --- | --- |
  | **Title generation** | once, on a new task's first message | `off` |
  | **Context compaction** | when the context approaches the limit (or *Compact*) | `low` |
  | **Reflection (learning)** | after turns/tasks, proposes memory & skill updates | `low` |

  Leave provider/model empty to follow the task's own model; set an `enabled` flag to turn a
  purpose off. Aux calls are logged in usage (as their own purpose) but do not touch the main
  chat cost figures except in the usage table.

  **Cost per model:** the status bar's session cost uses the provider's reported per-request
  cost when available (Copilot, gateways returning `usage.cost`), otherwise the model's
  `pricing` block (input / cached input / output per million tokens, editable per model in the
  provider editor), otherwise the provider's catalog on models.dev (CommandCode ships rates
  there, Copilot as fallback) — so you usually don't have to type prices; set `pricing` only
  to override a rate or to price a custom endpoint. See
  [Tasks & chat → Session cost](02-tasks-and-chat.md#session-cost).

## Models available per task

The **model picker** in the task header lists every enabled provider and its models (with
context window and capability hints) plus a reasoning-effort selector. Choosing a different
model for a task switches provider/model for the next request and rebuilds the prompt epoch
(the system prompt is re-sent, so caches warm up again). “Inherit” reverts to the agent's
default.

## Quick reference: adding a provider

1. Settings → Providers → **Add provider**.
2. Click a preset card (or Custom). Set name/type/base URL.
3. Paste the API key (or, for Copilot: save, then Connect GitHub account).
4. **Discover models** → tick the models you want → add → **Save**.
5. Settings → Models & auxiliary → set **Default model** (or an agent's model).
6. Optional: **Test**.
