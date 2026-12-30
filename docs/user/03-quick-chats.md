# 3. Quick chats

A **quick chat** is a task with no project context: the model receives *only* the quick-chat
system prompt plus the conversation itself (and, while Web access is enabled, the two web
tools `web_search` / `web_extract`). Nothing else is injected — no
identity/environment/location sections, no `AGENTS.md` standards, no memory snapshot, no skill
index, no workspace folders, no workflow plan and no file/shell tools. You can still **attach
images and files** to any message (see [Complex chats, attachments & inline
screenshots](14-complex-chats.md#attachments-quick-chats-complex-chats-and-tasks)); the
attachments are part of the message, not project context.

Quick chats always run on the **local server** (the backend serving this GUI). There is no
server picker for them: if the default server is a remote one, starting a quick chat creates
it on the local server and switches the default back to local.

## When to use it

- A quick question, translation, wording check, definition — anything that is plain chat.
- A question that needs **current information** (“what’s the latest release of X?”, “find
  reviews of …”): quick chats can search the web and read pages (`web_search` / `web_extract`)
  without loading a repository.
- Trying things out without picking an agent, directory or model override.
- On a phone: a quick chat is one tap away and doesn't touch a project.

If a request turns out to need files, commands, memory or skills, start a **complex chat**
(a quick chat with more tools — the ones you choose in Settings → Chats, no workspace or
task plan) or a normal task instead — the quick-chat prompt tells the model to say so plainly
when something needs a real project task.

## Starting and using a quick chat

Click **⚡ Quick chat** under *New task* in the sidebar (or the same button inside the
collapsed *Quick chats* section). A new conversation opens immediately:

- The header is clean: just the title, with the model picker and the reasoning-effort picker
  on the right (switch provider/model/effort per chat if you like). There are no “Quick chat ·
  no context” or model chips repeating what those pickers already show, and the composer has
  no “No context · just the quick-chat prompt” hint — the empty state (and this page) explains
  the mode.
- The status bar shows the session **cost** for quick chats exactly as for tasks (see
  [Tasks & chat → Session cost](02-tasks-and-chat.md#session-cost)).
- A new quick chat starts with the placeholder title **Quick chat** and is auto-titled from
  your first message (the same auxiliary title model as tasks; renaming it yourself sticks).
  Greetings get a short descriptive title too (for example *Greeting* or the words of the
  message) — the title prompt covers conversations and small talk, not only coding tasks, so
  you never get a refusal like *“No coding task provided”* as a title. The header title takes
  the remaining width of the header, so longer titles fit instead of being squeezed by the
  model/effort pickers.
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
  inlined for the model. See [Complex chats, attachments & inline
  screenshots](14-complex-chats.md#attachments-quick-chats-complex-chats-and-tasks).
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
Web access disabled the quick chat gets no tools and no note.

Edit the prompt in **Settings → Context & learning → Context injection → Quick-chat system
prompt** (the textarea is saved with the rest of the context settings). The prompt is read
fresh for each quick chat, so changes apply immediately to new quick chats; existing quick
chats keep their prompt epoch until you send again after a change (a quick-chat epoch never
drifts, so just start a new one to pick up edits). Configs that stored the old default text
verbatim are upgraded automatically on load.

## What quick chats do *not* do

- **Only** the two web tools: no shell, file reads/writes, `ask_user`, `memory`, `skill_view`
  or workflow tools (`workflow_plan` / `workflow_update`) — the model isn't offered those
  schemas, and a call to them is rejected. `web_search` / `web_extract` are read-only and
  never ask for approval. (Attachments you add to a message still reach the model as message
  content; they do not grant file tools.)
- No memory reads or writes (no snapshot injected, no `memory` tool).
- No workflow plan, no workspace folders, no approvals (and no PR links, Files tab or branch
  info).
- The model is still auto-titled from your first message (unless you renamed it), and usage
  (tokens, cache, cost) is recorded for it like for any task.

For a quick-chat-like conversation with files/shell/MCP tools but no workspace or task
workflow plan, use a [complex chat](14-complex-chats.md); for a full tracked task use
**New task**.
