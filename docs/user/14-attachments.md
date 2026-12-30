# 14. Attachments & inline screenshots

Salfa has **two conversation modes**:

| Mode | Workspace | Tools | Task extras |
| --- | --- | --- | --- |
| **Quick chat** | none | always `web_search` + `web_extract` (while Web access is on) | none |
| **Task** | one or more project folders | its agent's tools + `workflow_plan` / `workflow_update` | workflow plan, change review, PR links, task states |

Both modes support **image and file attachments** on messages, and both render **inline
images** (including screenshots produced by the agent) in the transcript.

## Attachments (quick chats and tasks)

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
  and shell tools can still read it in tasks).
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
