# 2. Tasks & the Chat tab

## What a task is

A **task** is one conversation with a purpose: a working directory (optionally extra
workspace folders), an agent, a provider/model and an approval mode. Everything the agent
does — messages, tool calls, approvals, questions, file changes — belongs to that task.
Tasks run **in parallel**: each one has its own background worker, so you can start task B
while task A is still thinking.

The sidebar lists conversations in two groups: **Quick chats** (see
[Quick chats](03-quick-chats.md)) and **Tasks**. Each task entry shows the title, the state
icon, the relative time, the **agent** used for the task and (when saved) the PR count — no
model or status text. Quick chats show the time and PR count only (they have no agent picker).
Runtime status and your own task lifecycle are both visible through the icon/colours:

- **Running** — animated spinner and a coloured left edge;
- **Waiting** — amber pulsing dot when an approval or answer is pending;
- **Error** — red dot;
- **Done** — green check icon (mark the task done from the header state pill);
- **Abandoned** — grey ✕ icon, dimmed with a struck-through title;
- **Active** (default) — plain ring while idle.
A small blue dot marks a task that finished while you were away; tasks with saved PR links
show a small pull-request icon and count in the meta line.

Above the list — in the sidebar brand row, right of the **Salfa** name — there is one
**New** button with a dropdown: **New task** (opens the dialog below) and **New quick chat**
(starts a quick chat immediately).

Every user prompt bubble has a small **copy icon** next to its timestamp; clicking it
copies the prompt text (the attachments and reference blocks are not included).

## Task states (active / done / abandoned)

Besides the runtime status (`running`, `idle`, `error`, …), every task has a **lifecycle**
state you control: **Active**, **Done**, or **Abandoned**. Click the state pill in the task
header (e.g. `Active ▾`) and choose the new state; it is saved immediately
(`PATCH /api/tasks/{id}` with `lifecycle`) and the sidebar item updates right away. Done and
abandoned tasks stay in the list (with distinct icons/colours) so you keep the history and
can reopen them by setting them back to Active.

## Creating a task

**New → New task** opens a dialog:

| Field | Notes |
| --- | --- |
| Server | Which backend runs the task: the default server or any server added in Settings → Backend. Switching the server reloads the fields below from that backend (agents, providers/models, recent folders; *Browse* browses that machine). Creating a task on another server makes it the default and opens the new task there. Quick chats have no server picker — they are created on the currently active server (local or remote). |
| Agent | Which agent to use (default agent until you create others). The agent defines the soul/instructions and tool/MCP/skill permissions. |
| Working directory | The project folder. *Browse* opens a folder picker. A task always works inside this folder (or its git root for git projects). |
| Workspace folders | Optional extra project folders to give the agent together with the main directory (see [Workspace folders](05-workspace-references.md)). |
| Title | Free text, or leave empty and Salfa names the task after your first message — the title call gets a 512-token budget (retried with 1 536 when a reasoning model spent it all thinking) and falls back to the first words of your message if no model is available. |
| Provider / Model | Optional override of the agent's model; usually left on “inherit”. |
| Reasoning effort | Optional override (off / low / medium / high / max), depends on the model. |
| Approval mode | **Manual** (every write/edit/shell/CLI call needs your ok), **Auto** (default: read-only tools run silently, writes/shell still ask), **YOLO** (never ask — use carefully). |
| Subagents | Checkbox **Enable subagents** (checked by default while Settings → Subagents is on). Lets the main agent delegate self-contained work to fresh parallel subagents. Uncheck to remove the `subagent` tool from this task; the checkbox is disabled when subagents are off globally. |

The *Browse…* folder picker has a **New folder** button next to the path bar: click it, the
new folder name appears inline with **New folder** pre-selected — type the name and press
**Enter** (or the check button) to create it. The picker enters the new folder, so **Select
this folder** adds it right away. **Escape** / the ✕ cancels without creating anything; a
name that already exists (or contains path separators) shows an inline error.

## Subagents (delegation)

Each task can delegate self-contained side work to **subagents**. A subagent is a fresh,
isolated conversation: it does **not** see the parent chat history — only the `description`,
`prompt` and optional `context` the main agent passes — works with the same agent profile,
workspace folders, provider/model and approval mode, and returns **one final result**. That
keeps the main context lean (no re-injecting the whole conversation) and independent pieces
can run in parallel.

- **When it is on** — the `subagent` tool is offered to tasks created with **Enable
  subagents** checked (the default), while **Settings → Subagents → Enable subagents** is on.
  Quick chats never have subagents. Existing tasks get the tool too (unless the global switch
  is off); the task-level checkbox only controls creation for new tasks.
- **Parallelism** — the main agent can issue several `subagent` calls in the same step; they
  run concurrently in isolated conversations. **Settings → Subagents → Max parallel** limits
  how many run at once in one step: default **3**, allowed **1–10**; calls over the limit
  return a clear error instead of silently queueing.
- **What a subagent can do** — the same file, shell, web and skill tools as the parent agent
  (as allowed by the agent profile), with the parent's approval policy: writes/shell inside a
  subagent still raise approval cards on the parent task when the task's mode requires them.
  Subagents cannot ask the user questions, edit global memory, own the workflow plan, or
  spawn further subagents (no recursion). Their system prompt is a compact fresh subagent
  prompt with the same project standards/memory/skill snapshot.
- **What comes back** — only the subagent's final text result (capped at 16 000 chars) is
  added as the `subagent` tool result in the parent chat; the child's intermediate messages,
  reasoning and tool calls stay out of the parent transcript. In the Chat tab the call shows
  as a **subagent** tool card with its description, duration and result (inside the turn's
  thinking section, like other tools). The child's token usage and cost are still recorded on
  the task and appear under **Subagents** in Settings → Statistics → By purpose, while the
  parent's context/cache meter keeps tracking only the main conversation.
- **When to use it** — ask the main agent to delegate research, isolated checks, a second
  opinion or a focused coding subtask (e.g. “use subagents to inspect these three modules in
  parallel”); small edits or work that depends on the current chat are better done directly.
- **Long commands and background processes** — a normal `shell` call blocks the conversation
  until it finishes or times out; if it is still running at its timeout, it **moves to the
  background automatically** (keeping its process group and partial output) instead of being
  killed. For long-running work (dev servers, watchers, long builds) the model can also set
  `shell`'s `background: true` directly: the call returns a `process_id` immediately and the
  model keeps working on other things while it runs. It then manages the job with the
  `process_manage` tool — `list`, `poll` (status + new output), `log` (full log), `wait`
  (block until exit or timeout) and `kill` — and a server the user needs can be left running
  (the model verifies its port/health and reports the URL). When a tracked job finishes, Salfa
  delivers a `<background-result>` notice to the conversation: queued until the current turn
  ends and promoted automatically, or it wakes an idle task so the model can report the result
  (the result is never duplicated if the model already read it with `process_manage`). While
  any background process is running, a compact **running · command · elapsed** bar (with a
  stop button) stays visible just above the task tabs across every tab; it disappears once
  the job exits or is stopped. Background jobs are tracked per task, survive between turns,
  and are terminated when the task is deleted or Salfa shuts down. Independent tool calls
  (read-only tools, `vision_analyze`, subagents and shell calls that need no approval) run in
  parallel, different tasks run in parallel, and multiple subagents run in parallel.

## The task view

The header is a single compact row: the title (click to rename) on the left; on the right the
**Skills** dropdown, the **Workflow** on/off toggle (tasks only), the task state pill, the
**PRs** button, the approval pill, and the context actions (**Compact** and **Learn now**).
The agent name is not repeated here — it is shown on each task row in the sidebar. The
working-directory path is not repeated in the header either (the Files tab and New task
dialog show the workspace folders).

- **Skills** — opens the list of skills available for this chat. Check or uncheck a skill to
  choose what is injected: only the selected names and descriptions enter this chat's skill
  index (never the full skill bodies; the agent still loads a body with `skill_view` when it
  applies). New tasks default to every globally enabled skill; quick chats start with none
  and can opt in. Toggling saves the per-conversation selection (`task.skills_enabled`) and
  rebuilds the prompt epoch, so it applies to the very next prompt.
- **Workflow** — a small on/off button next to the title/status controls, **off by default**.
  When on, the workflow planning instructions are injected into the system prompt and the
  `workflow_plan` / `workflow_update` tools are offered, so the agent generates and maintains
  the plan in the Workflow tab. When off, nothing workflow-related (instructions, tools or
  `<workflow-status>` blocks) is sent and no workflow is generated. Toggling rebuilds the
  prompt epoch immediately; an existing plan stays stored but inactive while off.

The composer below the chat holds the message tools: the paperclip attachment button and
the **Queue / Steer** toggle on the left; the **model** and **effort** text controls (same
font) and, next to Send, the **microphone** dictation button on the right. The model and
effort controls are flat, text-like controls (icon + label, no border, background, pill or
chevron) — clicking either still opens its picker menu.

- **Dictation (microphone)** — tiny **mic** button just left of **Send** (shown when
  Settings → Dictation is on). Click it once and speak: nothing is
  inserted while recording (the button turns red/pulses). Click it again: the local TinyASR
  English model (run offline via WebAssembly, no cloud) transcribes the clip and puts the
  text into the draft at the end — so you can edit it before sending. Click the mic again
  and dictate more: the new text is appended to what is already in the draft. It never
  sends automatically. The model downloads once (~35 MB, English only) on first use and
  lives in `<Salfa home>/stt/tinyasr/`; see
  [Settings → Dictation](10-settings-reference.md#dictation) to download it ahead of time or
  turn dictation off (hides the mic and releases the ~120 MB worker memory).
- **Model control** — shows the model icon and the model name (`mock`, `deepseek-v4.1-flash`,
  …) as plain text; click it to switch provider/model for *this task*. Providers start
  collapsed in the picker: click a provider to expand its models, click another to switch
  (only one provider is open at a time), and click the open one again to collapse it. A new
  model starts a fresh prompt epoch (the next request re-sends the system prompt; caches warm
  up again). You can also set “inherit from agent”.
- **Effort control** — shows the light bulb icon and the current reasoning effort as plain
  text (`default | off | low | high | max` — no “effort:” prefix); click it to change the
  **reasoning effort** of this task at any time, mid-conversation. Unlike a model switch this
  does *not* rebuild the prompt epoch: it is just a request parameter, so the cached prefix
  stays valid and the new effort applies from the very next turn.
- **Approval pill** — shows the approval mode (Manual / Auto / YOLO); click to change it for
  the rest of the task. It has the same fully rounded pill shape as the state and PR pills.
- **Compact** — summarise the older part of the conversation to free context window space
  (happens automatically near the limit too).
- **Learn now** — run the learning reflection on this task immediately (manual only — see
  [learning](08-skills-memory-learning.md); Salfa never reflects automatically).
- **Task state pill** — change this task's lifecycle: Active / Done / Abandoned.
- **PRs button** — opens the pull-request links dialog for this task (see below); shows a count
  when links are saved.
- **Stop** / **Resume** — the red stop button cancels the current run; after an error or an
  interruption a *Resume* button re-enters the loop.

### Pull request links

When you create pull requests while working on a task, attach their links so they stay with
the task:

1. Click **PRs** in the task header (next to the state pill).
2. Pick the repository/folder (the primary working directory or one of the workspace folders)
   and paste the PR URL (`https://…`). The title is inferred from the URL — GitHub
   `/pull/123`, GitLab `/merge_requests/123`, Gitea `/pulls/123`, Bitbucket
   `/pull-requests/123` and Azure DevOps `/pullrequest/123` all show **#123**; there is no
   label field.
3. **Add PR link** — the link appears in the list with its folder badge and an external-link
   button; the button count and the sidebar PR indicator update immediately.

You can add several PRs (one or more per workspace folder), open them in the browser, and
remove any with the trash button. Links are stored on the task (`tasks.prs`) and survive
reloads, restarts and updates. Only `http(s)` URLs are accepted; quick chats have no PR
button (use a task for PR tracking).

Below the header are tabs: **Chat**, **Notes**, **Files**, **Changes**, **Review**,
**Workflow**, and — while debug capture is enabled in Settings — **Debug** (see
[Debugging](13-debugging.md)). Quick chats have no tabs at all, except **Chat** + **Debug**
while debug capture is on; Notes, Files, Changes, Review and Workflow are task-only. The
selected tab (and the open file / search state) is remembered per task for the session.

**Notes** is a simple per-task list: type a note and press **Add note** (or `Ctrl/Cmd+Enter`),
edit any note inline, or delete it with the trash button. Notes are saved on the task
(`tasks.notes`), survive reloads/restarts, show a count badge on the tab, and are never sent
to the model.

**Workflow** has three tabs under the task's tab bar — **Execution plan**, **Planned vs
executed** and **Timeline** — so the goal and step diagram, the plan-versus-added breakdown
and the event history stay separate. See [Workflows](06-workflows.md).

**Terminal panel (regular tasks only):** at the bottom of the task workspace there is a thin
**Terminal** bar. Click it to open a full-width, resizable bottom terminal panel (drag its
top edge to change the height). It is a real **xterm.js** terminal connected to a shell (PTY)
that starts in the task's main working directory (the first workspace folder); the header
shows the directory and shell. On Linux/macOS this is a POSIX pseudo-terminal; on Windows it
uses a real **ConPTY** pseudo-console through `pywinpty`, so PowerShell shows its prompt,
PSReadLine editing, colours and interactive programs instead of a frozen pipe. The cursor
lives inside the terminal: type directly, use **Tab** completion, arrows, Ctrl+C, colours and
interactive programs — the same as a native terminal.

- **Tabs** — open as many shells as you need with **+**; each tab has its own independent
  session, scrollback and cursor. Click a tab to switch (both sessions keep running), and close
  a tab with its **✕** (closing the last tab collapses the panel).
- **Rename a tab** — double-click its title and type a name (Enter saves, Esc cancels), or
  right-click the tab and choose **Rename**. Empty names fall back to `Terminal N`; custom
  names survive collapsing/reopening the panel. The right-click menu also offers **Close**.
- **Collapsible** — the chevron hides the panel back to the bottom bar while every shell stays
  alive; reopening restores the tabs, scrollback and cursor.
- **Clear** and **Restart** act on the active tab; Restart starts a fresh shell in the same
  folder.

Quick chats have no terminal since they have no task directory.

**Attachments & inline images:** every composer (quick chat and task) has a paperclip button
next to Queue/Steer; clicking it opens a small menu with **Insert image** and **Insert file**
(you can also paste/drop files onto the composer) for up to 8 images/files per message.
Images render under your bubble and go to the model as native multimodal parts;
text/PDF/Office files are inlined for the model and shown as download chips. The agent can
show an image or screenshot inline by writing a `MEDIA:/absolute/path.png` line, and local
image paths in tool results are displayed under the tool card. See
[Attachments & inline screenshots](14-attachments.md).

Footer (status bar) spans the full width along the bottom and is **split at the sidebar
divider**: the left generic part (under the sidebar, same width as it, so the vertical
sidebar/main line runs straight to the bottom edge) holds the **server switcher** and the
current task's **status** (Idle / Working / Needs approval / …); the right part belongs to the
open task and holds the **workspace branches** (dropdown), model, context usage, cache rate,
**cache state** (cold / hot), tokens in/out, **session cost** and latency; the software
version (`vX.Y.Z`) sits at the far right. The **branches** dropdown
lists every opened workspace folder with its repository, current branch, dirty-file count and
a GitHub link when the folder has a `github.com` remote; it refreshes after runs and file
changes (see [Workspace folders](05-workspace-references.md)). The cost segment is present
for every task and quick chat: `$…` when a cost is known, `—` when the provider reports none
and no pricing is configured (hover it for the source and token totals). The chat meta line
under an answer shows the model, tokens, that call's cost (when reported) and latency — cache
numbers live only in the status bar, not under every answer.

**Cache state (cold / hot):** the `cache cold` / `cache hot` segment describes the
conversation's most recent call: **cold** means none of that prompt came from the provider's
prefix cache (first turn, prompt epoch/tools changed, or the gateway didn't reuse it); **hot**
means part (or all) of the prompt prefix was served from cache. Hover it for the exact
cached/input token counts; `cache —` appears before the first answer. The flag is part of
`ui.status_bar` (`cache_state`, on by default; toggle it in Settings → Appearance → Status
bar). A hot/cold flip is normal: the first answer of a conversation is cold, the follow-up
should be hot, and editing the prompt epoch (reload context, new tools) makes the next call
cold again.

## Session cost

The full derivation below is also shown as help text on **Settings → Appearance → Status
bar** (`status-cost-help`) — the status-bar segment itself has no hover tooltip. Each task and quick chat tracks **Cost** (`tasks.cost_usd`, the `cost` segment in the status
bar). How the number is obtained depends on the provider:

| `cost_source` | Provider / situation | How the cost is calculated |
| --- | --- | --- |
| `provider` | **GitHub Copilot** and any OpenAI-compatible gateway that returns a cost in `usage` | The provider's own per-request figure: Copilot puts `copilot_usage.total_nano_aiu` on the final stream chunk (nano AI units; 1 AIU = $0.01, so `total_nano_aiu / 1e11` USD); gateways such as OpenRouter report `usage.cost` / `total_cost` / `cost_usd` (or `cost_details.upstream_inference_cost`) |
| `pricing` | the model has a `pricing` block in Settings → Providers | Your per-million rates: `input_per_m`, `cached_input_per_m` (defaults to input), `output_per_m`; miss = input − cached. Always wins over the catalog |
| `catalog` | **CommandCode** (and Copilot when a response lacks `copilot_usage`) without explicit pricing | Per-model rates from the provider's model catalog on **models.dev** (`commandcode`, `github-copilot`). Salfa keeps a compact copy at `<home>/cache/models_dev.json` (24 h TTL, refreshed in the background — a turn is never blocked; the cache currently holds just these two providers, ~9 KB). This is the same catalog the CommandCode CLI prices its calls from |
| `unknown` | no reported cost and no pricing at all | `0`, shown as `—` |

CommandCode does not put a cost on its model responses, and its account usage endpoints
(`/v1/usage/summary`, `/v1/billing/credits`) only update later — so Salfa prices CommandCode
calls from the catalog. Auxiliary calls (title, compaction, reflection) are logged in
`usage_log` with their own cost but do not change the task's main cost total.

## The Chat tab

Messages, tool calls, approvals and questions all appear in one timeline:

- **Your messages** — right-aligned. Pending messages during a run are shown with a badge:
  *steer* or *queued* (see below). Messages that referenced files/symbols show small **ref
  chips** instead of the injected raw content.
- **One thinking section per question** — everything that happens between your question and
  the final answer collapses into a single **Thought · N rounds** (or **Thought**) bar: every
  round's reasoning, intermediate narration, tool calls and their results. The collapsed
  header no longer previews the thinking text; instead it shows the **total execution time**
  for the whole turn (model rounds, tool calls and waits together), the **number of tokens**
  used in that turn (real model usage, input + output; hover for the input/cached/output
  breakdown) and the **number of tool calls**, right after the round count and separated from
  each other by the same middle dot (`·`) as `Thought · N rounds` (e.g.
  `Thought · 3 rounds  1.4s · 8.2k tok · 4 tools`). Click it to expand
  the rounds (reasoning in dimmer, smaller text; each tool call as a card with its output).
  While the agent is working, the word **Thinking** appears once in that section's header and
  the elapsed time ticks live; the in-progress round sits inside the expanded section as
  **Round N** (live reasoning or *Waiting for the model…*) and, when the round completes, it
  is appended to the history and the round count in the header grows (`Thinking · 1 round`,
  `Thinking · 2 rounds`, …). There is no second thinking box and no separate reasoning
  preview — the live answer streams below in a growing bubble with a caret. Internal loop
  nudges (length/empty continuations, budget reminders, verification prompts) are not shown as
  chat messages.
- **The final answer** — the last reply of the turn, rendered as Markdown with
  syntax-highlighted code, with its small meta line (time, model, tokens, cost, latency).
- **Tool calls** live inside the thinking section (in *Everything* mode) — one card per call
  with name, arguments, status (running / ok / error / denied / cancelled) and collapsible
  result.
- **Approvals and questions** are never inside the collapsed section: they appear as
  interactive cards in the chat and pause the run.

**Transcript detail** — **Settings → Appearance → Chat transcript → Detail level** decides what
the thinking section holds: *Everything* (default: every round with its reasoning, intermediate
text and tool cards), *Answers + thinking* (thinking keeps the reasoning of all rounds; tool
cards are summarised as a `tools: read_file, shell` line) and *Answers only* (no thinking
section at all — just the conversation and final answers). Your messages, final answers,
approvals, questions and error cards always stay visible. The choice applies immediately to
every open chat.

### Approvals

When an action needs permission an **approval card** appears in the chat and the task pauses
(`awaiting approval`):

- **Allow** — allow this one call;
- **Always allow** — remember it: for `shell` it remembers the **exact command** (not a
  widening prefix); for other tools it allows that tool from then on. Rules live in
  Settings → Approvals and can be removed there;
- **Deny…** — deny the action, optionally with a reason the model will see (it then adjusts
  its approach or asks you).

Read-only tools (`read_file`, `skill_view`, `web_search`, `web_extract`) and `ask_user` /
`memory` never ask. In **Manual** mode `write_file`, `edit_file`, `shell`,
MCP tools and custom tools ask; in **Auto** mode built-in read-only tools and custom tools
you marked `read_only: true` run freely, while shell commands, file writes and all MCP tools
ask (a server's `readOnlyHint` annotation is never trusted); in **YOLO** nothing asks.
Hand-written shell prefix rules never approve commands that append shell operators
(`;`, `&&`, `|`, redirections, `$()`…).

### Questions

The agent can call `ask_user` to ask you something (optionally with predefined choices). A
question card appears and the task pauses (`awaiting input`) until you answer, choose an
option, or dismiss it (the tool then reports the question was cancelled). This is in addition
to questions you type in chat — the agent may end its turn with a question instead.

### Steering vs. queueing

While the agent is working the composer shows a **Queue | Steer** toggle (the default comes
from Settings → General → *Send mode while working*, initially **Queue**). Enter (or the
paper-plane) sends the message using the selected mode:

- **Steer** — the message is promoted into the conversation at the next step boundary, so the
  model sees it *in the current run* before deciding its next tool call. It appears in the
  pending list immediately with a *Steering* tag.
- **Queue** — the message waits until the current run ends, then becomes a normal user turn
  (*Queued* tag). When the task is idle a **Send queued message** button delivers the next
  queued one.

Pending messages show small ↑ (**Send now** — promote) and ✕ (**Remove**) buttons. While a
task is idle, Queue and Steer behave the same: the message is just sent. Shift+Enter inserts
a newline (while a `@` mention popup is open, Enter/Tab accept the highlighted item).

If you press **Stop**, pending steers are converted to queued messages so nothing is lost.

### Errors, stop, resume, interrupts

- **Provider errors** are shown in a red banner in the chat with the message; the task becomes
  `error` and a **Resume** button appears. Retryable failures (rate limit, 5xx, network) are
  retried automatically up to 3 times (2 s, 4 s + jitter) before giving up. “Context too large”
  triggers automatic compaction and a retry. A reply cut off by the output token limit or an
  empty reply is automatically continued (up to two nudges each) instead of ending the turn.
- **Stop** cancels the worker: pending approvals/questions are cancelled, dangling tool calls
  are repaired, the task returns to idle. Partial streamed text is saved as an *(interrupted)*
  message.
- **After a server restart**, any task that was running is marked `interrupted` (not left
  spinning); press **Resume** to continue from the last stable state.
- **Step budget** — a turn can do at most `agent.max_steps` model steps (default 100). At
  about 80 % the agent is told to checkpoint its progress; at the limit it gets one final
  step **without tools** to write a short wrap-up (what is done, what is left, the next
  step) and the task ends `idle` — no error banner. Send a follow-up message to continue.
- **Verify reminder** — if the agent edited code and tried to finish without a passing test,
  lint or build run, it gets one reminder to verify (`.md`/`.txt` edits are exempt). It is
  shown in the transcript as a *System* user message with the `verify` tag.
- **Repeated identical tool calls** — after three identical calls returning the same result,
  the next identical call is skipped with a “Not run again …” message and the agent is told to
  change its approach.

### Context summary messages

When the conversation is compacted (automatically near the threshold or via **Compact**), an
extra box appears in the chat: *“Context summary”* with the summary the model wrote for the
older part of the conversation. The older messages are no longer sent to the model but stay
visible in the transcript, dimmed. The next request starts a fresh prompt epoch.

### Task actions

In the task header / sidebar menu: **Rename** (click the title), **Delete** (removes the task,
its messages, approvals etc.; files on disk are not touched). Changing the agent is done at
creation; changing the model, reasoning effort, approval mode, skills selection or workflow
toggle is possible while the task exists (workflow/skills changes bump the prompt epoch on
the next message; reasoning effort does not; workspace folders are chosen at creation, and
the additional folders can be changed via the API, `PATCH /api/tasks/{id}` with
`extra_dirs`).

## Status bar server chip

The **left generic part of the status bar** starts with the server switcher (also shown when
no task is open); the sidebar itself has no server chip and ends at the status bar, whose left
cell continues the sidebar column to the bottom edge with the server switcher and task status.
The chip shows:

- **Live · &lt;server&gt;** — REST API reachable and the live WebSocket is connected;
- **Connected · &lt;server&gt;** — REST API reachable while the WebSocket is still
  connecting/reconnecting (the chip tooltip says so);
- **Reconnecting… · &lt;server&gt;** — the backend cannot be reached over REST.

Click it to open the server menu (all servers with live status dots, active check, version,
a restart icon next to every backend and *Manage servers…*); the menu opens upward above the
status bar. Clicking a restart icon calls `POST /api/system/restart` on that backend (same
behaviour as Settings → Backend → Restart: waits for a down→up cycle, reloads the page for the
active server, and just refreshes the status dot for the others). The connection dot is
green whenever REST is connected. The server switcher and the active task's status pill sit
in the left generic cell; the task segments (branches, model, …) are in the right cell, and
the app version is the last item on the right.

## Statuses

| Status | Meaning |
| --- | --- |
| `idle` | nothing running; ready for a message |
| `running` | the worker is calling the model or executing tools |
| `awaiting_approval` | a tool call is waiting for your Allow/Deny |
| `awaiting_input` | the agent asked a question (`ask_user`) |
| `error` | the last run failed; the error text is stored on the task; **Resume** retries |
| `interrupted` | the server restarted while the task was running; **Resume** continues |

## What gets injected into the agent (why good prompts matter)

Salfa sends the model a system prompt made of sections you can toggle in
**Settings → Context & learning → Context injection**: an identity line, the agent profile
(including its instructions/“soul”), operating rules, environment facts (OS, shell, date, git
branch), location (host, working directory, workspace folders), project standards files
(`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.cursorrules`, … found in the directory and its
parents), a snapshot of memory and the selected skill index, the static workflow instructions
only when the Workflow toggle is on, and your custom instructions. Your typed message may get
extra blocks appended server-side: referenced file contents for `@mentions`, and a workflow
progress block when workflow planning is enabled and a plan exists. All of this is hidden
from your message bubble; you only see the chips. Tool schemas (including
`workflow_plan`/`workflow_update` only when the Workflow toggle is on) are sent separately in
the request's `tools` array, not repeated as definitions inside the system prompt text.

Because those blocks are placed so the beginning of the prompt never changes mid-epoch,
provider prompt caching keeps working (the status bar shows the cache rate and cached
tokens). Model switches, workspace-folder changes and toggling Workflow or Skills start a new
epoch — that is the moment to make changes to memory/skills/settings apply to an existing task
(or simply start a new task).
