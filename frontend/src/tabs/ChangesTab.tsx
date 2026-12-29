/* Changes tab: a Files-tab-style list of changed files on the left; selecting a file shows
 * the whole current file with each pending hunk inline and per-hunk accept/reject buttons. */

import { useEffect, useMemo, useRef, useState } from 'react';
import { Check, CheckCircle2, FileDiff, RefreshCw, Undo2 } from 'lucide-react';
import { api } from '../lib/api';
import { cls } from '../lib/format';
import { useStore, type DetailState } from '../lib/store';
import type { DiffFile, Hunk, Task } from '../lib/types';
import { FileWithHunks, statusLetter } from '../components/DiffView';
import { Button, EmptyState } from '../components/ui';

export function ChangesTab({ task, detail }: { task: Task; detail: DetailState }) {
  const fetchChanges = useStore((s) => s.fetchChanges);
  const patchDetail = useStore((s) => s.patchDetail);
  const toast = useStore((s) => s.toast);
  const [busy, setBusy] = useState<string | null>(null);
  const [acceptingAll, setAcceptingAll] = useState(false);
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [flashPath, setFlashPath] = useState<string | null>(null);
  const [flashHunk, setFlashHunk] = useState<string | null>(null);
  // Full-file fallback for backends that don't return `content` in the changes payload (older
  // remote servers): fetch the current file text through the Files API on demand.
  const [fetchedContent, setFetchedContent] = useState<Record<string, { content?: string | null; truncated?: boolean; binary?: boolean; error?: string }>>({});
  const bodyRef = useRef<HTMLDivElement>(null);
  const lastFocusRef = useRef<number | null>(null);

  const changes = detail.changes;
  const focus = detail.focusChange;
  const files = useMemo(() => changes?.files || [], [changes]);
  const summary = changes?.summary || { files: 0, adds: 0, dels: 0 };
  const totals = useMemo(() => files.reduce((acc, f) => acc + f.hunks.length, 0), [files]);
  const selected = useMemo(() => files.find((f) => f.path === selectedPath) || null, [files, selectedPath]);

  // If the server didn't send the full file text (older backend), fetch it via the Files API.
  // Re-fetch after hunk actions (hunks key changes) because rejecting reverts the file on disk.
  const selectedHunksKey = selected ? selected.hunks.map((h) => h.hash).join('|') : '';
  useEffect(() => {
    if (!selected) return;
    if (typeof selected.content === 'string' || selected.binary || selected.status === 'D') return;
    const path = selected.path;
    let cancelled = false;
    api.file(task.id, path)
      .then((res) => {
        if (cancelled) return;
        setFetchedContent((cur) => ({ ...cur, [path]: { content: res.binary ? null : res.content, truncated: res.truncated, binary: res.binary } }));
      })
      .catch((err) => {
        if (cancelled) return;
        setFetchedContent((cur) => ({ ...cur, [path]: { content: null, error: (err as Error).message } }));
      });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [task.id, selected?.path, selected?.content, selected?.binary, selected?.status, selectedHunksKey]);

  const selectedView = useMemo<DiffFile | null>(() => {
    if (!selected) return null;
    if (typeof selected.content === 'string' || selected.binary) return selected;
    if (selected.status === 'D') return { ...selected, content: '' };
    const cached = fetchedContent[selected.path];
    if (!cached) return selected; // shows the hunks while the file text loads
    if (cached.error) return { ...selected, content: null, content_error: cached.error };
    if (cached.binary) return { ...selected, binary: true };
    return { ...selected, content: cached.content ?? '', content_truncated: cached.truncated, content_error: '' };
  }, [selected, fetchedContent]);

  useEffect(() => {
    void fetchChanges(task.id);
  }, [task.id, fetchChanges]);

  // Keep a valid selection: default to the first file, and move on when the selected file
  // disappears (all its hunks accepted/rejected).
  useEffect(() => {
    if (!files.length) {
      if (selectedPath) setSelectedPath(null);
      return;
    }
    if (!selectedPath || !files.some((f) => f.path === selectedPath)) setSelectedPath(files[0].path);
  }, [files, selectedPath]);

  // Clicking a file in the chat changes card focuses it here and scrolls to its first hunk.
  useEffect(() => {
    if (!focus || !changes) return;
    if (lastFocusRef.current === focus.nonce) return;
    const target = files.find((f) => f.path === focus.path);
    if (!target) return;
    lastFocusRef.current = focus.nonce;
    setSelectedPath(target.path);
    setFlashPath(target.path);
    const first = target.hunks[0];
    if (first) {
      setFlashHunk(first.hash);
      window.setTimeout(() => {
        const el = bodyRef.current?.querySelector('.files-hunk.is-flash');
        el?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }, 60);
      window.setTimeout(() => setFlashHunk(null), 1800);
    }
    const t = window.setTimeout(() => setFlashPath(null), 1800);
    return () => window.clearTimeout(t);
  }, [focus, changes, files]);

  const onHunk = async (f: DiffFile, h: Hunk, action: 'accept' | 'reject') => {
    setBusy(`${f.path}:${h.hash}`);
    try {
      const res = await api.hunkAction(task.id, f.path, h.hash, action);
      patchDetail(task.id, { changes: res.changes });
      if (!res.result.ok) toast('error', action === 'reject' ? 'Could not revert the hunk' : 'Could not accept the hunk', res.result.error || 'The file may have changed — refreshed.');
      else if (action === 'reject') toast('info', 'Hunk rejected', `${f.path} was reverted for that hunk.`);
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
      patchDetail(task.id, { changes: res.changes });
      if (!res.result.ok) toast('error', 'Could not update the file', res.result.error || '');
    } catch (err) {
      toast('error', 'Change review failed', (err as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const acceptAll = async () => {
    if (!files.length) return;
    setAcceptingAll(true);
    try {
      let last = null;
      for (const f of files) {
        last = await api.fileAction(task.id, f.path, 'accept');
      }
      if (last) patchDetail(task.id, { changes: last.changes });
      toast('success', 'All changes accepted', `${files.length} file${files.length === 1 ? '' : 's'} marked as reviewed.`);
    } catch (err) {
      toast('error', 'Accept all failed', (err as Error).message);
    } finally {
      setAcceptingAll(false);
    }
  };

  return (
    <div className="changes" data-testid="changes-tab">
      <div className="changes__bar">
        <div className="changes__title">
          <FileDiff size={15} />
          <span>Changes in this task</span>
          <span className="changes__counts">
            <b>{summary.files}</b> file{summary.files === 1 ? '' : 's'}
            {summary.adds > 0 && <span className="add"> +{summary.adds}</span>}
            {summary.dels > 0 && <span className="del"> −{summary.dels}</span>}
            {totals > 0 && <span className="muted"> · {totals} hunk{totals === 1 ? '' : 's'}</span>}
          </span>
        </div>
        <span className="grow" />
        <Button size="sm" variant="ghost" icon={RefreshCw} onClick={() => fetchChanges(task.id, true)}>Refresh</Button>
        {files.length > 0 && (
          <Button size="sm" variant="secondary" loading={acceptingAll} onClick={acceptAll} data-testid="accept-all">
            Accept all files
          </Button>
        )}
      </div>

      {changes?.baseline_pending && (
        <div className="changes__scroll scroll-y">
          <EmptyState
            icon={RefreshCw}
            title="Preparing change tracking…"
            hint="The baseline for this workspace is still being captured in the background. This tab refreshes automatically as soon as it is ready."
          />
        </div>
      )}
      {!changes?.baseline_pending && (files.length === 0 ? (
        <div className="changes__scroll scroll-y">
          <EmptyState
            icon={CheckCircle2}
            title="No pending changes"
            hint="When the agent edits, creates or deletes files, they show up here compared to the state when the task started. Pick a file on the left to see it in full with its hunks, then accept or reject each hunk — rejected hunks are reverted in the file."
          />
        </div>
      ) : (
        <div className="changes__split">
          <aside className="changes__files" data-testid="changes-file-list">
            <div className="changes__files-head">Changed files <span className="muted">· {files.length}</span></div>
            <div className="changes__files-body scroll-y">
              {files.map((f) => {
                const st = statusLetter(f.status);
                const active = f.path === selectedPath;
                return (
                  <button
                    key={f.path}
                    type="button"
                    className={cls('changes__file-item', active && 'is-active', flashPath === f.path && 'is-flash')}
                    onClick={() => setSelectedPath(f.path)}
                    title={f.old_path && f.old_path !== f.path ? `${f.old_path} → ${f.path}` : f.path}
                    data-testid="changes-file"
                    data-path={f.path}
                    data-active={active ? '1' : '0'}
                  >
                    <span className={cls('dfile__status', `tone-${st.tone}`)}>{st.letter}</span>
                    <span className="changes__file-path truncate">{f.path}</span>
                    <span className="changes__file-stats">
                      {f.adds > 0 && <span className="add">+{f.adds}</span>}
                      {f.dels > 0 && <span className="del">−{f.dels}</span>}
                    </span>
                    <span className="changes__file-hunks" title={`${f.hunks.length} pending hunk${f.hunks.length === 1 ? '' : 's'}`}>{f.hunks.length}</span>
                  </button>
                );
              })}
            </div>
            <div className="changes__files-foot">
              Accepting keeps a hunk on disk and hides it here. Rejecting reverts it in the working tree. Use the Review tab for branches, stashes and history.
            </div>
          </aside>

          <section className="changes__main" data-testid="changes-file-view" data-path={selected?.path || ''}>
            {selected && selectedView ? (
              <>
                <div className="changes__view-head">
                  <span className={cls('dfile__status', `tone-${statusLetter(selected.status).tone}`)}>{statusLetter(selected.status).letter}</span>
                  <span className="changes__view-path mono truncate" title={selected.path}>{selected.path}</span>
                  {selected.old_path && selected.old_path !== selected.path && (
                    <span className="dfile__old mono truncate" title={`renamed from ${selected.old_path}`}>← {selected.old_path}</span>
                  )}
                  <span className="dfile__stats">
                    {selected.adds > 0 && <span className="add">+{selected.adds}</span>}
                    {selected.dels > 0 && <span className="del">−{selected.dels}</span>}
                  </span>
                  <span className="badge">{selected.hunks.length} hunk{selected.hunks.length === 1 ? '' : 's'}</span>
                  <span className="changes__file-actions">
                    <button
                      type="button" className="hunkbtn hunkbtn--accept" disabled={busy === `file:${selected.path}`}
                      onClick={() => onFile(selected, 'accept')} data-testid="file-accept" title="Accept every hunk in this file"
                    >
                      <Check size={13} /><span>Accept file</span>
                    </button>
                    <button
                      type="button" className="hunkbtn hunkbtn--reject" disabled={busy === `file:${selected.path}`}
                      onClick={() => onFile(selected, 'reject')} data-testid="file-reject" title="Revert this file to its baseline content"
                    >
                      <Undo2 size={13} /><span>Reject file</span>
                    </button>
                  </span>
                </div>
                <div className="changes__view-body scroll-y" ref={bodyRef}>
                  <FileWithHunks file={selectedView} actions={{ onHunk, onFile, busy }} flashHunk={flashHunk} />
                </div>
              </>
            ) : (
              <div className="changes__view-empty">
                <EmptyState icon={FileDiff} title="Pick a file" hint="Select a changed file on the left to see the whole file with its hunks." />
              </div>
            )}
          </section>
        </div>
      ))}
    </div>
  );
}

export default ChangesTab;
