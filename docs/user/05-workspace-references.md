# 5. Workspace folders, @references & project standards

## Workspace folders (multi-root, no parent folder)

A task can work across **several project folders at once** — e.g. two or three repos that
together form one feature. There is **no parent folder**: every folder you add is a workspace
root, and the Files tab shows exactly the folders in the workspace.

### Adding folders

In the **New task** dialog, use the *Workspace folders* field:

1. Type a path (or click **Browse…**) and press **Enter** / **Add folder** — the folder is
   added as a chip. Repeat for as many folders as you need (chips of recently used folders
   are one-click adds too). Inside the *Browse…* picker the **New folder** button creates a
   folder inline: click it, rename the pre-filled name, press **Enter**, and the picker
   opens the new folder so **Select this folder** adds it to the workspace.
2. The **first** folder is marked **main**: it is the primary folder used for relative paths,
   project standards (`AGENTS.md`) and change tracking/baselines. The other folders are
   additional roots. Removing a chip and re-adding changes which folder is main.
3. If you typed a path and didn't press Enter, **Start task** counts the typed path as a
   folder too — so a single-folder task is just paste + Start.

The task header shows the main folder and `+N` for the other roots. Workspace folders are
chosen when the task is created; for an existing task you can still change the *extra*
folders via the API (`PATCH /api/tasks/{id}` with `extra_dirs` — the task picks the change up
on its next message, starting a new prompt epoch); to replace a parent folder that was
mistakenly added as the main folder, create a new task with the right folders.

Each folder gets a short **name** (its directory name, made unique with `-2`, `-3`… if two
folders share a name). That name is how you address the folder in `@references`.

### What multiple folders change

- **Prompt (Location block)** — the system prompt lists:

  ```
  Working directory: /home/me/work/salfa
  Additional workspace folders:
    - api-server: /home/me/work/api-server
    - docs: /home/me/work/salfa-docs
  ```

  This is the only thing the agent is *told* about them; it can then `read_file`, `shell`,
  etc. inside them (paths are resolved against the working directory, or you can ask it to use
  absolute paths / `../api-server` — the working-directory tools accept any path, the agent is
  told the absolute locations).
- **Files tab** — the root selector above the tree switches between the main root and each
  extra folder; browsing, opening, editing and saving work in all of them.
- **Project search and quick open** cover every root; results from extra roots are shown with
  a `<folder-name>/` prefix (`api-server/src/app.py`), clicking still opens the right file.
- **@references** — reference files in another folder as `@api-server/src/app.py` or
  `@api-server/src/app.py#create_user`.
- **Changes tab / baselines** — track the main folder only. The other workspace folders are
  not snapshotted or diffed per task (use the Review tab or git inside them if you need diffs).
- **`GET /api/tasks/{id}/files|search|file-index|symbols` and `?root=<name>`** on the file
  endpoint are what the GUI uses; adding folders never changes the task's main folder.

## @references in the chat composer

You can point the agent at exact files or functions without copy-pasting code, similar to
GitHub Copilot's `#file`/`#symbol` mentions.

### File references

Type `@` in the composer. A fuzzy picker opens above the input listing files from the whole
workspace (all roots; the same index as quick open):

```
@ app.js
  @src/app.js                         src
  @api-server/src/app.js              api-server
```

Keep typing to filter (`@app` matched `src/app.js`). ↑/↓ move, **Enter** or **Tab** accepts,
Esc closes. The accepted mention stays as plain text `@src/app.js` in your message.

### Symbol references

When the caret sits right after a file mention (or where a file mention ends), type `#` to pick
a function / class / method / type defined in that file:

```
@src/math.js#sub
```

The picker lists symbols from that file (name, kind, line). Type to filter, Enter accepts. A
file mention followed by a space is just a file mention — no space between path and `#`.

Rejected/unknown symbols are still sent as text but flagged in the picker; only existing
symbols produce a reference.

### What the model receives

On send (server-side, in `runtime.expand_references`):

- `@src/app.js` → the message gets a `<referenced-context>` block appended containing the
  file's content (up to 12 000 characters per reference).
- `@src/math.js#sub` → the block contains the exact source block of `sub` (its definition,
  including doc comments immediately above it), with file and line range noted.
- Limits: at most **8 references** and **48 000 characters** total per message. Paths that
  don't exist (or are binary) are skipped silently; a `#symbol` that isn't found is not
  injected (its chip is struck through in the chat, and the token stays as plain text).
- Extra roots: `@api-server/lib.js` resolves to the extra folder named `api-server`.

The chat bubble hides the injected block and shows compact **ref chips** under your message
(`src/math.js`, `src/math.js#sub`, or a struck-through chip for an unresolved symbol). The
expanded text is stored on the message, so the model sees it in later turns too (it is inside
the user message, at the tail of the conversation — prompt caching of the earlier prefix is
not affected).

### Limits and gotchas

- References are resolved relative to the workspace roots by the *server*, not the browser;
  they must exist when the message is sent. Files must be UTF-8 text and reasonably small.
- Mentions inside fenced code blocks still expand if they look like `@path` — avoid writing
  `@something` in a message unless you mean it, or escape by adding a space (`@ xyz`).
- An `@` mention is only recognised at the start of the text or after whitespace, so e-mail
  addresses like `me@example.com` are left alone. Mentions inside code fences still expand.

## Project standards files

Salfa automatically reads project conventions files from the working directory and its
parents (up to 12 directories, nearest first):

- `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.cursorrules`, `SOUL.md` (configurable list in
  Settings → Context & learning → *Standards*).

Every matching file found on the way up is included, nearest first, labelled with its relative
path; the same file reached twice is only included once. Their contents are injected into the
system prompt as **Project standards** (each file up to 12 000 characters, 30 000 total,
truncated with an explicit marker). This is how you make an agent follow a repository's rules
(style, test commands, do-not-touch paths) without repeating them in every prompt.

- Toggle: Settings → Context & learning → *Standards enabled* (and the *Project standards*
  context-injection switch).
- They are read at **prompt-epoch** time: edit `AGENTS.md`, then press **Reload context** on a
  running task (or simply start a new task) to pick it up.
- Extra workspace folders do not contribute standards files — only the working directory tree.
- Quick chats never load standards. Complex chats have no workspace either, so they load no
  project standards (memory and skills still apply); tasks load everything.
