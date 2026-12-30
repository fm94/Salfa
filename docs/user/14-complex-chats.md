# 14. Complex chats, attachments & inline screenshots

Salfa has **three conversation modes**:

| Mode | Workspace | Tools | Task extras |
| --- | --- | --- | --- |
| **Quick chat** | none | always `web_search` + `web_extract` (while Web access is on) | none |
| **Complex chat** | none — quick-chat-like | the tools you select in **Settings → Chats** (default: all 11 non-workflow built-ins) | none — no tabs, workflow plan, PR links or change gate |
| **Task** | one or more project folders | its agent's tools + `workflow_plan` / `workflow_update` | workflow plan, change review, PR links, task states |

All three modes support **image and file attachments** on messages, and all three render
**inline images** (including screenshots produced by the agent) in the transcript.

## Complex chats

A complex chat is **basically a quick chat with more tools**: same lightweight, tab-free
chat view, but instead of only web search it can use the tools chosen in
**Settings → Chats** — reading and writing files, running shell commands, searching the web,
loading skills and calling MCP/custom tools. There is **no project workspace**, no task
plan, no change tracking and no review gate; use a normal task when you want those.

- Start one with **Complex chat** under *New task* in the sidebar (on a phone: the
  **Complex chat** button on the home screen). It opens **immediately**, like a quick chat:
  no dialog, no folders to pick, always the local server. The placeholder title *New chat*
  is auto-titled from your first message.
- In the sidebar complex chats live in their own **Complex chats** section between Quick
  chats and Tasks; the item shows the model and a different icon so the three kinds are easy
  to tell apart. Deleting asks *Delete this complex chat?* and removes only the conversation
  and its attachments — nothing on disk is touched.
- The view is the same simple chat view as a quick chat: no tab bar (only **Chat**, plus
  **Debug** while debug capture is on), no workspace chips, no Files/Changes/Review/Workflow
  tabs, no PR button and no Reload/Compact/Learn buttons. The header has the editable title,
  model/effort pickers, the approval pill (writes and shell commands still ask according to
  the approval mode) and the state pill.
- **File tools without a workspace:** shell commands start in your home folder; file tools
  resolve relative paths against your home folder and accept **absolute paths (and `~/…`)**.
  `grep`/`glob` search your home folder when you omit a path, so pass a path when you can.
  Writes, edits and shell commands still go through the approval policy.
- **MCP servers and custom tools** are reached through the `salfa` CLI shell bridge
  (`salfa tool list`, `salfa tool schema <name>`, `salfa tool call <name> '<json>'`) when
  the `shell` tool is enabled; they obey the agent's MCP/custom-tool allowlists and the same
  approval policy. Skills load with `skill_view` (`salfa skill list` / `view` work through
  the shell too).
- `@file` references are task-only (there is no workspace index in a complex chat); attach
  files or use absolute paths instead. `#symbol` mentions are task-only too.

### Choosing the tools for complex chats

Open **Settings → Chats**. The list shows every built-in tool except the task-only workflow
tools (`workflow_plan` / `workflow_update`), with its description. Tick the tools complex
chats may use and press **Save chat tools**.

- Default: all 11 tools selected — `shell`, `read_file`, `write_file`, `edit_file`, `grep`,
  `glob`, `ask_user`, `memory`, `skill_view`, `web_search`, `web_extract`.
- Saved under `chat.tools` in `config.yaml`. Unknown names, workflow tools and duplicates are
  dropped when the config is loaded or saved.
- The selection is filtered further by each agent's own tool allowlist and by **Web access**
  (`web.enabled` removes `web_search` / `web_extract`). MCP/custom tools are not separate
  entries in this list — they run through the shell bridge, so keep `shell` enabled if you
  want them.
- Changes apply to **new** complex chats immediately. Existing complex chats keep the tool
  list frozen in their prompt epoch; a call to a tool that is not in the saved selection is
  refused with an explanatory tool result. Start a new complex chat after changing the list
  if you need different tools.
- Quick chats are unaffected: they always get only the web tools. Regular tasks keep their
  agent tools plus the workflow tools — the complex-chat selection never narrows a task.

## Attachments (quick chats, complex chats and tasks)

Every composer has a **paperclip** button (left of Queue/Steer). Clicking it opens a small
menu with two choices:

- **Insert image** — opens the file picker filtered to images (`image/*`);
- **Insert file** — opens the file picker for any file.

You can also **paste** images from the clipboard or **drag and drop** files onto the
composer. Up to **8 files** per message, **25 MB** each and **40 MB** total; the message can
be attachment-only (no text). Attachments are uploaded when you pick them and sent with the
message.

- **Images** (PNG, JPEG, GIF, WebP, BMP; detected by magic bytes): shown as thumbnails in
  the composer and under your user bubble. For the model they become native multimodal
  content parts in the format each provider expects: OpenAI-compatible `image_url` data
  URLs, Anthropic base64 `image` blocks, and Responses `input_image` parts. The newest
  **3** user images in the active history are sent natively; older images keep a text
  hint so requests stay bounded.
- **Text and code files** (`.txt`, `.md`, `.json`, `.csv`, `.yaml`, code extensions, …):
  their contents are extracted (up to 120 000 chars) and appended to the stored user
  message inside an `<attachments>` block, so the model sees the file text directly. The
  bubble shows a download chip instead of the raw block.
- **PDFs** are text-extracted when `pypdf`/`PyPDF2` is installed in the backend venv; **Word /
  PowerPoint / Excel (`.docx`/`.pptx`/`.xlsx`)** text is extracted from their XML. Other
  binary files cannot be inlined — the model receives a note with the stored file path (file
  and shell tools can still read it in complex chats and tasks).
- The system prompt tells the agent that file tools accept absolute paths in complex chats
  and that MCP/custom tools are called through the shell bridge; the approval mode still
  applies to writes, edits and shell commands.
- Each attachment is stored under `<SALFA_HOME>/attachments/<task-id>/<attachment-id>.<ext>`
  with POSIX mode `0600`; the original filename is metadata only. Blobs are served through
  the authenticated `GET /api/attachments/{id}` route (inline by default, `?download=1` to
  download). Deleting a conversation removes its attachment files. Use the **×** on a
  pending attachment to remove it before sending (its upload is deleted).
- Attachments travel with queued/steered messages too; an attachment can be sent only once
  (reusing its id returns an error).

**Model capability note:** images are always sent natively; if the selected model/provider
does not accept image input, the provider returns its error for that request (text
attachments still work). File text extraction does not depend on model vision support.

## Inline images & screenshots

The agent is instructed to include a line `MEDIA:/absolute/path/to/image.png` in its final
answer whenever it creates or inspects an image that matters to you (screenshots, charts,
rendered diagrams). Salfa also recognises:

- `MEDIA:` lines and local Markdown image links `![alt](/path/to/image.png)` in assistant
  text;
- JSON tool results with `image_path` or `screenshot_path` (and `image` / `image_url` when a
  local path), or a tool result line containing a local image path.

When such a reference points to a real PNG/JPEG/GIF/WebP/BMP file, Salfa copies it into the
task's attachment storage, records it in the message metadata (`meta.images`), and the GUI
renders the image inline under the answer or tool card (click to open full size). The
`MEDIA:` line and the duplicate local markdown link are hidden from the transcript; remote
Markdown images (`https://…`) still render as images. Failed tool results are never
harvested, and quick chats only serve generated images that already live in their own task
attachment storage.

## Sidebar connection chip

The bottom-left server chip shows:

- **Live · &lt;server&gt;** — REST API reachable and the live WebSocket is connected;
- **Connected · &lt;server&gt;** — REST API reachable while the WebSocket is still
  connecting/reconnecting (the chip tooltip says so);
- **Reconnecting… · &lt;server&gt;** — the backend cannot be reached over REST.

Switching servers used to let the old WebSocket's close event mark the new connection as
dropped, leaving the chip stuck on *Reconnecting…* even though the server was healthy; the
client now detaches the old socket's handlers and ignores its late events. The connection
dot is green whenever REST is connected.
