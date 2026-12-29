/* Review tab (SourceTree-style): pick a repo, inspect working copy, compare branches, stashes, history. */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Archive, ArrowLeftRight, ChevronDown, Clock, FileDiff, FolderOpen, GitBranch, GitCommitHorizontal, GitCompareArrows,
  History, Loader2, RefreshCw, User,
} from 'lucide-react';
import { api } from '../lib/api';
import { cls, dateTime, parseErrorText, relativeTime, shortenPath } from '../lib/format';
import { useStore } from '../lib/store';
import type { ReviewDiff, ReviewStatus, Task } from '../lib/types';
import { DiffView, statusLetter } from '../components/DiffView';
import { Button, EmptyState, InlineError, Select, useDismissable } from '../components/ui';
import { DirBrowser } from '../components/DirBrowser';

type Selection = { kind: 'working' } | { kind: 'branch'; base: string; head: string } | { kind: 'stash'; ref: string } | { kind: 'commit'; sha: string };

function selectionKey(s: Selection | null): string {
  if (!s) return '';
  if (s.kind === 'working') return 'working';
  if (s.kind === 'branch') return `branch:${s.base}:${s.head}`;
  if (s.kind === 'stash') return `stash:${s.ref}`;
  return `commit:${s.sha}`;
}

export function ReviewTab({ task }: { task: Task }) {
  const meta = useStore((s) => s.meta);
  const toast = useStore((s) => s.toast);
  const [repoPath, setRepoPath] = useState<string | null>(null);
  const [status, setStatus] = useState<ReviewStatus | null>(null);
  const [loadingStatus, setLoadingStatus] = useState(false);
  const [statusError, setStatusError] = useState('');
  const [selection, setSelection] = useState<Selection | null>(null);
  const [diff, setDiff] = useState<ReviewDiff | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);
  const [diffError, setDiffError] = useState('');
  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const [base, setBase] = useState('');
  const [compare, setCompare] = useState('');
  const [pickerOpen, setPickerOpen] = useState(false);
  const [browsing, setBrowsing] = useState(false);
  const [recent, setRecent] = useState<string[]>(meta?.recent_dirs || []);
  const pickerRef = useDismissable<HTMLDivElement>(pickerOpen, () => setPickerOpen(false));
  const initialised = useRef(false);

  const loadDiff = useCallback(async (repo: string, sel: Selection, force = false) => {
    setSelection(sel);
    setDiffLoading(true);
    setDiffError('');
    try {
      let res: ReviewDiff;
      if (sel.kind === 'working') res = await api.reviewDiff(repo, 'working', { refresh: force });
      else if (sel.kind === 'branch') res = await api.reviewDiff(repo, 'branch', { base: sel.base, head: sel.head, refresh: force });
      else if (sel.kind === 'stash') res = await api.reviewDiff(repo, 'stash', { ref: sel.ref, refresh: force });
      else res = await api.reviewDiff(repo, 'commit', { ref: sel.sha, refresh: force });
      setDiff(res);
      setSelectedFile(res.files?.[0]?.path || null);
      if (!res.ok) setDiffError(res.error || 'Could not load the diff');
    } catch (err) {
      setDiffError(parseErrorText(err));
      setDiff(null);
    } finally {
      setDiffLoading(false);
    }
  }, []);

  const loadStatus = useCallback(async (path: string, keepSelection = false, force = false) => {
    setLoadingStatus(true);
    setStatusError('');
    try {
      const st = await api.reviewStatus(path, force);
      setStatus(st);
      if (st.is_git) {
        setRepoPath(st.repo_root || path);
        const current = st.branches.find((b) => b.current)?.name || st.branch || st.branches[0]?.name || '';
        const other = st.branches.find((b) => b.name !== current)?.name || current;
        setBase((b) => (keepSelection && b && st.branches.some((x) => x.name === b) ? b : current || other));
        setCompare((c) => (keepSelection && c && st.branches.some((x) => x.name === c) ? c : other));
        if (!keepSelection) await loadDiff(st.repo_root || path, { kind: 'working' });
      } else {
        setStatusError(st.error || 'Not a git repository');
        setDiff(null);
        setSelection(null);
        setRepoPath(path);
      }
      api.recentDirs().then((r) => setRecent(r.recent)).catch(() => undefined);
    } catch (err) {
      setStatusError(parseErrorText(err));
      setStatus(null);
    } finally {
      setLoadingStatus(false);
    }
  }, [loadDiff]);

  useEffect(() => {
    if (initialised.current || !task.workdir) return;
    initialised.current = true;
    void loadStatus(task.workdir);
  }, [task.workdir, loadStatus]);

  useEffect(() => {
    if (status?.is_git && selection?.kind === 'working') {
      // keep the working diff fresh when changes arrive
      const t = window.setTimeout(() => {
        if (selection?.kind === 'working' && repoPath) void loadDiff(repoPath, selection);
      }, 50);
      return () => window.clearTimeout(t);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [task.updated_at]);

  const refresh = () => {
    if (repoPath) void loadStatus(repoPath, true, true);
    if (repoPath && selection) void loadDiff(repoPath, selection, true);
  };

  const selectWorkingFile = (path: string) => {
    if (selection?.kind !== 'working' && repoPath) {
      void loadDiff(repoPath, { kind: 'working' }).then(() => setSelectedFile(path));
    } else {
      setSelectedFile(path);
    }
  };

  const runCompare = () => {
    if (!repoPath || !base || !compare) {
      toast('info', 'Pick two branches to compare');
      return;
    }
    void loadDiff(repoPath, { kind: 'branch', base, head: compare });
  };

  const currentFile = useMemo(() => diff?.files.find((f) => f.path === selectedFile) || diff?.files[0] || null, [diff, selectedFile]);
  const selKey = selectionKey(selection);

  return (
    <div className="review" data-testid="review-tab">
      <div className="review__bar">
        <div className="pop-anchor" ref={pickerRef}>
          <button className="repochip" onClick={() => setPickerOpen((o) => !o)} data-testid="repo-picker">
            <FolderOpen size={14} />
            <span className="repochip__name">{repoPath ? (repoPath.split(/[\\/]/).filter(Boolean).pop() || repoPath) : 'Choose a repository…'}</span>
            {repoPath && <span className="repochip__path mono truncate">{shortenPath(repoPath, 44)}</span>}
            <ChevronDown size={13} />
          </button>
          {pickerOpen && (
            <div className="popover" style={{ top: 'calc(100% + 6px)', left: 0, minWidth: 340 }}>
              <div className="menu__label">Recent locations</div>
              {recent.length === 0 && <div className="menu__item" style={{ opacity: 0.5 }}>Nothing yet</div>}
              {recent.map((r) => (
                <button key={r} className={cls('menu__item', r === repoPath && 'is-active')} onClick={() => { setPickerOpen(false); void loadStatus(r); }} title={r}>
                  <GitBranch size={13} />
                  <span className="truncate grow">{shortenPath(r, 40)}</span>
                </button>
              ))}
              <div className="menu__sep" />
              <button className="menu__item" onClick={() => { setPickerOpen(false); setBrowsing(true); }}>
                <FolderOpen size={13} /> Choose a folder…
              </button>
            </div>
          )}
        </div>
        {status?.is_git && (
          <>
            <span className="badge badge--accent"><GitBranch size={11} />{status.detached ? 'detached' : status.branch || '—'}</span>
            {status.head && <span className="badge badge--mono" title={status.head_subject || ''}>{status.head}</span>}
            {status.dirty && <span className="badge badge--amber">uncommitted changes</span>}
          </>
        )}
        <span className="grow" />
        <Button size="sm" variant="ghost" icon={RefreshCw} onClick={refresh} disabled={loadingStatus || !repoPath} data-testid="review-refresh">Refresh</Button>
      </div>

      {statusError && !status?.is_git && (
        <EmptyState
          icon={GitCompareArrows}
          title={statusError.includes('not a git') ? 'This folder is not a git repository' : 'Could not open this location'}
          hint={<>{statusError.startsWith('not a git') ? 'The Review tab compares branches, stashes and history — pick a git repository or any folder inside one.' : statusError}</>}
          action={<Button variant="secondary" onClick={() => setBrowsing(true)} icon={FolderOpen}>Choose another folder</Button>}
        />
      )}

      {!status && !statusError && (
        <div className="review__loading"><Loader2 size={20} className="spin" /><span>Reading repository…</span></div>
      )}

      {status?.is_git && (
        <div className="review__body">
          <aside className="review__side scroll-y">
            <div className="review__section">
              <div className="review__section-head">
                <FileDiff size={13} /> Working copy
                <span className="badge">{status.working_copy.length}</span>
              </div>
              {status.working_copy.length === 0 && <div className="review__empty">Clean working tree</div>}
              {status.working_copy.map((e) => {
                const st = statusLetter(e.status);
                const active = selection?.kind === 'working' && currentFile?.path === e.path;
                return (
                  <button
                    key={e.path} className={cls('wc-row', active && 'is-active')} onClick={() => selectWorkingFile(e.path)}
                    title={`${e.path}${e.staged ? ' (staged)' : ''}`} data-testid="review-wc-file" data-path={e.path}
                  >
                    <span className={cls('dfile__status', `tone-${st.tone}`)}>{st.letter}</span>
                    <span className="wc-row__path mono truncate">{e.path}</span>
                    {e.staged && <span className="wc-row__staged" title="Staged in the index">staged</span>}
                  </button>
                );
              })}
            </div>

            <div className="review__section">
              <div className="review__section-head"><GitBranch size={13} /> Compare branches</div>
              <div className="review__compare">
                <label className="review__field">Base</label>
                <Select value={base} onChange={(e) => setBase(e.target.value)} data-testid="compare-base">
                  {status.branches.length === 0 && <option value="">No branches yet</option>}
                  {status.branches.map((b) => <option key={b.name} value={b.name}>{b.name}{b.current ? ' (current)' : ''}</option>)}
                </Select>
                <div className="row" style={{ justifyContent: 'center' }}>
                  <button className="iconbtn" onClick={() => { setBase(compare); setCompare(base); }} title="Swap base and compare"><ArrowLeftRight size={13} /></button>
                </div>
                <label className="review__field">Compare</label>
                <Select value={compare} onChange={(e) => setCompare(e.target.value)} data-testid="compare-head">
                  {status.branches.length === 0 && <option value="">No branches yet</option>}
                  {status.branches.map((b) => <option key={b.name} value={b.name}>{b.name}{b.current ? ' (current)' : ''}</option>)}
                </Select>
                <Button variant="secondary" size="sm" icon={GitCompareArrows} onClick={runCompare} data-testid="compare-run">Compare branches</Button>
              </div>
            </div>

            <div className="review__section">
              <div className="review__section-head"><Archive size={13} /> Stashes <span className="badge">{status.stashes.length}</span></div>
              {status.stashes.length === 0 && <div className="review__empty">No stashes</div>}
              {status.stashes.map((s) => (
                <button
                  key={s.ref} className={cls('side-row', selKey === `stash:${s.ref}` && 'is-active')}
                  onClick={() => repoPath && void loadDiff(repoPath, { kind: 'stash', ref: s.ref })} title={s.message}
                  data-testid="review-stash"
                >
                  <Archive size={13} />
                  <span className="side-row__main truncate">{s.message}</span>
                  <span className="side-row__meta">{relativeTime(s.date)}</span>
                </button>
              ))}
            </div>

            <div className="review__section">
              <div className="review__section-head"><History size={13} /> History</div>
              {status.commits.length === 0 && <div className="review__empty">No commits yet</div>}
              {status.commits.map((c) => (
                <button
                  key={c.sha} className={cls('side-row', selKey === `commit:${c.sha}` && 'is-active')}
                  onClick={() => repoPath && void loadDiff(repoPath, { kind: 'commit', sha: c.sha })}
                  title={`${c.subject} — ${c.author}, ${dateTime(c.date)}`} data-testid="review-commit" data-sha={c.sha}
                >
                  <GitCommitHorizontal size={13} />
                  <span className="side-row__main truncate">{c.subject}</span>
                  <span className="side-row__meta mono">{c.short}</span>
                </button>
              ))}
            </div>
          </aside>

          <section className="review__main">
            <div className="review__main-head">
              <div className="grow min0">
                <div className="review__label" data-testid="review-label">
                  {diffLoading && !diff ? 'Loading…' : diff?.label || 'Select something to inspect'}
                </div>
                {diff?.ok && diff.summary && (
                  <div className="review__sub">
                    {diff.summary.files} file{diff.summary.files === 1 ? '' : 's'}
                    {diff.summary.adds > 0 && <span className="add"> +{diff.summary.adds}</span>}
                    {diff.summary.dels > 0 && <span className="del"> −{diff.summary.dels}</span>}
                  </div>
                )}
              </div>
              {diffLoading && <Loader2 size={16} className="spin" />}
            </div>

            {diffError && <div style={{ padding: '0 16px 12px' }}><InlineError>{diffError}</InlineError></div>}

            {diff?.mode === 'commit' && diff.commit && (
              <div className="commit-card">
                <div className="commit-card__subject">{diff.commit.subject}</div>
                <div className="commit-card__meta">
                  <span><User size={12} />{diff.commit.author}</span>
                  <span><Clock size={12} />{dateTime(diff.commit.date)}</span>
                  <span className="mono">{diff.commit.sha?.slice(0, 12)}</span>
                </div>
                {diff.commit.body && <pre className="commit-card__body">{diff.commit.body}</pre>}
              </div>
            )}

            {diff && diff.ok && diff.files.length === 0 && (
              <EmptyState icon={GitCompareArrows} title="No differences" hint={diff.mode === 'working' ? 'The working tree matches the last commit.' : 'These two points in history have identical content.'} />
            )}

            {diff && diff.ok && diff.files.length > 0 && (
              <div className="review__diff">
                <div className="review__files scroll-y">
                  {diff.files.map((f) => {
                    const st = statusLetter(f.status);
                    return (
                      <button
                        key={f.path} className={cls('rfile', currentFile?.path === f.path && 'is-active')}
                        onClick={() => setSelectedFile(f.path)} title={f.path} data-testid="review-file"
                      >
                        <span className={cls('dfile__status', `tone-${st.tone}`)}>{st.letter}</span>
                        <span className="rfile__path mono truncate">{f.path}</span>
                        <span className="rfile__stats">{f.adds > 0 && <span className="add">+{f.adds}</span>}{f.dels > 0 && <span className="del">−{f.dels}</span>}</span>
                      </button>
                    );
                  })}
                </div>
                <div className="review__pane scroll-y">
                  {currentFile ? (
                    <DiffView files={[currentFile]} />
                  ) : (
                    <EmptyState icon={FileDiff} title="Pick a file" hint="Select a changed file to read its diff." />
                  )}
                </div>
              </div>
            )}

            {!diff && !diffLoading && !diffError && (
              <EmptyState icon={GitCompareArrows} title="Pick a location to start" hint="Select a repository folder to inspect its working copy, compare branches, read stashes and commit history." action={<Button variant="secondary" icon={FolderOpen} onClick={() => setBrowsing(true)}>Choose a repository</Button>} />
            )}
          </section>
        </div>
      )}

      <DirBrowser
        open={browsing} onClose={() => setBrowsing(false)} title="Choose a repository or a folder inside one"
        selectLabel="Open this location"
        onSelect={(p) => { setBrowsing(false); void loadStatus(p); }}
      />
    </div>
  );
}

export default ReviewTab;
