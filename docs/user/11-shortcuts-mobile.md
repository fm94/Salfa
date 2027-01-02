# 11. Keyboard shortcuts & the phone UI

## Keyboard shortcuts

`Ctrl` means `Cmd` (⌘) on macOS.

### Global

| Keys | Action |
| --- | --- |
| `Esc` | Close the open modal, popup (quick open, mentions), search panel |
| `Ctrl+Shift+F` | Search text across the whole workspace (task view; opens the Files tab) |
| `Ctrl+Shift+P` | Quick open — fuzzy file finder (task view) |
| `Ctrl+F` | Find in the current file; when the editor isn't focused it jumps to the Files tab's search for the open file |
| `Ctrl+S` | Save the file being edited (editor focused) |

`Ctrl` means `Cmd` (⌘) on macOS.

### Task view

| Keys | Action |
| --- | --- |
| `Enter` | Send the message (or accept the highlighted `@` mention / `#` symbol) |
| `Shift+Enter` | New line in the composer |
| `@…` | Open the file mention picker in the composer; `#…` after a file selects a symbol |
| `↑` / `↓` | Move through mention / quick-open suggestions |
| `Tab` | Accept the highlighted mention suggestion |
| `Ctrl+F` | Find in the current file (when the editor is focused) — otherwise opens the Files tab's search panel |
| `Ctrl+S` | Save the file being edited (when the editor is focused) |
| `Ctrl+Shift+F` | Search text across the whole workspace (opens the Files tab) |
| `Ctrl+Shift+P` | Quick open — fuzzy file finder |
| `Esc` | Close search / quick open / mention popup |

In the search panel: `Enter` next match, `Shift+Enter` previous, `Esc` close; the
replace field appears when the file is editable.

## Using Salfa on a phone / tablet

The GUI is responsive; below **860 px** width it switches to a phone layout:

- **Home is the task list** — opening Salfa on a phone never drops you straight into a task.
  The home screen is clean: **New task** and **Quick chat** buttons, a search box, then a
  **Quick chats** section and a **Tasks** section (title, working / needs-you state or time,
  unread/busy dot). Tap a row to open that conversation.
- **Pages behind one icon** — the desktop sidebar (and its Tools, MCP servers, Agents, Skills,
  Memory & learning, Settings list) is not shown on phones. Tap the **grid icon** at the top
  right of the home screen to open the *Pages* sheet and jump to one of them instead.
- **Top bar inside a view** — a **← back** button and the current view/task title. The back
  button always returns to the home list; there is no drawer to learn.
- **Task view** — header with title and workspace info; the tab bar scrolls horizontally when
  there are several tabs; chat messages use the full width; the composer sits above the
  keyboard with a 16 px input (so iOS does not zoom), the **Queue | Steer** toggle, stop and
  send buttons; `@` mentions open as a sheet above the input.
- **Approvals and questions** appear inline in the chat with large tap targets; you can allow,
  always-allow or deny with a reason right from the phone.
- **Files / Changes / Review / Workflow** — the panels stack vertically (tree or list on top,
  preview below), the Workflow palette becomes a horizontal strip / collapsible list, and
  tables/wide code scroll horizontally inside their own containers. Editing files works
  (CodeMirror is touch-friendly); use the Save button — `Ctrl+S` doesn't exist on a phone.
- **Modals** (new task, settings forms, providers) fit the viewport and scroll internally.
- **Quick chat** is the fastest way to use Salfa on a phone: Home → ⚡ Quick chat → type.
  Attachments work in every mode.

### Connecting a phone to your computer

1. On the computer start Salfa listening on all interfaces: `salfa serve --host 0.0.0.0`
   (or `./scripts/run.sh --host 0.0.0.0`). Note the **token** in the banner
   (`~/.salfa/token`).
2. On the phone (same Wi-Fi / LAN / VPN), open `https://<computer-ip>:8788`. Non-loopback
   hosts are served over HTTPS automatically with a local CA, so the first visit shows a
   certificate warning: choose “Show details” → “visit this website”, open
   `https://<computer-ip>:8788/tls`, download and trust the **Salfa Local CA** once (Settings →
   Profile Downloaded → Install; then Settings → General → About → Certificate Trust
   Settings → enable full trust). Reload `https://<computer-ip>:8788/`: the sign-in screen
   asks for the token — paste it once, the browser stores it. Dictation and the microphone now
   work on the phone and on a Mac browser directly (no tunnel needed).
   If you front Salfa with your own HTTPS reverse proxy, run `salfa serve --host 0.0.0.0 --http`
   (or set `server.https: false`) and use a certificate the devices already trust.
3. The backend must be reachable through your firewall for port 8788 (and keep the computer
   awake). Only expose it on networks you trust — the token grants shell access to your
   projects.

### Tips

- Add the GUI to the home screen for a full-screen, app-like experience.
- Rotate to landscape for the Files and Review tabs — wider diffs.
- The status bar is still visible on the task view; it wraps to fit narrow screens.
