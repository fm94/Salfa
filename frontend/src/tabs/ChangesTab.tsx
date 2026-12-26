/* Changes tab: every pending file diff with per-hunk and per-file accept/reject. */

import { useEffect, useMemo, useRef, useState } from 'react';
import { CheckCircle2, FileDiff, RefreshCw } from 'lucide-react';
import { api } from '../lib/api';
import { cls } from '../lib/format';
import { useStore, type DetailState } from '../lib/store';
import type { DiffFile, Hunk, Task } from '../lib/types';
import { DiffView } from '../components/DiffView';
import { Button, EmptyState } from '../components/ui';

export function ChangesTab({ task, detail }: { task: Task; detail: DetailState }) {
  const fetchChanges = useStore((s) => s.fetchChanges);
  const patchDetail = useStore((s) => s.patchDetail);
  const toast = useStore((s) => s.toast);
  const [busy, setBusy] = useState<string | null>(null);
  const [acceptingAll, setAcceptingAll] = useState(false);
  const [flash, setFlash] = useState<string | null>(null);
  const changes = detail.changes;
  const focus = detail.focusChange;
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    void fetchChanges(task.id);
  }, [task.id, fetchChanges]);

  useEffect(() => {
    if (!focus || !changes) return;
    const el = containerRef.current?.querySelector(`[data-testid="diff-file"][data-path="${CSS.escape(focus.path)}"]`);
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      setFlash(focus.path);
      const t = window.setTimeout(() => setFlash(null), 1600);
      return () => window.clearTimeout(t);
    }
  }, [focus, changes]);

  const files = changes?.files || [];
  const summary = changes?.summary || { files: 0, adds: 0, dels: 0 };
  const totals = useMemo(() => changes?.files.reduce((acc, f) => acc + f.hunks.length, 0) || 0, [changes]);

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
        <Button size="sm" variant="ghost" icon={RefreshCw} onClick={() => fetchChanges(task.id)}>Refresh</Button>
        {files.length > 0 && (
          <Button size="sm" variant="secondary" loading={acceptingAll} onClick={acceptAll} data-testid="accept-all">
            Accept all files
          </Button>
        )}
      </div>

      <div className="changes__scroll scroll-y" ref={containerRef}>
        {files.length === 0 ? (
          <EmptyState
            icon={CheckCircle2}
            title="No pending changes"
            hint="When the agent edits, creates or deletes files, they show up here as diffs compared to the state when the task started. Accept or reject each hunk — rejected hunks are reverted in the file."
          />
        ) : (
          <div className="changes__list">
            {files.map((f) => (
              <div key={f.path} className={cls('changes__file', flash === f.path && 'is-flash')}>
                <DiffView files={[f]} actions={{ onHunk, onFile, busy }} />
              </div>
            ))}
            <div className="changes__foot muted">
              Accepting keeps a hunk (and hides it from this list). Rejecting reverts it in the working tree. Compare against a branch or the commit history in the Review tab.
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export default ChangesTab;
