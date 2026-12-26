/* Files tab: lazy directory tree + file preview (CodeMirror) + diff mode for changed files. */

import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ChevronDown, ChevronRight, File as FileIcon, FileCode2, Folder, FolderOpen, GitCompareArrows, Loader2, RefreshCw, WrapText,
} from 'lucide-react';
import { api } from '../lib/api';
import { cls, fmtTokens, parseErrorText } from '../lib/format';
import { languageLabel } from '../lib/langs';
import { useStore, type DetailState } from '../lib/store';
import type { DiffFile, Hunk, Task } from '../lib/types';
import { CodeView } from '../components/CodeView';
import { DiffView, statusLetter } from '../components/DiffView';
import { Button, EmptyState, InlineError, Segmented } from '../components/ui';

interface Entry { name: string; path: string; type: 'dir' | 'file'; size?: number; changed?: boolean }
interface FileData { path: string; content: string; size: number; binary: boolean; truncated: boolean }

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

export function FilesTab({ task, detail }: { task: Task; detail: DetailState }) {
  const patchDetail = useStore((s) => s.patchDetail);
  const fetchChanges = useStore((s) => s.fetchChanges);
  const toast = useStore((s) => s.toast);
  const [rootEntries, setRootEntries] = useState<Entry[] | null>(null);
  const [children, setChildren] = useState<Record<string, Entry[]>>({});
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [treeError, setTreeError] = useState('');
  const [file, setFile] = useState<FileData | null>(null);
  const [fileLoading, setFileLoading] = useState(false);
  const [fileError, setFileError] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const filePath = detail.filePath;
  const fileMode = detail.fileMode;
  const changes = detail.changes;
  const [reloadTick, setReloadTick] = useState(0);

  const loadDir = useCallback(async (path: string) => {
    try {
      const res = await api.files(task.id, path);
      if (path === '') setRootEntries(res.entries);
      else setChildren((prev) => ({ ...prev, [path]: res.entries }));
      setTreeError('');
    } catch (err) {
      setTreeError(parseErrorText(err));
    }
  }, [task.id]);

  useEffect(() => {
    setRootEntries(null);
    setChildren({});
    setExpanded({ '': true });
    setFile(null);
    void loadDir('');
    void fetchChanges(task.id);
  }, [task.id, detail.fileRefresh, loadDir, fetchChanges]);

  useEffect(() => {
    if (!filePath) {
      setFile(null);
      return;
    }
    let cancelled = false;
    setFileLoading(true);
    setFileError('');
    api.file(task.id, filePath)
      .then((res) => { if (!cancelled) setFile(res); })
      .catch((err) => { if (!cancelled) { setFileError(parseErrorText(err)); setFile(null); } })
      .finally(() => { if (!cancelled) setFileLoading(false); });
    return () => { cancelled = true; };
  }, [task.id, filePath, reloadTick]);

  const changedFor = useCallback((p: string) => changes?.files.find((f) => f.path === p || f.path.endsWith('/' + p)), [changes]);
  const changedCount = changes?.files.length || 0;

  const toggleDir = async (entry: Entry) => {
    const open = !expanded[entry.path];
    setExpanded((prev) => ({ ...prev, [entry.path]: open }));
    if (open && !children[entry.path]) await loadDir(entry.path);
  };

  const openFile = (entry: Entry) => {
    const changed = !!changedFor(entry.path);
    patchDetail(task.id, { filePath: entry.path, fileMode: changed ? 'diff' : 'code' });
  };

  const reloadFile = () => setReloadTick((t) => t + 1);

  const diffFile = changes?.files.find((f) => f.path === filePath || f.path.endsWith('/' + (filePath || ''))) || null;

  const onHunk = async (f: DiffFile, h: Hunk, action: 'accept' | 'reject') => {
    setBusy(`${f.path}:${h.hash}`);
    try {
      const res = await api.hunkAction(task.id, f.path, h.hash, action);
      if (!res.result.ok) toast('error', action === 'reject' ? 'Could not revert the hunk' : 'Could not accept the hunk', res.result.error || '');
      patchDetail(task.id, { changes: res.changes });
      reloadFile();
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
      reloadFile();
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
          <span className="truncate" title={task.workdir}>{task.workdir.split(/[\\/]/).filter(Boolean).pop() || task.workdir}</span>
          <button className="iconbtn" onClick={() => { setReloadTick((t) => t + 1); setChildren({}); void loadDir(''); void fetchChanges(task.id); }} title="Refresh files">
            <RefreshCw size={13} />
          </button>
        </div>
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
            title="Pick a file to preview"
            hint={changedCount > 0 ? `${changedCount} file${changedCount === 1 ? ' has' : 's have'} changes from the agent — open one to see its diff and accept or reject hunks.` : 'Browse the working directory on the left. Changed files open in diff mode with per-hunk review.'}
          />
        ) : (
          <>
            <div className="files__view-head">
              <FileIcon size={14} className="muted" />
              <span className="mono truncate grow" title={filePath}>{filePath}</span>
              {file && <span className="badge">{languageLabel(filePath)}</span>}
              {file && <span className="muted" style={{ fontSize: 11.5 }}>{fmtTokens(file.size)}B</span>}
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
              <button className="iconbtn" onClick={reloadFile} title="Reload file"><RefreshCw size={13} /></button>
            </div>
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
                  <EmptyState icon={GitCompareArrows} title="No pending changes for this file" hint="Every hunk has been reviewed. Switch to Code to read the current version." action={<Button size="sm" onClick={() => patchDetail(task.id, { fileMode: 'code' })}>Show code</Button>} />
                ) : file.binary ? (
                  <EmptyState icon={FileIcon} title="Binary file" hint={`${file.size.toLocaleString()} bytes — preview is not available for binary content.`} />
                ) : (
                  <>
                    {file.truncated && <div className="files__truncated"><WrapText size={12} /> File is large — showing the first 600 KB.</div>}
                    <CodeView path={file.path} content={file.content} />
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
