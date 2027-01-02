# 3. Quick chats

A **quick chat** is a task with no project context: by default the model receives *only* the
quick-chat system prompt plus the conversation itself (and, while Web access is enabled, the
two web tools `web_search` / `web_extract`). Nothing else is injected — no
identity/environment/location sections, no `AGENTS.md` standards, no memory snapshot, no
workspace folders, no workflow plan and no file/shell tools. **Skills are opt-in**: use the
**Skills** dropdown next to the title to inject a list of selected skills (name + description
only) and the `skill_view` tool for this chat — quick chats start with none enabled. You can
still **attach images and files** to any message (see [Attachments & inline
screenshots](14-attachments.md#attachments-quick-chats-and-tasks)); the attachments are part
of the message, not project context.

Quick chats are created on the **currently active server** (local or remote, whichever is
selected in the status bar). There is no separate server picker for them: starting a quick
chat while a remote server is active creates it on that remote server using its providers and
models, and stays there.

## When to use it

- A quick question, translation, wording check, definition — anything that is plain chat.
- A question that needs **current information** (“what’s the latest release of X?”, “find
  reviews of …”): quick chats can search the web and read pages (`web_search` / `web_extract`)
  without loading a repository.
- Trying things out without picking an agent, directory or model override.
- On a phone: a quick chat is one tap away and doesn't touch a project.

If a request turns out to need files, commands, memory or skills, start a normal **task**
(New → New task) instead — the quick-chat prompt tells the model to say so plainly when
something needs a real project task.

## Starting and using a quick chat

Click **New → New quick chat** in the sidebar (on a phone: the **Quick chat** button on the
home screen). A new conversation opens immediately:

- The header is clean: just the title, the **Skills** dropdown (empty by default; check skills
  to inject their index for this chat) and the task state pill (quick chats have no workflow
  toggle, agent, PRs or context actions; model + effort live in the composer). There are no
  “Quick chat · no context” or model chips repeating what those pickers already show, and the
  composer has no “No context · just the quick-chat prompt” hint — the empty state (and this
  page) explains the mode.
- The **model** and **effort** controls sit in the composer footer on the right, just
  before Send, as flat icon+text controls (model icon + name; light bulb + `default` / `off`
  / `low` / `high` / `max`) — click them to switch provider/model/effort per chat if you
  like. The **microphone** dictation button also works in quick chats (first click starts
  recording, second click inserts the local TinyASR transcript into the draft and further
  clicks append to it; see [Tasks & chat](02-tasks-and-chat.md) and Settings → Dictation).
  The composer has no “Enter to send / Shift+Enter” hint line.
- The status bar shows the session **cost** for quick chats exactly as for tasks (see
  [Tasks & chat → Session cost](02-tasks-and-chat.md#session-cost)).
- A new quick chat starts with the placeholder title **Quick chat** and is auto-titled from
  your first message (the same auxiliary title model as tasks; renaming it yourself sticks).
  Greetings get a short descriptive title too (for example *Greeting* or the words of the
  message) — the title prompt covers conversations and small talk, not only coding tasks, so
  you never get a refusal like *“No coding task provided”* as a title. The header title takes
  the remaining width of the header, so longer titles fit instead of being squeezed by the
  right-hand controls.
- There are no Files / Changes / Review / Workflow tabs, no approval pill, no *Reload
  context*, *Compact* or *Learn now* buttons. (Web tools never need approval, so there is no
  approval pill in quick chats.) While **Debug** capture is enabled (Settings → Agent &
  compaction → Debug) the header shows **Chat** and **Debug** tabs for the quick chat as well,
  so you can inspect the exact requests (prompt, web tool schemas, messages) and raw responses
  of a quick chat.
- Deleting a quick chat asks *Delete this quick chat?* (and says so on the button) — quick
  chats are never called “tasks” in that dialog.
- The empty state explains the mode. Just type and press Enter (or the send button).
- The composer has a **paperclip** button whose menu offers **Insert image** (image picker)
  and **Insert file** (any file); pasting or dropping files onto it also works, for up to 8
  images/files per message. Images render inline under your bubble and text-file contents are
  inlined for the model. See [Attachments & inline screenshots](14-attachments.md#attachments-quick-chats-and-tasks).
- While a quick chat is working, the composer shows **Queue | Steer** exactly like a task; on a
  phone the same chat layout applies inside the task view (Home → Quick chat → chat, ← back
  returns to the list).

Quick chats are listed in a separate **Quick chats** section of the sidebar (on phones: the
**Quick chats** section of the home screen), newest first. They can be renamed by clicking the
title and deleted like any task.

## What the model sees

Only `settings.context.quick_chat_prompt` (plus tool schemas). The default is:

> You are Salfa in quick-chat mode: a concise, helpful assistant. You have no files and no
> project workspace in this conversation, but you can search the web with the `web_search` tool
> and read pages with `web_extract` (free, no API keys) — use them when the answer depends on
> current or external information and mention the URLs you relied on. Answer directly from the
> conversation and your knowledge otherwise. Say so plainly if something needs a real project
> task (with files and tools) to be done.

If you customized the prompt and it doesn't mention `web_search`, a short note (“You can
search the web with the `web_search` tool and read pages with `web_extract` …”) is appended
automatically while Web access is enabled (Settings → Agent & compaction → Web access). With
Web access disabled the quick chat gets no web tools and no note.

If you enable one or more skills in the quick chat's **Skills** dropdown, a `# Skill index`
section listing only those selected skills (name + description) is appended to this prompt
and the `skill_view` tool is added for that chat; the full skill body is still loaded on
demand by the model. Disable every skill (or leave the default empty selection) to keep the
plain quick-chat prompt.

Edit the prompt in **Settings → Context & learning → Context injection → Quick-chat system
prompt** (the textarea is saved with the rest of the context settings). The prompt is read
fresh for each quick chat, so changes apply immediately to new quick chats; existing quick
chats keep their prompt epoch until you send again after a change (a quick-chat epoch never
drifts, so just start a new one to pick up edits). Configs that stored the old default text
verbatim are upgraded automatically on load.

## What quick chats do *not* do

- **By default only** the two web tools: no shell, file reads/writes, `ask_user`, `memory`
  or workflow tools (`workflow_plan` / `workflow_update`) — the model isn't offered those
  schemas, and a call to them is rejected. When you select skills in the header dropdown, the
  only extra tool is `skill_view` (read-only) for the selected skill index. `web_search` /
  `web_extract` are read-only and never ask for approval. (Attachments you add to a message
  still reach the model as message content; they do not grant file tools.)
- No memory reads or writes (no snapshot injected, no `memory` tool).
- No workflow plan or `workflow_plan`/`workflow_update` tools, no workspace folders, no
  approvals (and no PR links, Files tab or branch info).
- The model is still auto-titled from your first message (unless you renamed it), and usage
  (tokens, cache, cost) is recorded for it like for any task.

For a full tracked task with files, shell, MCP tools, a workspace and a workflow plan, use
**New → New task**.
