/* Files tab: lazy directory tree, editable file viewer (CodeMirror), diff mode for changed
   files, project-wide text search (Ctrl+Shift+F) and jump-to-line from results. */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ChevronDown, ChevronRight, File as FileIcon, FileCode2, Folder, FolderOpen, GitCompareArrows, Loader2, RefreshCw,
  Save, Search, Undo2, WrapText, X,
} from 'lucide-react';
import { api } from '../lib/api';
import { cls, fmtTokens, parseErrorText } from '../lib/format';
import { languageLabel } from '../lib/langs';
import { useStore, type DetailState } from '../lib/store';
import type { DiffFile, Hunk, SearchResponse, Task } from '../lib/types';
import { CodeView, type CodeViewHandle } from '../components/CodeView';
import { DiffView, statusLetter } from '../components/DiffView';
import { Button, EmptyState, InlineError, Segmented } from '../components/ui';

interface Entry { name: string; path: string; type: 'dir' | 'file'; size?: number; changed?: boolean }
interface FileData { path: string; content: string; size: number; binary: boolean; truncated: boolean }

export interface FilesIntent { kind: 'search' | 'find'; nonce: number }

const TREE_INDENT = 14;

function TreeRow({ entry, depth, expanded, children, onToggle, onOpen, active, changed }: {
  entry: Entry; depth: number; expanded: boolean; children?: Entry[]; onToggle: (e: Entry) => void; onOpen: (e: Entry) => void;
  active: boolean; changed?: DiffFile;
}) {
  const isDir = entry.type === 'dir';
  const st = changed ? statusLetter(changed.status) : null;
  return (
    <>
      <button
        type="button"
        className={cls('tree-row', active && 'is-active')}
        style={{ paddingLeft: 8 + depth * TREE_INDENT }}
        onClick={() => (isDir ? onToggle(entry) : onOpen(entry))}
        data-testid={isDir ? 'tree-dir' : 'tree-file'} data-path={entry.path} data-name={entry.name}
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
              onToggle={onToggle} onOpen={onOpen} active={false} changed={c.type === 'file' ? (c as any)._changed : undefined}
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
  const [rootEntries, setRootEntries] = useState<Entry[] | null>(null);
  const [children, setChildren] = useState<Record<string, Entry[]>>({});
  const [expanded, setExpanded] = useState<Record<string, boolean>>({ '': true });
  const [treeError, setTreeError] = useState('');
  const [file, setFile] = useState<FileData | null>(null);
  const [draft, setDraft] = useState<string | null>(null);
  const [diskChanged, setDiskChanged] = useState(false);
  const [fileLoading, setFileLoading] = useState(false);
  const [fileError, setFileError] = useState('');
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
  const [root, setRoot] = useState('');
  const searchInputRef = useRef<HTMLInputElement>(null);
  // editor plumbing
  const codeRef = useRef<CodeViewHandle>(null);
  const draftRef = useRef<string | null>(null);
  const [goto, setGoto] = useState<{ path: string; line: number; nonce: number } | null>(null);
  const [wantSearch, setWantSearch] = useState(0);
  draftRef.current = draft;

  const filePath = detail.filePath;
  const fileMode = detail.fileMode;
  const changes = detail.changes;
  const extraDirs = task.extra_dirs || [];
  const roots = useMemo(() => [
    { name: task.workdir.split(/[\\/]/).filter(Boolean).pop() || 'root', path: task.workdir, primary: true },
    ...extraDirs.map((d) => ({ name: d.name, path: d.path, primary: false })),
  ], [task.workdir, extraDirs]);
  const rootPath = root ? (roots.find((r) => r.name === root)?.path || task.workdir) : task.workdir;
  const rootRef = useRef(root);
  rootRef.current = root;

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

  // full reset when the task changes
  useEffect(() => {
    setRootEntries(null);
    setChildren({});
    setExpanded({ '': true });
    setFile(null);
    setDraft(null);
    setDiskChanged(false);
    setPanel('tree');
    setQ('');
    setResults(null);
    setSearchError('');
    setCollapsed({});
    setRoot('');
    rootRef.current = '';
    void loadDir('');
    void fetchChanges(task.id);
  }, [task.id, loadDir, fetchChanges]);

  // a file opened from another root (quick open / changes tab) switches the tree root too
  useEffect(() => {
    const want = detail.fileRoot || '';
    if (want !== rootRef.current) {
      rootRef.current = want;
      setRoot(want);
      setRootEntries(null);
      setChildren({});
      setExpanded({ '': true });
      void loadDir('');
    }
  }, [detail.fileRoot, loadDir]);

  // live refresh when files change on disk (agent edits, saves, accept/reject): keep the tree expanded
  const expandedRef = useRef(expanded);
  expandedRef.current = expanded;
  useEffect(() => {
    if (!detail.fileRefresh) return;
    void loadDir('');
    for (const [dir, open] of Object.entries(expandedRef.current)) {
      if (open && dir) void loadDir(dir);
    }
    setReloadTick((t) => t + 1);
  }, [detail.fileRefresh, loadDir]);

  // load the selected file (also on manual reload)
  useEffect(() => {
    if (!filePath) {
      setFile(null);
      setFileError('');
      setFileLoading(false);
      return;
    }
    let cancelled = false;
    setFileLoading(true);
    setFileError('');
    api.file(task.id, filePath, root)
      .then((res) => {
        if (cancelled) return;
        setFile(res);
        const cur = draftRef.current;
        if (cur !== null) {
          if (cur === res.content) { setDraft(null); setDiskChanged(false); }
          else setDiskChanged(true);
        }
      })
      .catch((err) => { if (!cancelled) { setFileError(parseErrorText(err)); setFile(null); } })
      .finally(() => { if (!cancelled) setFileLoading(false); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [task.id, filePath, reloadTick, root]);

  // clear buffer state when switching files (a pending "open at line" targets the new file)
  useEffect(() => {
    setDraft(null);
    setDiskChanged(false);
    setGoto((g) => (g && g.path === filePath && (g as any).root === root ? g : null));
  }, [filePath, task.id, root]);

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
      if (fileMode !== 'code') patchDetail(task.id, { fileMode: 'code' });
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
    if (((goto as any).root || '') !== root) return;
    setGoto(null);
    codeRef.current?.gotoLine(goto.line);
  }, [goto, file, fileMode, fileLoading, root]);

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

  const switchRoot = (r: string) => {
    rootRef.current = r;
    setRoot(r);
    setRootEntries(null);
    setChildren({});
    setExpanded({ '': true });
    setPanel('tree');
    patchDetail(task.id, { fileRoot: r, filePath: null });
    void loadDir('');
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
    patchDetail(task.id, { filePath: entry.path, fileRoot: root, fileMode: changed ? 'diff' : 'code' });
  };

  const openFileAt = (path: string, line: number) => {
    const { root: r, path: rel } = splitRootPath(path);
    patchDetail(task.id, { tab: 'files', fileRoot: r, filePath: rel, fileMode: 'code' });
    setGoto({ path: rel, line, nonce: Date.now(), root: r } as any);
  };

  const reloadFromDisk = () => {
    setDraft(null);
    setDiskChanged(false);
    setReloadTick((t) => t + 1);
  };

  const refreshAll = () => {
    setDraft(null);
    setDiskChanged(false);
    setChildren({});
    void loadDir('');
    void fetchChanges(task.id);
    setReloadTick((t) => t + 1);
  };

  const diffFile = root ? null : (changes?.files.find((f) => f.path === filePath || f.path.endsWith('/' + (filePath || ''))) || null);
  const isEditable = !!file && fileMode === 'code' && !file.binary && !file.truncated;
  const dirty = draft !== null && file !== null && draft !== file.content;

  const save = useCallback(async () => {
    if (!file || draft === null || saving) return;
    if (draft === file.content) {
      setDraft(null);
      return;
    }
    setSaving(true);
    const content = draft;
    try {
      const res = await api.writeFile(task.id, file.path, content, root);
      setFile((prev) => (prev ? { ...prev, content, size: res.size } : prev));
      setDraft(null);
      setDiskChanged(false);
      toast('success', 'File saved', file.path);
      void fetchChanges(task.id);
    } catch (err) {
      toast('error', 'Could not save the file', (err as Error).message);
    } finally {
      setSaving(false);
    }
  }, [file, draft, saving, task.id, toast, fetchChanges]);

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
          <div className="files__tree-body">
            {treeError && <div style={{ padding: 10 }}><InlineError>{treeError}</InlineError></div>}
            {!decoratedRoot && !treeError && <div className="tree-loading"><Loader2 size={15} className="spin" /></div>}
            {decoratedRoot && decoratedRoot.length === 0 && <div className="tree-empty" style={{ padding: 14 }}>This folder is empty.</div>}
            {decoratedRoot?.map((e) => (
              <TreeRow
                key={e.path} entry={e} depth={0} expanded={!!e._open} children={e._children}
                onToggle={toggleDir} onOpen={openFile} active={filePath === e.path}
                changed={e.type === 'file' ? e._changed : undefined}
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
        {!filePath ? (
          <EmptyState
            icon={FileCode2}
            title="Pick a file to open"
            hint={changedCount > 0
              ? `${changedCount} file${changedCount === 1 ? ' has' : 's have'} changes from the agent — open one to see its diff and accept or reject hunks. Ctrl+Shift+P jumps to any file by name; Ctrl+Shift+F searches the project.`
              : 'Browse the working directory on the left. Text files open in an editor; changed files open in diff mode with per-hunk review. Ctrl+Shift+P jumps to any file by name.'}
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
                  onChange={(m) => patchDetail(task.id, { fileMode: m })}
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

            {isEditable && diskChanged && draft !== null && (
              <div className="files__diskchange" data-testid="disk-changed">
                <span>This file changed on disk while you were editing.</span>
                <button className="btn btn--secondary btn--xs" onClick={() => setDiskChanged(false)}>Keep my edits</button>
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
                  <EmptyState icon={GitCompareArrows} title="No pending changes for this file" hint="Every hunk has been reviewed. Switch to Code to read or edit the current version." action={<Button size="sm" onClick={() => patchDetail(task.id, { fileMode: 'code' })}>Show code</Button>} />
                ) : file.binary ? (
                  <EmptyState icon={FileIcon} title="Binary file" hint={`${file.size.toLocaleString()} bytes — preview is not available for binary content.`} />
                ) : (
                  <>
                    {file.truncated && <div className="files__truncated"><WrapText size={12} /> File is large — showing the first 600 KB (read-only).</div>}
                    <CodeView
                      key={`${file.path}:${isEditable ? 'edit' : 'ro'}`}
                      ref={codeRef}
                      path={file.path}
                      content={draft ?? file.content}
                      editable={isEditable}
                      onChange={(text) => setDraft(text)}
                      onSave={() => { void save(); }}
                    />
                  </>
                )
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
}

export default FilesTab;
