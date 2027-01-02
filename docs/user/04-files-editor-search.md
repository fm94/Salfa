# 4. Files, editor, search & review

The task view has three tabs that work on files: **Files** (browse/edit/search), **Changes**
(review what this task changed) and **Review** (inspect any git repository: branches, working
copy, stashes, commits).

## The Files tab

### The tree and the workspace root

The left panel is a lazy file tree of the task's working directory. With
[workspace folders](05-workspace-references.md) added, a **root selector** appears above the
tree so you can switch between the main directory and each extra folder.

- Click a folder to expand/collapse (loaded on demand).
- Click a file to open it as a **tab**. Files the task has changed carry a small marker; the
  tree does not update while you type in the editor until you save.
- **The tree always follows the active file**: opening a file (from the tree, a tab, quick
  open, search or the Changes tab) expands its folders, scrolls its row into view and
  highlights it, so neighbouring files are right there in the tree while you read.
- Hidden/noisy folders (`.git`, `node_modules`, `dist`, `build`, `.venv`, caches, …) are
  skipped by the tree, search and quick open.
- Use the refresh button to re-read the tree (it also auto-refreshes when tools change files).
- **Instant reloads** — directory listings come back without waiting for the task's changed-file
  diff (change markers refresh in the background), and the last tree plus recently opened
  files are kept in memory for the session, so switching Chat ↔ Files or returning to a
  folder paints immediately and then revalidates in the background. Deep/large folders open
  with a single `scandir` pass instead of extra per-entry stats; the refresh button discards
  the cached tree and files.
- **Right-click a file** for a context menu: **Rename…** (inline dialog, keeps the folder),
  **Duplicate** (creates a unique `<name> copy` sibling), **Copy path** (absolute path),
  **Copy contents** (text files) and **Delete** (asks for confirmation, removes the file from
  disk, closes its tab and updates open tabs on rename/delete). Every operation is confined to
  the workspace folder and refreshes the tree and change list.

### File tabs

Every file you open stays open as a **tab** in a strip above the editor (per task, kept while
you switch between Chat and Files in the same session):

- Click a tab to switch to that file; the tree highlights it and scrolls to it. Files from
  other workspace folders show a small root badge and switch the tree root when activated.
- Each tab remembers its own **Code/Diff** mode and its own **unsaved draft**: edit a file,
  jump to another tab, come back — your edits are still there (a dot on the tab shows which
  tabs have unsaved edits; **Unsaved** badge + Save apply to the active tab).
- Close a tab with its **✕** (or a middle-click). Closing the active tab activates the one to
  its right (or left); closing the last tab returns to the “Pick a file to open” view.
- Tabs live for the session only — a page reload starts with no open files, and drafts are
  not persisted (save before reloading the page).

### Viewing and editing

Opening a text file shows it in a CodeMirror editor with VS Code-like colours:

- **Code / Diff toggle** — for files changed by the task you can view the unified diff
  instead of the source.
- **Edit** — click into the editor and type. Changes are local until you **Save**
  (`Ctrl+S` / `Cmd+S`). An orange **Unsaved** badge appears while there are unsaved edits;
  the toolbar offers **Discard** (revert your edits) and **Reload** (re-read from disk, also
  undo unsaved edits).
- If the file changed on disk since you opened it (the agent or another tool wrote it), a
  banner warns you; reload to see the new content before saving over it.
- Markdown files open in a rendered preview by default; switch to code mode to edit them.
- **Image files** (PNG, JPEG, GIF, WebP, BMP, AVIF, SVG, ICO) show an inline preview instead
  of a binary placeholder — click the image to open it in a new tab. Other binary files and
  files larger than ~2 MB are shown read-only (or refused) — edit them with other tools.
- Saving writes directly to the working directory (and the next tool call or change scan sees
  it). Editing in the GUI is not tracked by the approval system — you are the user.

### Searching

All three shortcuts match VS Code:

| Shortcut | Action |
| --- | --- |
| `Ctrl+F` | **Find in the current file** — CodeMirror search panel with match count, next/previous, replace (when editing) |
| `Ctrl+Shift+F` | **Search the whole project** — right-hand panel |
| `Ctrl+Shift+P` | **Quick open** — fuzzy file-name palette |

**Ctrl+Shift+F (project search)** opens a search panel over all workspace folders:

- Type text (or a regex with `.*` enabled) and press Enter. Toggles: `Aa` case-sensitive,
  `ab` whole word, `.*` regular expression.
- Results are grouped by file with line numbers and a snippet; the summary shows the number of
  matches and files (up to 200 matches by default, 500 max).
- Click a result to jump straight to that file and line — the editor opens, switches to code
  mode if needed, scrolls to the line and highlights it. Results from another workspace
  folder also switch the tree's root selector. The Files tab's root switcher lists exactly the
  task's workspace folders — never their parent directory.
- Search skips `.git`, `node_modules`, `__pycache__`, virtualenvs, `dist`/`build`, caches and
  files larger than 1.5 MB; binary files are skipped.

**Ctrl+Shift+P (quick open)** lists every file path in the workspace (first 20 000). Type any
part of the path — characters must appear in order but not contiguously (`srchrs` matches
`src/search_files.ts`). Arrow keys move, Enter opens the file in the Files tab.

`Ctrl+F` only opens the in-file search when the editor has focus; everywhere else in the task
view it forwards to the Files tab's file search (switching to code mode if the file was showing
a diff or preview). `Esc` closes any of the panels.

## The Changes tab

Everything the task (and you through its tools) changed in the main working directory since
the task was created is listed here, independent of whether the directory is a git repository:

- **How it works** — when the task is created, Salfa takes a *baseline* of the working
  directory **as it is at that moment**: for git repositories it writes a throwaway git index
  of the whole working tree with `git add -A` (so untracked and uncommitted files that already
  existed are part of the baseline), and for plain folders it stores a snapshot of the files.
  The baseline stays fixed for the task's lifetime, so “changes” always means “different from
  what the directory looked like when the task started”.
- **File list on the left, full file on the right** — like the Files tab: the left panel lists
  every changed file with its status letter (modified / added / deleted / renamed), `+/-` line
  counts and the number of pending hunks. Click a file to select it.
- **Whole file with hunks inline** — the right panel shows the complete current file with line
  numbers and each pending hunk embedded at its position (VS Code style): the hunk header stays
  pinned while you scroll through it, removed lines appear in red, added lines in green, and
  untouched parts of the file are shown as normal context lines so you see the change in its
  real surroundings. Lines belonging to already-accepted hunks appear as ordinary lines.
- **Per hunk:** *Accept* marks the hunk as reviewed and hides it from the pending list (the
  working file is not changed — accepting means “this change is fine”). *Reject* reverse-applies
  the hunk to the working file, restoring the baseline content for that hunk. Rejected hunks
  disappear from pending changes and the file on disk is modified accordingly.
- **Per file:** the header of the selected file has *Accept file* / *Reject file* (reject
  restores the file to its exact baseline; a file that did not exist at the baseline gets
  deleted). *Accept all files* sits in the top bar.
- Clicking a file in a chat changes card selects that file here and scrolls to its first hunk.
  Deleted files show their removed lines; binary files and files larger than 600 KB show a note
  (the hunks still cover the whole diff). If a connected server doesn't send the file text
  (older Salfa versions), the GUI loads the whole file through the Files API automatically.
- Accepted/rejected hunks are remembered per task in the database, so their state survives a
  restart. New edits after that appear as fresh hunks.
- While the agent works, this view refreshes automatically after write/edit/shell tool calls.

## The Review tab

The Review tab is a git inspector, independent of the task's change tracking. At the top you
pick one of the folders loaded into this task (the primary working directory plus its extra
workspace folders); the dropdown lists **only those task folders**, never recent locations,
and there is no arbitrary folder browser here:

- **Status** — branch, HEAD commit, dirty flag, number of changed files.
- **Working copy** — files changed in the working tree or index vs `HEAD`, each with its diff;
  click a file to see the unified diff.
- **Compare branches** — pick two branches (*base* and *compare*); the tab lists the files
  that differ between them and shows the diff of the selected file (merge-base aware
  three-dot style comparison for a branch pair, or the plain tree diff — the list is the set
  of files that changed).
- **Stashes** — all stash entries (`stash@{n}` with message and date); expand one to see its
  diff.
- **Commits** — the recent history of the current branch; click a commit to see the files it
  touched and their diffs.

The Review tab is read-only: it never stages, commits, stashes or checks anything out. It is
for looking around before/after the agent works — the Changes tab remains the place where you
review and accept *this task's* edits. For a non-git directory the Review tab reports that the
folder is not a git repository and stays disabled.

## Tips

- Keep the task's working directory at the repository root when you want the Review tab to
  show the whole repo by default; use workspace folders for sibling repositories.
- Quick open and project search always cover **all** workspace folders of the task, while the
  Changes tab tracks the main working directory only.
- The Files tab can edit anything inside the workspace folders (text files up to 2 MB);
  changes are saved on `Ctrl+S` only — closing the browser tab discards unsaved edits.
