/* Status-bar workspace branch dropdown: every opened folder with its git repository and branch. */

import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Check, ChevronDown, ExternalLink, Folder, GitBranch, RefreshCw } from 'lucide-react';
import { useStore } from '../lib/store';
import type { BranchRoot, Task } from '../lib/types';
import { cls } from '../lib/format';

function branchLabel(r: BranchRoot): string {
  if (!r.is_git) return 'not git';
  if (r.branch) return r.branch;
  if (r.detached) return `detached @${r.head || '?'}`;
  return 'no branch';
}

export function BranchSwitcher({ task }: { task: Task }) {
  const branches = useStore((s) => s.details[task.id]?.branches || []);
  const refreshBranches = useStore((s) => s.refreshBranches);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [pos, setPos] = useState<{ left: number; bottom: number; width: number } | null>(null);
  const btnRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    void refreshBranches(task.id);
    const timer = window.setInterval(() => {
      if (!document.hidden) void refreshBranches(task.id);
    }, 20000);
    return () => window.clearInterval(timer);
  }, [task.id, refreshBranches]);

  const toggle = () => {
    if (open) {
      setOpen(false);
      return;
    }
    const rect = btnRef.current?.getBoundingClientRect();
    if (rect) {
      const width = Math.min(380, Math.max(280, window.innerWidth - 16));
      const left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8));
      setPos({ left, bottom: Math.max(8, window.innerHeight - rect.top + 6), width });
    }
    setOpen(true);
    void refreshBranches(task.id, true);
  };

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (menuRef.current?.contains(e.target as Node) || btnRef.current?.contains(e.target as Node)) return;
      setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const gitRoots = branches.filter((b) => b.is_git);
  let label = 'no git';
  if (branches.length === 1) {
    const r = branches[0];
    label = r.is_git ? branchLabel(r) : `${r.name} · not git`;
  } else if (branches.length > 1) {
    label = gitRoots.length ? `${gitRoots.length} branches` : `${branches.length} folders`;
  }
  const title = branches.length
    ? branches.map((b) => `${b.name}${b.repo && b.repo !== b.name ? ` (${b.repo})` : ''}: ${branchLabel(b)}${b.dirty ? ` · ${b.dirty_count} changed` : ''}`).join('\n')
    : 'Workspace branches';

  const manualRefresh = async () => {
    setBusy(true);
    await refreshBranches(task.id, true);
    setBusy(false);
  };

  return (
    <>
      <button
        ref={btnRef}
        type="button"
        className="sb-item sb-branch"
        onClick={toggle}
        title={`Workspace branches — ${title}`}
        data-testid="branch-switcher"
        data-branch-count={branches.length}
      >
        <GitBranch size={12} />
        <span className="sb-branch__label">{label}</span>
        <ChevronDown size={10} className="sb-branch__chev" />
      </button>
      {open && pos && createPortal(
        <div
          ref={menuRef}
          className="popover branchmenu"
          style={{ position: 'fixed', left: pos.left, bottom: pos.bottom, width: pos.width, top: 'auto', right: 'auto' }}
          data-testid="branch-menu"
        >
          <div className="menu__label branchmenu__head">
            <span>Workspace branches</span>
            <button
              type="button"
              className="iconbtn branchmenu__refresh"
              onClick={manualRefresh}
              title="Refresh branch info"
              aria-label="Refresh branch info"
              data-testid="branch-refresh"
            >
              <RefreshCw size={12} className={busy ? 'spin' : ''} />
            </button>
          </div>
          {branches.length === 0 && (
            <div className="branchmenu__empty">This task has no workspace folders.</div>
          )}
          {branches.map((r) => (
            <div key={`${r.path}:${r.name}`} className="branchrow" data-testid="branch-row" data-root={r.name} data-branch={r.branch} data-git={r.is_git ? '1' : '0'}>
              <span className="branchrow__icon"><Folder size={13} /></span>
              <div className="branchrow__main">
                <div className="branchrow__name">
                  {r.name}
                  {r.primary && <span className="servermenu__tag">primary</span>}
                  {!r.primary && r.repo && r.repo !== r.name && <span className="servermenu__tag">{r.repo}</span>}
                </div>
                <div className="branchrow__path mono truncate" title={r.path}>{r.path}</div>
                {r.error && <div className="branchrow__err">{r.error}</div>}
              </div>
              <div className="branchrow__right">
                {r.is_git ? (
                  <span className={cls('branchrow__branch', r.detached && 'is-detached', r.dirty && 'is-dirty')} title={r.dirty ? `${r.dirty_count} uncommitted change${r.dirty_count === 1 ? '' : 's'}` : 'Clean working tree'}>
                    <GitBranch size={11} />
                    {branchLabel(r)}
                    {r.dirty && <span className="branchrow__dirty" data-testid="branch-dirty">● {r.dirty_count}</span>}
                  </span>
                ) : (
                  <span className="branchrow__branch is-muted">not a git repo</span>
                )}
                {r.branch_url && (
                  <a
                    className="iconbtn branchrow__link"
                    href={r.branch_url}
                    target="_blank"
                    rel="noreferrer noopener"
                    title={`Open ${r.branch} on GitHub`}
                    data-testid="branch-github-link"
                  >
                    <ExternalLink size={12} />
                  </a>
                )}
                {r.is_git && r.branch && !r.dirty && <Check size={12} className="branchrow__check" />}
              </div>
            </div>
          ))}
          {branches.some((r) => r.dirty) && (
            <div className="branchmenu__hint">Dirty folders have uncommitted changes in the working tree.</div>
          )}
        </div>,
        document.body,
      )}
    </>
  );
}

export default BranchSwitcher;
