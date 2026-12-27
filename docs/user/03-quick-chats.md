# 3. Quick chats

A **quick chat** is a task with no context and no tools: the model receives *only* the
quick-chat system prompt plus the conversation itself. Nothing else is injected — no
identity/environment/location sections, no `AGENTS.md` standards, no memory snapshot, no skill
index, no workspace folders, no workflow plan and no tool definitions.

## When to use it

- A quick question, translation, wording check, definition — anything that is plain chat.
- Trying things out without picking an agent, directory or model override.
- On a phone: a quick chat is one tap away and doesn't touch a project.

If a request turns out to need files or commands (or you want project standards/memory to
apply), start a normal task instead — the quick-chat prompt tells the model to say so plainly
when something needs a real task.

## Starting and using a quick chat

Click **⚡ Quick chat** under *New task* in the sidebar (or the same button inside the
collapsed *Quick chats* section). A new conversation opens immediately:

- The header shows **Quick chat · no context** and the model picker (switch provider/model per
  chat if you like).
- There are no Files / Changes / Review / Workflow tabs, no approval pill, no *Reload context*,
  *Compact* or *Learn now* buttons.
- The empty state explains the mode. Just type and press Enter (or the send button).
- While a quick chat is working, the composer shows **Queue | Steer** exactly like a task; on a
  phone the same drawer + chat layout applies.

Quick chats are listed in a separate **Quick chats** section of the sidebar, newest first.
They can be renamed by clicking the title and deleted like any task.

## What the model sees

Only `settings.context.quick_chat_prompt`. The default is:

> You are Salfa in quick-chat mode: a concise, helpful assistant. You have no tools, no files
> and no project workspace in this conversation — answer directly from the conversation and
> your knowledge. Say so plainly if something needs a real project task (with files and tools)
> to be done.

Edit it in **Settings → Context & learning → Context injection → Quick-chat system prompt**
(the textarea is saved with the rest of the context settings). The prompt is read fresh for
each quick chat, so changes apply immediately to new quick chats; existing quick chats keep
their prompt epoch until you send again after a change (a quick-chat epoch never drifts, so
just start a new one to pick up edits).

## What quick chats do *not* do

- No tools at all: no shell, file reads/writes, `ask_user`, `memory`, `skill_view`,
  `web_search`, `web_extract` or `workflow_complete` — the model isn't offered any tool
  schemas, and a hallucinated tool call is rejected as unknown.
- No memory reads or writes (no snapshot injected, no `memory` tool) and no learning
  reflection is scheduled after a quick chat turn.
- No workflow binding, no workspace folders, no approvals.
- The model is still auto-titled from your first message (unless you renamed it), and usage
  (tokens, cache, cost) is recorded for it like for any task.

That's the whole feature — a deliberately minimal mode that behaves like a plain chat.
