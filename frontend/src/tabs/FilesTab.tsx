/* Files tab: lazy directory tree, multi-tab editable file viewer (CodeMirror), diff mode for
   changed files, project-wide text search (Ctrl+Shift+F), jump-to-line from results and
   "reveal the open file in the tree" so neighbouring files stay visible. */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  ChevronDown, ChevronRight, ClipboardCopy, Copy, File as FileIcon, FileCode2, Folder, FolderOpen, GitCompareArrows, Link2, Loader2, Pencil, RefreshCw,
  Save, Search, Trash2, Undo2, WrapText, X,
} from 'lucide-react';
import { api } from '../lib/api';
import { copyText } from '../lib/clipboard';
import { cls, fmtTokens, parseErrorText } from '../lib/format';
import { languageLabel } from '../lib/langs';
import { emptyDetail, useStore, type DetailState, type OpenFileTab } from '../lib/store';
import type { DiffFile, Hunk, SearchResponse, Task } from '../lib/types';
import { CodeView, type CodeViewHandle } from '../components/CodeView';
import { DiffView, statusLetter } from '../components/DiffView';
import { Button, EmptyState, Field, InlineError, Input, Modal, Segmented } from '../components/ui';

interface Entry { name: string; path: string; type: 'dir' | 'file'; size?: number; changed?: boolean }
interface FileData { path: string; content: string; size: number; mime?: string; binary: boolean; truncated: boolean }

const IMAGE_EXT = /\.(png|jpe?g|gif|webp|bmp|avif|svg|ico)$/i;
function isImageFile(file: FileData | null): boolean {
  if (!file) return false;
  return String(file.mime || '').toLowerCase().startsWith('image/') || IMAGE_EXT.test(file.path);
}

/* Module-level caches survive Files tab unmount/remount (switching tabs or tasks): the tree
   and recently opened files paint immediately, then revalidate in the background. */
interface TreeSnapshot {
  rootEntries: Entry[];
  children: Record<string, Entry[]>;
  expanded: Record<string, boolean>;
}
const TREE_CACHE = new Map<string, TreeSnapshot>();
const FILE_CACHE = new Map<string, FileData>();
const TREE_CACHE_MAX = 8;
const FILE_CACHE_MAX = 32;
const FILE_CACHE_TOTAL_CHARS = 8_000_000;
let fileCacheChars = 0;
const treeCacheKey = (taskId: string, root: string) => `${taskId}\u0000${root}`;
const fileCacheKey = (taskId: string, root: string, path: string) => `${taskId}\u0000${root}\u0000${path}`;
function cacheSet<T>(cache: Map<string, T>, key: string, value: T, max: number) {
  cache.delete(key);
  cache.set(key, value);
  while (cache.size > max) {
    const oldest = cache.keys().next().value;
    if (oldest === undefined) break;
    cache.delete(oldest);
  }
}
function fileCacheSet(key: string, value: FileData) {
  const prev = FILE_CACHE.get(key);
  if (prev) {
    fileCacheChars -= prev.content.length;
    FILE_CACHE.delete(key);
  }
  FILE_CACHE.set(key, value);
  fileCacheChars += value.content.length;
  while (FILE_CACHE.size > FILE_CACHE_MAX || (fileCacheChars > FILE_CACHE_TOTAL_CHARS && FILE_CACHE.size > 1)) {
    const oldest = FILE_CACHE.keys().next().value;
    if (oldest === undefined || oldest === key) break;
    const evicted = FILE_CACHE.get(oldest);
    if (evicted) fileCacheChars -= evicted.content.length;
    FILE_CACHE.delete(oldest);
  }
}
function fileCacheDelete(key: string) {
  const prev = FILE_CACHE.get(key);
  if (!prev) return;
  fileCacheChars -= prev.content.length;
  FILE_CACHE.delete(key);
}
function clearTaskFileCache(taskId: string) {
  const prefix = `${taskId}\u0000`;
  for (const key of Array.from(FILE_CACHE.keys())) {
    if (key.startsWith(prefix)) fileCacheDelete(key);
  }
}

export interface FilesIntent { kind: 'search' | 'find'; nonce: number }

const TREE_INDENT = 14;
const tabKey = (root: string, path: string) => `${root}\u0000${path}`;

function without<T>(rec: Record<string, T>, k: string): Record<string, T> {
  if (!(k in rec)) return rec;
  const copy = { ...rec };
  delete copy[k];
  return copy;
}

function TreeRow({ entry, depth, expanded, children, onToggle, onOpen, activePath, changed, onContextMenu }: {
  entry: Entry; depth: number; expanded: boolean; children?: Entry[]; onToggle: (e: Entry) => void; onOpen: (e: Entry) => void;
  activePath: string; changed?: DiffFile; onContextMenu?: (e: React.MouseEvent, entry: Entry) => void;
}) {
  const isDir = entry.type === 'dir';
  const st = changed ? statusLetter(changed.status) : null;
  const active = !isDir && entry.path === activePath;
  return (
    <>
      <button
        type="button"
        className={cls('tree-row', active && 'is-active')}
        style={{ paddingLeft: 8 + depth * TREE_INDENT }}
        onClick={() => (isDir ? onToggle(entry) : onOpen(entry))}
        onContextMenu={(e) => {
          if (isDir || !onContextMenu) return;
          e.preventDefault();
          e.stopPropagation();
          onContextMenu(e, entry);
        }}
        data-testid={isDir ? 'tree-dir' : 'tree-file'} data-path={entry.path} data-name={entry.name}
        data-active={active ? '1' : '0'}
        title={entry.path}
      >
        <span className="tree-row__chev">
          {isDir ? (expanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />) : null}
        </span>
        {isDir ? (expanded ? <FolderOpen size={14} className="tree-row__icon tree-row__icon--dir" /> : <Folder size={14} className="tree-row__icon tree-row__icon--dir" />) : <FileCode2 size={14} className="tree-row__icon" />}
        <span className="tree-row__name truncate">{entry.name}</span>
        {st && <span className={cls('dfile__status', `tone-${st.tone}`)}>{st.letter}</span>}
        {!st && entry.changed && !isDir && <span className="tree-row__dot" />}
      </button>
      {isDir && expanded && children && (
        children.length === 0 ? (
          <div className="tree-empty" style={{ paddingLeft: 26 + depth * TREE_INDENT }}>(empty)</div>
        ) : (
          children.map((c) => (
            <TreeRow
              key={c.path} entry={c} depth={depth + 1} expanded={!!(c as any)._open} children={(c as any)._children}
              onToggle={onToggle} onOpen={onOpen} activePath={activePath} changed={c.type === 'file' ? (c as any)._changed : undefined}
              onContextMenu={onContextMenu}
            />
          ))
        )
      )}
    </>
  );
}

export function FilesTab({ task, detail, intent }: { task: Task; detail: DetailState; intent?: FilesIntent | null }) {
  const patchDetail = useStore((s) => s.patchDetail);
  const fetchChanges = useStore((s) => s.fetchChanges);
  const toast = useStore((s) => s.toast);
  // tree state (local `root` = the folder currently shown in the tree); seed from the
  // module-level cache so returning to the Files tab is instant instead of a spinner.
  const initialTree = TREE_CACHE.get(treeCacheKey(task.id, '')) || null;
  const [rootEntries, setRootEntries] = useState<Entry[] | null>(initialTree?.rootEntries ?? null);
  const [children, setChildren] = useState<Record<string, Entry[]>>(initialTree?.children ?? {});
  const [expanded, setExpanded] = useState<Record<string, boolean>>(initialTree?.expanded ?? { '': true });
  const [treeError, setTreeError] = useState('');
  const [root, setRoot] = useState('');
  // editor state (per open tab → `drafts[key]` holds the unsaved buffer of that file)
  const [file, setFile] = useState<FileData | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [diskChanged, setDiskChanged] = useState<Record<string, boolean>>({});
  const [fileLoading, setFileLoading] = useState(false);
  const [fileError, setFileError] = useState('');
  const [imageUrl, setImageUrl] = useState<string | null>(null);
  const [imageLoading, setImageLoading] = useState(false);
  const [imageError, setImageError] = useState('');
  const [saving, setSaving] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);
  const [panel, setPanel] = useState<'tree' | 'search'>('tree');
  // project search
  const [q, setQ] = useState('');
  const [optCase, setOptCase] = useState(false);
  const [optWord, setOptWord] = useState(false);
  const [optRegex, setOptRegex] = useState(false);
  const [results, setResults] = useState<SearchResponse | null>(null);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState('');
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [focusTick, setFocusTick] = useState(0);
  const [ctxMenu, setCtxMenu] = useState<{ entry: Entry; root: string; x: number; y: number } | null>(null);
  const [renameTarget, setRenameTarget] = useState<{ entry: Entry; root: string } | null>(null);
  const [renameName, setRenameName] = useState('');
  const [renameBusy, setRenameBusy] = useState(false);
  const [renameError, setRenameError] = useState('');
  const [deleteTarget, setDeleteTarget] = useState<{ entry: Entry; root: string } | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const searchInputRef = useRef<HTMLInputElement>(null);
  // editor plumbing
  const codeRef = useRef<CodeViewHandle>(null);
  const treeBodyRef = useRef<HTMLDivElement>(null);
  const [goto, setGoto] = useState<{ path: string; line: number; nonce: number; root?: string } | null>(null);
  const [wantSearch, setWantSearch] = useState(0);
  const draftsRef = useRef(drafts);
  draftsRef.current = drafts;
  const expandedRef = useRef(expanded);
  expandedRef.current = expanded;
  const childrenRef = useRef(children);
  childrenRef.current = children;
  const lastRevealedRef = useRef('');

  const filePath = detail.filePath;
  const activeRoot = detail.fileRoot || '';
  const fileMode = detail.fileMode;
  const openFiles = detail.openFiles || [];
  const changes = detail.changes;
  const extraDirs = task.extra_dirs || [];
  const roots = useMemo(() => [
    { name: task.workdir.split(/[\\/]/).filter(Boolean).pop() || 'root', path: task.workdir, primary: true },
    ...extraDirs.map((d) => ({ name: d.name, path: d.path, primary: false })),
  ], [task.workdir, extraDirs]);
  const rootPath = root ? (roots.find((r) => r.name === root)?.path || task.workdir) : task.workdir;
  const rootRef = useRef(root);
  rootRef.current = root;

  const activeKey = filePath ? tabKey(activeRoot, filePath) : '';
  const draft = filePath ? (drafts[activeKey] ?? null) : null;
  const dirty = file !== null && draft !== null && draft !== file.content;
  const activeChanged = filePath ? diskChanged[activeKey] : false;

  const curDetail = useCallback((): DetailState => useStore.getState().details[task.id] || emptyDetail(), [task.id]);

  const loadDir = useCallback(async (path: string) => {
    try {
      const res = await api.files(task.id, path, rootRef.current);
      if (path === '') setRootEntries(res.entries);
      else setChildren((prev) => ({ ...prev, [path]: res.entries }));
      setTreeError('');
    } catch (err) {
      setTreeError(parseErrorText(err));
    }
  }, [task.id]);

  /** Point the tree at another workspace root and reload it. */
  const pointTreeAt = useCallback((r: string) => {
    rootRef.current = r;
    setRoot(r);
    const snap = TREE_CACHE.get(treeCacheKey(task.id, r));
    if (snap) {
      setRootEntries(snap.rootEntries);
      setChildren(snap.children);
      setExpanded(snap.expanded);
    } else {
      setRootEntries(null);
      setChildren({});
      setExpanded({ '': true });
    }
    void loadDir('');
  }, [loadDir, task.id]);

  // Persist the current tree so the next mount paints it immediately.
  useEffect(() => {
    if (!rootEntries) return;
    cacheSet(TREE_CACHE, treeCacheKey(task.id, root), { rootEntries, children, expanded }, TREE_CACHE_MAX);
  }, [task.id, root, rootEntries, children, expanded]);

  // full reset when the task changes (open tabs live in the store, drafts are per mount)
  useEffect(() => {
    const snap = TREE_CACHE.get(treeCacheKey(task.id, ''));
    if (snap) {
      setRootEntries(snap.rootEntries);
      setChildren(snap.children);
      setExpanded(snap.expanded);
    } else {
      setRootEntries(null);
      setChildren({});
      setExpanded({ '': true });
    }
    setFile(null);
    setDrafts({});
    setDiskChanged({});
    setPanel('tree');
    setQ('');
    setResults(null);
    setSearchError('');
    setCollapsed({});
    rootRef.current = '';
    setRoot('');
    lastRevealedRef.current = '';
    setTreeError('');
    void loadDir('');
    if (!useStore.getState().details[task.id]?.changes) void fetchChanges(task.id);
  }, [task.id, loadDir, fetchChanges]);

  // opening a file from another root (quick open / changes tab / tab switch) switches the tree root too
  useEffect(() => {
    const want = detail.fileRoot || '';
    if (want !== rootRef.current) pointTreeAt(want);
  }, [detail.fileRoot, pointTreeAt]);

  // any externally-set active file (quick open, changes tab) joins the tab strip
  useEffect(() => {
    if (!filePath) return;
    const cur = curDetail();
    const tabs = cur.openFiles || [];
    if (tabs.some((t) => t.root === (cur.fileRoot || '') && t.path === filePath)) return;
    patchDetail(task.id, { openFiles: [...tabs, { root: cur.fileRoot || '', path: filePath, mode: cur.fileMode }] });
  }, [filePath, detail.fileRoot, detail.fileMode, task.id, patchDetail, curDetail]);

  // live refresh when files change on disk (agent edits, saves, accept/reject): keep the tree expanded
  useEffect(() => {
    if (!detail.fileRefresh) return;
    void loadDir('');
    for (const [dir, open] of Object.entries(expandedRef.current)) {
      if (open && dir) void loadDir(dir);
    }
    setReloadTick((t) => t + 1);
  }, [detail.fileRefresh, loadDir]);

  // load the active file (also on manual reload)
  useEffect(() => {
    if (!filePath) {
      setFile(null);
      setFileError('');
      setFileLoading(false);
      return;
    }
    let cancelled = false;
    const cacheKey = fileCacheKey(task.id, activeRoot, filePath);
    const cachedFile = FILE_CACHE.get(cacheKey);
    if (cachedFile) {
      setFile(cachedFile);
      setFileLoading(false);
    } else {
      setFileLoading(true);
    }
    setFileError('');
    const k = tabKey(activeRoot, filePath);
    api.file(task.id, filePath, activeRoot)
      .then((res) => {
        if (cancelled) return;
        fileCacheSet(cacheKey, res);
        setFile(res);
        const cur = draftsRef.current[k];
        if (cur !== undefined) {
          if (cur === res.content) setDrafts((d) => without(d, k));
          else setDiskChanged((d) => ({ ...d, [k]: true }));
        }
      })
      .catch((err) => { if (!cancelled) { setFileError(parseErrorText(err)); setFile(null); } })
      .finally(() => { if (!cancelled) setFileLoading(false); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [task.id, filePath, activeRoot, reloadTick]);

  // binary images get a real inline preview (authenticated raw fetch → object URL)
  const activeIsImage = isImageFile(file);
  const fileMime = file?.mime || '';
  const fileSize = file?.size || 0;
  const fileBinary = !!file?.binary;
  useEffect(() => {
    setImageUrl(null);
    setImageError('');
    if (!filePath || !file || !fileBinary || !activeIsImage || fileMode === 'diff') {
      setImageLoading(false);
      return;
    }
    let cancelled = false;
    let url: string | null = null;
    setImageLoading(true);
    api.fileBlob(task.id, filePath, activeRoot)
      .then((blob) => {
        if (cancelled) return;
        url = URL.createObjectURL(blob);
        setImageUrl(url);
      })
      .catch((err) => { if (!cancelled) setImageError(parseErrorText(err)); })
      .finally(() => { if (!cancelled) setImageLoading(false); });
    return () => {
      cancelled = true;
      if (url) URL.revokeObjectURL(url);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [task.id, filePath, activeRoot, reloadTick, fileMode, fileBinary, activeIsImage, fileMime, fileSize]);

  // a pending "open at line" targets its own file only
  useEffect(() => {
    setGoto((g) => (g && g.path === filePath && (g.root || '') === activeRoot ? g : null));
  }, [filePath, task.id, activeRoot]);

  // ---- reveal the active file in the tree: expand its ancestor folders, then scroll to it
  const [revealTick, setRevealTick] = useState(0);
  useEffect(() => {
    if (!filePath) return;
    const parts = filePath.split('/');
    const anc: string[] = [];
    for (let i = 1; i < parts.length; i++) anc.push(parts.slice(0, i).join('/'));
    if (anc.length) {
      setExpanded((prev) => {
        let changed = false;
        const next = { ...prev };
        for (const a of anc) if (!next[a]) { next[a] = true; changed = true; }
        return changed ? next : prev;
      });
      for (const a of anc) if (!childrenRef.current[a]) void loadDir(a);
      setRevealTick((t) => t + 1);
    } else {
      setRevealTick((t) => t + 1);
    }
  }, [filePath, activeRoot, loadDir]);

  useEffect(() => {
    if (!filePath || root !== activeRoot) return;
    const rowKey = tabKey(activeRoot, filePath);
    if (lastRevealedRef.current === rowKey) return;
    const body = treeBodyRef.current;
    if (!body) return;
    for (const el of Array.from(body.querySelectorAll('[data-testid="tree-file"]'))) {
      if (el.getAttribute('data-path') === filePath) {
        el.scrollIntoView({ block: 'center' });
        lastRevealedRef.current = rowKey;
        break;
      }
    }
  }, [revealTick, filePath, activeRoot, root, rootEntries, children, expanded]);

  // intents from global shortcuts (TaskView)
  useEffect(() => {
    if (!intent) return;
    if (intent.kind === 'search') {
      setPanel('search');
      setFocusTick((t) => t + 1);
    } else if (intent.kind === 'find') {
      // Defer to the wantSearch effect: it waits until the editor is actually mounted
      // (after the file-load spinner) and switches diff mode to code first.
      if (!filePath) return;
      if (fileMode !== 'code') setActiveMode('code');
      setWantSearch(intent.nonce);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [intent?.nonce]);

  // focus the search box once the panel has mounted (effects run after the DOM commit)
  useEffect(() => {
    if (panel !== 'search') return;
    searchInputRef.current?.focus();
    searchInputRef.current?.select();
  }, [panel, focusTick]);

  useEffect(() => {
    if (!wantSearch || fileLoading || !file || fileMode !== 'code') return;
    setWantSearch(0);
    codeRef.current?.openSearch();
  }, [wantSearch, file, fileMode, fileLoading]);

  // jump to a line once the target file is rendered in code mode (wait for the loading
  // spinner to give way to the editor — codeRef is null while the spinner shows)
  useEffect(() => {
    if (!goto || fileLoading || !file || file.path !== goto.path || fileMode !== 'code') return;
    if ((goto.root || '') !== activeRoot) return;
    setGoto(null);
    codeRef.current?.gotoLine(goto.line);
  }, [goto, file, fileMode, fileLoading, activeRoot]);

  // project text search (debounced, cancellable)
  useEffect(() => {
    if (panel !== 'search') return;
    if (!q.trim()) {
      setResults(null);
      setSearching(false);
      setSearchError('');
      return;
    }
    let cancelled = false;
    setSearching(true);
    const timer = window.setTimeout(async () => {
      try {
        const res = await api.searchText(task.id, q, { case_sensitive: optCase, whole_word: optWord, regex: optRegex, limit: 200 });
        if (!cancelled) { setResults(res); setSearchError(''); }
      } catch (err) {
        if (!cancelled) { setResults(null); setSearchError(parseErrorText(err)); }
      } finally {
        if (!cancelled) setSearching(false);
      }
    }, 220);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [q, optCase, optWord, optRegex, panel, task.id]);

  const changedFor = useCallback((p: string) => (root ? undefined : changes?.files.find((f) => f.path === p || f.path.endsWith('/' + p))), [changes, root]);
  const changedCount = changes?.files.length || 0;

  // ---- tab operations ------------------------------------------------------

  /** Open (or re-activate) a tab. Existing tabs keep the mode they already had. */
  const openTab = (r: string, p: string, mode: 'code' | 'diff', extra?: Partial<DetailState>) => {
    const cur = curDetail();
    const tabs = cur.openFiles || [];
    const existing = tabs.find((t) => t.root === r && t.path === p);
    const tab: OpenFileTab = existing ?? { root: r, path: p, mode };
    const next = existing ? tabs : [...tabs, tab];
    if (r !== rootRef.current) pointTreeAt(r);
    lastRevealedRef.current = '';
    patchDetail(task.id, { ...extra, openFiles: next, fileRoot: r, filePath: p, fileMode: tab.mode });
  };

  const activateTab = (t: OpenFileTab) => {
    setPanel('tree');
    if (t.root !== rootRef.current) pointTreeAt(t.root);
    lastRevealedRef.current = '';
    patchDetail(task.id, { fileRoot: t.root, filePath: t.path, fileMode: t.mode });
  };

  const closeTab = (t: OpenFileTab) => {
    const cur = curDetail();
    const tabs = cur.openFiles || [];
    const idx = tabs.findIndex((x) => x.root === t.root && x.path === t.path);
    if (idx < 0) return;
    const next = tabs.filter((_, i) => i !== idx);
    const k = tabKey(t.root, t.path);
    setDrafts((d) => without(d, k));
    setDiskChanged((d) => without(d, k));
    const wasActive = cur.filePath === t.path && (cur.fileRoot || '') === t.root;
    if (!wasActive) {
      patchDetail(task.id, { openFiles: next });
      return;
    }
    // activate the tab to the right, else the one to the left, else show the empty state
    const fallback = next[idx] || next[idx - 1] || null;
    if (!fallback) {
      patchDetail(task.id, { openFiles: next, filePath: null, fileMode: 'code' });
      return;
    }
    if (fallback.root !== rootRef.current) pointTreeAt(fallback.root);
    lastRevealedRef.current = '';
    patchDetail(task.id, { openFiles: next, fileRoot: fallback.root, filePath: fallback.path, fileMode: fallback.mode });
  };

  /** Change the active tab's diff/code mode (also remembered on the tab). */
  function setActiveMode(m: 'code' | 'diff') {
    const cur = curDetail();
    const tabs = (cur.openFiles || []).map((t) => (t.root === (cur.fileRoot || '') && t.path === cur.filePath ? { ...t, mode: m } : t));
    patchDetail(task.id, { fileMode: m, openFiles: tabs });
  }

  // switching the tree root browses another folder; the open file tabs stay open
  const switchRoot = (r: string) => {
    pointTreeAt(r);
    setPanel('tree');
  };

  // "other-project/src/a.js" → { root: 'other-project', path: 'src/a.js' } when that root exists
  const splitRootPath = (p: string): { root: string; path: string } => {
    for (const d of extraDirs) {
      if (p === d.name || p.startsWith(d.name + '/')) return { root: d.name, path: p.slice(d.name.length).replace(/^\//, '') };
    }
    return { root: '', path: p };
  };

  const toggleDir = async (entry: Entry) => {
    const open = !expanded[entry.path];
    setExpanded((prev) => ({ ...prev, [entry.path]: open }));
    if (open && !children[entry.path]) await loadDir(entry.path);
  };

  const openFile = (entry: Entry) => {
    const changed = !!changedFor(entry.path);
    setPanel('tree');
    openTab(root, entry.path, changed ? 'diff' : 'code');
  };

  const openFileAt = (path: string, line: number) => {
    const { root: r, path: rel } = splitRootPath(path);
    openTab(r, rel, 'code', { tab: 'files' });
    setGoto({ path: rel, line, nonce: Date.now(), root: r });
  };

  const reloadFromDisk = () => {
    if (filePath) fileCacheDelete(fileCacheKey(task.id, activeRoot, filePath));
    setDrafts((d) => without(d, activeKey));
    setDiskChanged((d) => without(d, activeKey));
    setReloadTick((t) => t + 1);
  };

  const refreshAll = () => {
    clearTaskFileCache(task.id);
    setDrafts({});
    setDiskChanged({});
    setChildren({});
    void loadDir('');
    void fetchChanges(task.id, true);
    setReloadTick((t) => t + 1);
  };

  const diffFile = activeRoot ? null : (changes?.files.find((f) => f.path === filePath || f.path.endsWith('/' + (filePath || ''))) || null);
  const isEditable = !!file && fileMode === 'code' && !file.binary && !file.truncated;

  const onEdit = (text: string) => {
    if (!file || !filePath) return;
    const k = tabKey(activeRoot, filePath);
    setDrafts((prev) => {
      if (text === file.content) return without(prev, k);
      return { ...prev, [k]: text };
    });
  };

  const save = useCallback(async () => {
    if (!file || !filePath || draft === null || saving) return;
    if (draft === file.content) {
      setDrafts((d) => without(d, tabKey(activeRoot, filePath)));
      return;
    }
    setSaving(true);
    const content = draft;
    const k = tabKey(activeRoot, filePath);
    try {
      const res = await api.writeFile(task.id, filePath, content, activeRoot);
      const updated = file ? { ...file, content, size: res.size } : file;
      fileCacheSet(fileCacheKey(task.id, activeRoot, filePath), updated as FileData);
      setFile((prev) => (prev ? { ...prev, content, size: res.size } : prev));
      setDrafts((d) => without(d, k));
      setDiskChanged((d) => without(d, k));
      toast('success', 'File saved', filePath);
      void fetchChanges(task.id);
    } catch (err) {
      toast('error', 'Could not save the file', (err as Error).message);
    } finally {
      setSaving(false);
    }
  }, [file, filePath, draft, saving, activeRoot, task.id, toast, fetchChanges]);

  const onHunk = async (f: DiffFile, h: Hunk, action: 'accept' | 'reject') => {
    setBusy(`${f.path}:${h.hash}`);
    try {
      const res = await api.hunkAction(task.id, f.path, h.hash, action);
      if (!res.result.ok) toast('error', action === 'reject' ? 'Could not revert the hunk' : 'Could not accept the hunk', res.result.error || '');
      patchDetail(task.id, { changes: res.changes });
      reloadFromDisk();
    } catch (err) {
      toast('error', 'Change review failed', (err as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const onFile = async (f: DiffFile, action: 'accept' | 'reject') => {
    setBusy(`file:${f.path}`);
    try {
      const res = await api.fileAction(task.id, f.path, action);
      if (!res.result.ok) toast('error', action === 'reject' ? 'Could not revert the file' : 'Could not accept the file', res.result.error || '');
      patchDetail(task.id, { changes: res.changes });
      reloadFromDisk();
    } catch (err) {
      toast('error', 'Change review failed', (err as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const decorate = (entries: Entry[], depth = 0): any[] => entries.map((e) => {
    if (e.type === 'dir') {
      const open = !!expanded[e.path];
      const kids = children[e.path] ? decorate(children[e.path], depth + 1) : undefined;
      return { ...e, _open: open, _children: kids };
    }
    return { ...e, _changed: changedFor(e.path) };
  });

  const decoratedRoot = useMemo(() => (rootEntries ? decorate(rootEntries) : null), [rootEntries, expanded, children, changedFor]);
  const activeTreePath = filePath && activeRoot === root ? filePath : '';

  useEffect(() => {
    if (!ctxMenu) return;
    const close = () => setCtxMenu(null);
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setCtxMenu(null); };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', onKey);
    window.addEventListener('resize', close);
    window.addEventListener('scroll', close, true);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', onKey);
      window.removeEventListener('resize', close);
      window.removeEventListener('scroll', close, true);
    };
  }, [ctxMenu]);

  const parentDirOf = (path: string) => (path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : '');

  const duplicateFile = async (target: { entry: Entry; root: string }) => {
    setCtxMenu(null);
    try {
      const res = await api.duplicateFile(task.id, target.entry.path, target.root);
      await loadDir(parentDirOf(res.path));
      void fetchChanges(task.id, true);
      toast('success', 'File duplicated', res.path);
    } catch (err) {
      toast('error', 'Could not duplicate the file', parseErrorText(err));
    }
  };

  const copyFilePath = async (target: { entry: Entry; root: string }) => {
    setCtxMenu(null);
    const base = rootPath.replace(/[\\/]+$/, '');
    const absolute = `${base}/${target.entry.path}`;
    const ok = await copyText(absolute);
    if (ok) toast('success', 'Path copied', absolute);
    else toast('error', 'Copy failed', 'Your browser blocked clipboard access.');
  };

  const copyFileContents = async (target: { entry: Entry; root: string }) => {
    setCtxMenu(null);
    try {
      const res = await api.file(task.id, target.entry.path, target.root);
      if (res.binary) {
        toast('info', 'Binary file', 'Copy contents is only available for text files.');
        return;
      }
      const ok = await copyText(res.content);
      if (ok) toast('success', 'Contents copied', target.entry.path);
      else toast('error', 'Copy failed', 'Your browser blocked clipboard access.');
    } catch (err) {
      toast('error', 'Could not read the file', parseErrorText(err));
    }
  };

  const beginRename = (target: { entry: Entry; root: string }) => {
    setCtxMenu(null);
    setRenameTarget(target);
    setRenameName(target.entry.name);
    setRenameError('');
  };

  const submitRename = async () => {
    if (!renameTarget || renameBusy) return;
    const name = renameName.trim();
    if (!name) {
      setRenameError('Name is required');
      return;
    }
    if (name === '.' || name === '..' || name.includes('/') || name.includes('\\')) {
      setRenameError('Name cannot contain path separators');
      return;
    }
    if (name === renameTarget.entry.name) {
      setRenameTarget(null);
      return;
    }
    setRenameBusy(true);
    setRenameError('');
    const target = renameTarget;
    try {
      const res = await api.renameFile(task.id, target.entry.path, name, target.root);
      const oldPath = target.entry.path;
      const newPath = res.path;
      const oldKey = tabKey(target.root, oldPath);
      const newKey = tabKey(target.root, newPath);
      setDrafts((d) => {
        if (!(oldKey in d)) return d;
        const copy = { ...d, [newKey]: d[oldKey] };
        delete copy[oldKey];
        return copy;
      });
      setDiskChanged((d) => {
        if (!(oldKey in d)) return d;
        const copy = { ...d, [newKey]: d[oldKey] };
        delete copy[oldKey];
        return copy;
      });
      const cur = curDetail();
      const tabs = (cur.openFiles || []).map((t) =>
        t.root === target.root && t.path === oldPath ? { ...t, path: newPath } : t,
      );
      const wasActive = cur.filePath === oldPath && (cur.fileRoot || '') === target.root;
      patchDetail(task.id, { openFiles: tabs, ...(wasActive ? { filePath: newPath } : {}) });
      await loadDir(parentDirOf(newPath));
      void fetchChanges(task.id, true);
      setRenameTarget(null);
      toast('success', 'File renamed', newPath);
    } catch (err) {
      setRenameError(parseErrorText(err));
    } finally {
      setRenameBusy(false);
    }
  };

  const submitDelete = async () => {
    if (!deleteTarget || deleteBusy) return;
    setDeleteBusy(true);
    const target = deleteTarget;
    try {
      await api.deleteFile(task.id, target.entry.path, target.root);
      const open = (curDetail().openFiles || []).find((t) => t.root === target.root && t.path === target.entry.path);
      if (open) closeTab(open);
      await loadDir(parentDirOf(target.entry.path));
      void fetchChanges(task.id, true);
      setDeleteTarget(null);
      toast('success', 'File deleted', target.entry.path);
    } catch (err) {
      toast('error', 'Could not delete the file', parseErrorText(err));
    } finally {
      setDeleteBusy(false);
    }
  };

  const openContextMenu = (e: React.MouseEvent, entry: Entry) => {
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    setCtxMenu({
      entry,
      root: rootRef.current,
      x: Math.max(6, Math.min(e.clientX, vw - 204)),
      y: Math.max(6, Math.min(e.clientY, vh - 224)),
    });
  };

  return (
    <div className="files" data-testid="files-tab">
      <div className="files__tree">
        <div className="files__tree-head">
          {panel === 'tree' ? (
            <>
              {roots.length > 1 ? (
                <select
                  className="root-select" value={root} onChange={(e) => switchRoot(e.target.value)}
                  title={rootPath} data-testid="root-select"
                >
                  {roots.map((r, i) => (
                    <option key={r.name} value={i === 0 ? '' : r.name}>{r.primary ? `${r.name} (primary)` : r.name}</option>
                  ))}
                </select>
              ) : (
                <span className="truncate grow" title={task.workdir}>{roots[0].name}</span>
              )}
              <button
                className="iconbtn" title="Search in project (Ctrl+Shift+F)" data-testid="open-search"
                onClick={() => { setPanel('search'); setFocusTick((t) => t + 1); }}
              >
                <Search size={13} />
              </button>
              <button className="iconbtn" onClick={refreshAll} title="Refresh files" data-testid="refresh-files">
                <RefreshCw size={13} />
              </button>
            </>
          ) : (
            <>
              <span className="truncate grow">Search</span>
              <button className="iconbtn" title="Back to files (Esc)" data-testid="close-search" onClick={() => setPanel('tree')}>
                <X size={13} />
              </button>
            </>
          )}
        </div>

        {panel === 'search' ? (
          <div className="search-panel" data-testid="search-panel">
            <div className="search-panel__form">
              <input
                ref={searchInputRef} className="input search-panel__input" placeholder="Search in all files…" value={q}
                onChange={(e) => setQ(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Escape') {
                    e.stopPropagation();
                    if (q) setQ('');
                    else setPanel('tree');
                  }
                }}
                data-testid="search-input"
              />
              <div className="search-panel__opts">
                <button type="button" className={cls('sopt', optCase && 'is-on')} title="Match case" onClick={() => setOptCase((v) => !v)} data-testid="search-case">Aa</button>
                <button type="button" className={cls('sopt', optWord && 'is-on')} title="Match whole word" onClick={() => setOptWord((v) => !v)} data-testid="search-word">ab</button>
                <button type="button" className={cls('sopt', optRegex && 'is-on')} title="Use regular expression" onClick={() => setOptRegex((v) => !v)} data-testid="search-regex">.*</button>
                <span className="grow" />
                {searching && <Loader2 size={13} className="spin" />}
              </div>
            </div>
            <div className="search-panel__results scroll-y">
              {searchError && <div style={{ padding: 8 }}><InlineError>{searchError}</InlineError></div>}
              {!q.trim() && (
                <div className="search-panel__hint">
                  Search text across every file in the project.<br />Results group by file — click one to open it at that line.
                </div>
              )}
              {q.trim() && !searching && results && results.total === 0 && !searchError && (
                <div className="search-panel__hint" data-testid="search-empty">No results for “{q}”.</div>
              )}
              {results && results.total > 0 && (
                <>
                  <div className="search-panel__summary" data-testid="search-summary">
                    {results.total} result{results.total === 1 ? '' : 's'} in {results.files.length} file{results.files.length === 1 ? '' : 's'}
                    {results.truncated ? ' · first 200 shown' : ''}
                  </div>
                  {results.files.map((f) => {
                    const isCollapsed = !!collapsed[f.path];
                    return (
                      <div key={f.path} className="sfile" data-testid="search-file" data-path={f.path}>
                        <button type="button" className="sfile__head" onClick={() => setCollapsed((c) => ({ ...c, [f.path]: !c[f.path] }))} title={f.path}>
                          {isCollapsed ? <ChevronRight size={12} /> : <ChevronDown size={12} />}
                          <span className="mono truncate grow">{f.path}</span>
                          <span className="sfile__count">{f.matches.length}</span>
                        </button>
                        {!isCollapsed && f.matches.map((m, i) => (
                          <button key={i} type="button" className="smatch" onClick={() => openFileAt(f.path, m.line)} data-testid="search-match" data-line={m.line}>
                            <span className="smatch__line mono">{m.line}</span>
                            <span className="smatch__text mono truncate">{m.text}</span>
                          </button>
                        ))}
                      </div>
                    );
                  })}
                </>
              )}
            </div>
          </div>
        ) : (
          <div className="files__tree-body" ref={treeBodyRef}>
            {treeError && <div style={{ padding: 10 }}><InlineError>{treeError}</InlineError></div>}
            {!decoratedRoot && !treeError && <div className="tree-loading"><Loader2 size={15} className="spin" /></div>}
            {decoratedRoot && decoratedRoot.length === 0 && <div className="tree-empty" style={{ padding: 14 }}>This folder is empty.</div>}
            {decoratedRoot?.map((e) => (
              <TreeRow
                key={e.path} entry={e} depth={0} expanded={!!e._open} children={e._children}
                onToggle={toggleDir} onOpen={openFile} activePath={activeTreePath}
                changed={e.type === 'file' ? e._changed : undefined}
                onContextMenu={openContextMenu}
              />
            ))}
          </div>
        )}

        {changedCount > 0 && (
          <div className="files__tree-foot">
            <span className="tg tg--awaiting" /> {changedCount} changed file{changedCount === 1 ? '' : 's'} pending review
          </div>
        )}
      </div>

      <div className="files__view">
        {openFiles.length > 0 && (
          <div className="files__tabs" role="tablist" data-testid="file-tabs">
            {openFiles.map((t) => {
              const active = t.root === activeRoot && t.path === filePath;
              const name = t.path.split('/').pop() || t.path;
              const k = tabKey(t.root, t.path);
              return (
                <div
                  key={k}
                  role="tab"
                  aria-selected={active}
                  className={cls('file-tab', active && 'is-active')}
                  title={`${t.root ? `${t.root}/` : ''}${t.path}`}
                  onClick={() => activateTab(t)}
                  onMouseDown={(e) => { if (e.button === 1) { e.preventDefault(); closeTab(t); } }}
                  data-testid="file-tab" data-path={t.path} data-root={t.root} data-active={active ? '1' : '0'}
                >
                  <FileCode2 size={12} className="file-tab__icon" />
                  <span className="file-tab__name truncate">{name}</span>
                  {t.root && <span className="file-tab__root">{t.root}</span>}
                  {drafts[k] !== undefined && <span className="file-tab__dot" data-testid="file-tab-dirty" />}
                  <button
                    type="button" className="file-tab__close" title="Close tab" aria-label={`Close ${name}`}
                    data-testid="file-tab-close"
                    onClick={(e) => { e.stopPropagation(); closeTab(t); }}
                  >
                    <X size={11} />
                  </button>
                </div>
              );
            })}
          </div>
        )}

        {!filePath ? (
          <EmptyState
            icon={FileCode2}
            title="Pick a file to open"
            hint={changedCount > 0
              ? `${changedCount} file${changedCount === 1 ? ' has' : 's have'} changes from the agent — open one to see its diff and accept or reject hunks. Ctrl+Shift+P jumps to any file by name; Ctrl+Shift+F searches the project.`
              : 'Browse the workspace folders on the left. Text files open in an editor (keep several open as tabs); changed files open in diff mode with per-hunk review. Ctrl+Shift+P jumps to any file by name.'}
          />
        ) : (
          <>
            <div className="files__view-head">
              <FileIcon size={14} className="muted" />
              <span className="mono truncate grow" title={filePath}>{filePath}</span>
              {file && <span className="badge">{languageLabel(filePath)}</span>}
              {file && <span className="muted" style={{ fontSize: 11.5 }}>{fmtTokens(file.size)}B</span>}
              {dirty && <span className="badge badge--amber" data-testid="unsaved-badge">Unsaved</span>}
              {diffFile && (
                <Segmented
                  size="xs"
                  value={fileMode}
                  onChange={(m) => setActiveMode(m)}
                  options={[
                    { value: 'diff', label: `Diff (${diffFile.hunks.length})`, icon: GitCompareArrows },
                    { value: 'code', label: 'Code', icon: FileCode2 },
                  ]}
                />
              )}
              {isEditable && (
                <button className="iconbtn" onClick={() => codeRef.current?.openSearch()} title="Find in file (Ctrl+F)" data-testid="find-in-file">
                  <Search size={13} />
                </button>
              )}
              {isEditable && dirty && (
                <button className="iconbtn" onClick={reloadFromDisk} title="Discard changes and reload from disk" data-testid="revert-file">
                  <Undo2 size={13} />
                </button>
              )}
              {isEditable && (
                <Button size="xs" variant={dirty ? 'primary' : 'secondary'} icon={Save} loading={saving} disabled={!dirty} onClick={() => { void save(); }} data-testid="save-file" title="Save (Ctrl+S)">
                  Save
                </Button>
              )}
              <button className="iconbtn" onClick={reloadFromDisk} title="Reload from disk" data-testid="reload-file"><RefreshCw size={13} /></button>
            </div>

            {isEditable && activeChanged && draft !== null && (
              <div className="files__diskchange" data-testid="disk-changed">
                <span>This file changed on disk while you were editing.</span>
                <button className="btn btn--secondary btn--xs" onClick={() => setDiskChanged((d) => without(d, activeKey))}>Keep my edits</button>
                <button className="btn btn--outline btn--xs" onClick={reloadFromDisk}>Reload from disk</button>
              </div>
            )}

            <div className="files__view-body">
              {fileError && <div style={{ padding: 16 }}><InlineError>{fileError}</InlineError></div>}
              {fileLoading && <div className="tree-loading"><Loader2 size={18} className="spin" /></div>}
              {!fileLoading && !fileError && file && (
                fileMode === 'diff' && diffFile ? (
                  <div className="files__diff scroll-y">
                    <div className="files__diff-note">
                      Uncommitted changes for this file vs the task baseline — accept or reject hunks inline.
                    </div>
                    <DiffView files={[diffFile]} actions={{ onHunk, onFile, busy }} />
                  </div>
                ) : fileMode === 'diff' && !diffFile ? (
                  <EmptyState icon={GitCompareArrows} title="No pending changes for this file" hint="Every hunk has been reviewed. Switch to Code to read or edit the current version." action={<Button size="sm" onClick={() => setActiveMode('code')}>Show code</Button>} />
                ) : file.binary && activeIsImage ? (
                  <div className="files__image" data-testid="file-image-preview">
                    {imageLoading && <div className="tree-loading"><Loader2 size={18} className="spin" /></div>}
                    {imageError && <InlineError>{imageError}</InlineError>}
                    {imageUrl && (
                      <img
                        src={imageUrl}
                        alt={file.path}
                        title={`${file.path} — click to open in a new tab`}
                        onClick={() => window.open(imageUrl, '_blank', 'noopener,noreferrer')}
                        data-testid="file-image"
                      />
                    )}
                  </div>
                ) : file.binary ? (
                  <EmptyState icon={FileIcon} title="Binary file" hint={`${file.size.toLocaleString()} bytes — preview is not available for binary content.`} />
                ) : (
                  <>
                    {file.truncated && <div className="files__truncated"><WrapText size={12} /> File is large — showing the first 600 KB (read-only).</div>}
                    <CodeView
                      key={`${activeKey}:${isEditable ? 'edit' : 'ro'}`}
                      ref={codeRef}
                      path={file.path}
                      content={draft ?? file.content}
                      editable={isEditable}
                      onChange={onEdit}
                      onSave={() => { void save(); }}
                    />
                  </>
                )
              )}
            </div>
          </>
        )}
      </div>

      {ctxMenu && createPortal(
        <div
          className="ctxmenu" role="menu" data-testid="file-context-menu"
          style={{ left: ctxMenu.x, top: ctxMenu.y }}
          onMouseDown={(e) => e.stopPropagation()}
          onContextMenu={(e) => e.preventDefault()}
        >
          <button type="button" role="menuitem" className="ctxmenu__item" data-testid="file-menu-rename" onClick={() => beginRename(ctxMenu)}>
            <Pencil size={13} /><span>Rename…</span>
          </button>
          <button type="button" role="menuitem" className="ctxmenu__item" data-testid="file-menu-duplicate" onClick={() => { void duplicateFile(ctxMenu); }}>
            <Copy size={13} /><span>Duplicate</span>
          </button>
          <button type="button" role="menuitem" className="ctxmenu__item" data-testid="file-menu-copy-path" onClick={() => { void copyFilePath(ctxMenu); }}>
            <Link2 size={13} /><span>Copy path</span>
          </button>
          <button type="button" role="menuitem" className="ctxmenu__item" data-testid="file-menu-copy-contents" onClick={() => { void copyFileContents(ctxMenu); }}>
            <ClipboardCopy size={13} /><span>Copy contents</span>
          </button>
          <div className="ctxmenu__sep" />
          <button
            type="button" role="menuitem" className="ctxmenu__item is-danger" data-testid="file-menu-delete"
            onClick={() => { setDeleteTarget({ entry: ctxMenu.entry, root: ctxMenu.root }); setCtxMenu(null); }}
          >
            <Trash2 size={13} /><span>Delete</span>
          </button>
        </div>,
        document.body,
      )}

      <Modal
        open={!!renameTarget}
        onClose={() => { if (!renameBusy) setRenameTarget(null); }}
        title="Rename file"
        subtitle={renameTarget ? `${renameTarget.root ? `${renameTarget.root}/` : ''}${renameTarget.entry.path}` : ''}
        width={440}
        footer={
          <>
            <Button variant="ghost" disabled={renameBusy} onClick={() => setRenameTarget(null)}>Cancel</Button>
            <Button variant="primary" loading={renameBusy} onClick={() => { void submitRename(); }} data-testid="rename-file-confirm">Rename</Button>
          </>
        }
      >
        <Field label="New name">
          <Input
            autoFocus value={renameName} disabled={renameBusy} data-testid="rename-file-input"
            onChange={(e) => { setRenameName(e.target.value); setRenameError(''); }}
            onKeyDown={(e) => {
              if (e.key === 'Enter') { e.preventDefault(); void submitRename(); }
              if (e.key === 'Escape' && !renameBusy) setRenameTarget(null);
            }}
          />
        </Field>
        {renameError && <InlineError>{renameError}</InlineError>}
      </Modal>

      <Modal
        open={!!deleteTarget}
        onClose={() => { if (!deleteBusy) setDeleteTarget(null); }}
        title="Delete file?"
        subtitle={deleteTarget ? (deleteTarget.root ? `${deleteTarget.root}/${deleteTarget.entry.path}` : deleteTarget.entry.path) : ''}
        width={440}
        footer={
          <>
            <Button variant="ghost" disabled={deleteBusy} onClick={() => setDeleteTarget(null)}>Cancel</Button>
            <Button variant="danger" loading={deleteBusy} onClick={() => { void submitDelete(); }} data-testid="confirm-delete-file">Delete file</Button>
          </>
        }
      >
        <div className="muted" style={{ fontSize: 12.5 }}>
          This removes the file from disk. It cannot be undone.
        </div>
      </Modal>
    </div>
  );
}

export default FilesTab;
