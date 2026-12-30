# 14. Complex chats, attachments & inline screenshots

Salfa has **three conversation modes**:

| Mode | Workspace | Tools | Task extras |
| --- | --- | --- | --- |
| **Quick chat** | none | always `web_search` + `web_extract` (while Web access is on) | none |
| **Complex chat** | one or more project folders | the tools you select in **Settings → Chats** (default: all 11 non-workflow built-ins) | none — no workflow plan, PR links, Changes/Review tabs or change gate |
| **Task** | one or more project folders | its agent's tools + `workflow_plan` / `workflow_update` | workflow plan, change review, PR links, task states |

All three modes support **image and file attachments** on messages, and all three render
**inline images** (including screenshots produced by the agent) in the transcript.

## Complex chats

A complex chat sits between a quick chat and a task: it is a normal project conversation
with files, shell and web tools, but without the task machinery (no workflow plan, no
hunk-review gate, no PR tracking). Use it for exploration, reading code, small edits or
long-running Q&A that should not be tracked as a task.

- Start one from **Complex chat** under *New task* in the sidebar (on a phone: the
  **Complex chat** button on the home screen). The dialog asks for at least one workspace
  folder — the tools that touch files act inside those folders. Pick agent, provider/model,
  approval mode and an optional title just like for a task.
- In the sidebar complex chats live in their own **Complex chats** section between Quick
  chats and Tasks; the item shows the model and a different icon so the three kinds are easy
  to tell apart. Deleting asks *Delete this complex chat?*.
- The header shows a **Complex chat** chip, the workspace folder(s), the agent, model/effort
  pickers, the approval pill (writes and shell commands still ask according to the approval
  mode), **Reload context / Compact / Learn now** and the state pill. There is no PR button.
- Tabs are **Chat**, **Files** and — while debug capture is on — **Debug**. Changes, Review
  and Workflow belong to tasks only.
- `@file`, `@file#symbol` references work exactly as in tasks. The status-bar branch segment
  lists the workspace folders' current branches.

### Choosing the tools for complex chats

Open **Settings → Chats**. The list shows every built-in tool except the task-only workflow
tools (`workflow_plan` / `workflow_update`), with its description. Tick the tools complex
chats may use and press **Save chat tools**.

- Default: all 11 tools selected — `shell`, `read_file`, `write_file`, `edit_file`, `grep`,
  `glob`, `ask_user`, `memory`, `skill_view`, `web_search`, `web_extract`.
- Saved under `chat.tools` in `config.yaml`. Unknown names, workflow tools and duplicates are
  dropped when the config is loaded or saved.
- The selection is filtered further by each agent's own tool allowlist and by **Web access**
  (`web.enabled` removes `web_search` / `web_extract`).
- Changes apply to **new** complex chats immediately; for an existing complex chat press
  **Reload context** to rebuild its prompt epoch with the new tool list. Until then a call to
  a tool that is not in the saved selection is refused with an explanatory tool result.
- Quick chats are unaffected: they always get only the web tools. Regular tasks keep their
  agent tools plus the workflow tools — the complex-chat selection never narrows a task.

## Attachments (quick chats, complex chats and tasks)

Every composer has a **paperclip** button (left of Queue/Steer). You can also **paste**
images from the clipboard or **drag and drop** files onto the composer. Up to **8 files**
per message, **25 MB** each and **40 MB** total; the message can be attachment-only (no
text). Attachments are uploaded when you pick them and sent with the message.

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
