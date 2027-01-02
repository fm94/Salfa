# 7. Agents, providers & models

## Agents

An **agent** is a reusable persona/configuration for tasks. The default agent exists from the
start; create more on the **Agents** page (New agent / edit / delete). Fields:

| Field | What it does |
| --- | --- |
| **Name** | Shown in the sidebar task rows and in the prompt (“Agent profile”); not repeated in the task header. |
| **Description** | One line about the agent's purpose. |
| **Soul / instructions** | Markdown text injected as the agent's profile — its role, style, rules (“you are a careful reviewer; never touch migrations; always run tests”). |
| **Provider / Model** (optional) | Default model for this agent's tasks (`inherit` = the global default model). A task can override it in the composer's model control. |
| **Reasoning effort** (optional) | Default reasoning effort for the agent's tasks (off / low / high / max; `provider default` lets the provider decide). Any task can override it at any time from the **effort control** in the composer footer — see [Tasks & chat](02-tasks-and-chat.md). |
| **Approval mode** (optional) | Default approval mode for its tasks; a task can change it. |
| **Tools** | Which of the built-in tools are offered: `shell`, `read_file`, `write_file`, `edit_file`, `grep`, `glob`, `ask_user`, `memory`, `skill_view`, `web_search`, `web_extract`. The selector starts on **All**; click *All* off to choose specific tools (nothing selected = no tools). `web_search`/`web_extract` are also gated by Settings → Web access. Quick chats always use only the web tools; tasks use this agent allowlist plus the workflow tools. |
| **MCP servers** | Which configured MCP servers this agent may call through the CLI bridge — **All** by default; click *All* off to allow only specific servers. |
| **Custom tools** | Which custom YAML tools the agent may call — **All** by default, or a specific selection. |
| **Skills** | Which skills are exposed in the agent's skill index / `skill_view` — **All** by default, or a specific selection. |
| **Memory** | Whether the memory snapshot is injected for this agent. |

Agents are stored as Markdown files in `<home>/agents/`. The agent's profile, tool
restrictions, model defaults and memory switch are all read into the **prompt epoch** when a
task starts, which is why changing an agent affects new tasks (existing tasks keep their
frozen profile until their prompt epoch is rebuilt). The agent name is shown on each task row
in the sidebar — it is not repeated in the task header.

> The model actually used by a task: task override (composer model control) → agent default →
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
  you pick which ones to add to the provider with checkboxes (search/filter box included,
  plus **Select all** / **Deselect all** buttons for the discovered list).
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

- Add provider → **GitHub Copilot** preset → **Connect GitHub account**. The button saves
  the provider, shows a device code and opens `github.com/login/device`; enter the code in the
  browser, authorise, and come back. Salfa polls until the flow completes, stores the GitHub
  token as the provider key, verifies it can obtain a Copilot API token, switches the panel to
  **Connected as …** immediately, and imports every model your subscription exposes (newer
  GPT/Astra, Claude and legacy models) with their context limits and API routes. No separate
  save/reopen or manual discovery step is needed.
- Requests go to `https://api.githubcopilot.com` with a short-lived Copilot token (cached and
  refreshed automatically) and the right endpoint per model: Chat Completions, the OpenAI
  **Responses** API for Responses-only models (e.g. newer GPT/Astra), or Anthropic **Messages**
  for Claude models. The model list is fetched with the full-catalog Copilot API identity and a
  VS Code identity fallback, so subscription models that older clients missed show up.
- *Discover models* re-runs the scan at any time (useful after a subscription upgrade or for a
  previously saved provider); models with a non-chat endpoint carry a small `responses` /
  `messages` badge in the discovery dialog.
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
  | **Reflection (learning)** | manual only (*Learn now* button / `salfa learn`), proposes memory & skill updates | `low` |
  | **Vision (image analysis)** | whenever the agent calls `vision_analyze` on a local image (screenshots, QEMU/VNC screendumps, rendered UIs) | `low` |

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

The **model control** in the composer footer (plain icon + model name text) opens a picker
that lists every enabled provider, but providers start
**collapsed**: click a provider row to show its models (opening one collapses the others,
clicking the open provider again collapses it; the current provider shows its model name and
model count on the row). Choosing a different model for a task switches provider/model for
the next request and rebuilds the prompt epoch (the system prompt is re-sent, so caches warm
up again). “Inherit” reverts to the agent's default.

## Quick reference: adding a provider

1. Settings → Providers → **Add provider**.
2. Click a preset card (or Custom). Set name/type/base URL.
3. Paste the API key (or, for Copilot: click **Connect GitHub account** — it saves the
   provider, signs in and imports the available models for you).
4. **Discover models** → tick the models you want (or use **Select all** / **Deselect all**) →
   add → **Save** (not needed for Copilot's
   automatic first import; *Discover models* remains available to refresh later).
5. Settings → Models & auxiliary → set **Default model** (or an agent's model).
6. Optional: **Test**.
