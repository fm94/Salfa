/* Memory & learning page: MEMORY.md / USER.md editors with budgets, history, learning activity. */

import { useCallback, useEffect, useMemo, useState } from 'react';
import { Brain, Check, Clock, RotateCcw, Save, Sparkles, ThumbsDown, User, BookOpen, X } from 'lucide-react';
import { api } from '../lib/api';
import { cls, dateTime, parseErrorText, relativeTime } from '../lib/format';
import { useStore } from '../lib/store';
import type { Learning, MemoryData } from '../lib/types';
import { Badge, Button, EmptyState, PageHeader, Segmented, Textarea } from '../components/ui';

const KIND_ICON: Record<string, typeof Brain> = { memory: Brain, user: User, skill_create: BookOpen, skill_patch: BookOpen };
const STATUS_TONE: Record<string, 'green' | 'amber' | 'neutral' | 'red' | 'accent'> = {
  applied: 'green', pending: 'amber', dismissed: 'neutral', undone: 'accent', failed: 'red',
};

export function MemoryPage({ param }: { param?: string }) {
  const memoryVersion = useStore((s) => s.memoryVersion);
  const learningsVersion = useStore((s) => s.learningsVersion);
  const settings = useStore((s) => s.settings);
  const openPage = useStore((s) => s.openPage);
  const toast = useStore((s) => s.toast);
  const [data, setData] = useState<MemoryData | null>(null);
  const [learnings, setLearnings] = useState<Learning[]>([]);
  const [target, setTarget] = useState<'memory' | 'user'>(param === 'user' ? 'user' : 'memory');
  const [draft, setDraft] = useState<{ memory: string; user: string }>({ memory: '', user: '' });
  const [dirty, setDirty] = useState<{ memory: boolean; user: boolean }>({ memory: false, user: false });
  const [saving, setSaving] = useState(false);
  const [filter, setFilter] = useState<'all' | 'pending' | 'applied'>('all');
  const [busy, setBusy] = useState<number | null>(null);
  const [showHistory, setShowHistory] = useState(false);

  const applyData = useCallback((d: MemoryData, force = false) => {
    setData(d);
    setDraft((prev) => ({
      memory: force || !dirty.memory ? d.memory : prev.memory,
      user: force || !dirty.user ? d.user : prev.user,
    }));
  }, [dirty]);

  const loadMemory = useCallback(async (forceDraft = false) => {
    try {
      const d = await api.memory();
      applyData(d, forceDraft);
    } catch (err) {
      toast('error', 'Could not load memory', parseErrorText(err));
    }
  }, [applyData, toast]);

  const loadLearnings = useCallback(async () => {
    try {
      const res = await api.learnings();
      setLearnings(res.learnings);
    } catch { /* ignore */ }
  }, []);

  useEffect(() => {
    void loadMemory(true);
    void loadLearnings();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    void loadMemory();
  }, [memoryVersion, loadMemory]);
  useEffect(() => {
    void loadLearnings();
  }, [learningsVersion, loadLearnings]);

  const save = async () => {
    if (!data) return;
    setSaving(true);
    try {
      const res = await api.putMemory(target, draft[target]);
      setData(res);
      setDirty((d) => ({ ...d, [target]: false }));
      setDraft((d) => ({ ...d, [target]: res[target] }));
      toast('success', target === 'memory' ? 'MEMORY.md saved' : 'USER.md saved', 'New tasks will use the updated snapshot.');
    } catch (err) {
      toast('error', 'Could not save memory', (err as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const restore = async (hid: number) => {
    try {
      const res = await api.restoreMemory(hid);
      applyData(res, true);
      setDirty({ memory: false, user: false });
      toast('success', 'Snapshot restored');
    } catch (err) {
      toast('error', 'Restore failed', (err as Error).message);
    }
  };

  const act = async (l: Learning, action: 'accept' | 'dismiss' | 'undo') => {
    setBusy(l.id);
    try {
      if (action === 'accept') await api.acceptLearning(l.id);
      else if (action === 'dismiss') await api.dismissLearning(l.id);
      else await api.undoLearning(l.id);
      await Promise.all([loadLearnings(), loadMemory()]);
    } catch (err) {
      toast('error', `Could not ${action} the learning`, (err as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const filtered = useMemo(() => learnings.filter((l) => (filter === 'all' ? true : l.status === filter)), [learnings, filter]);
  const pendingCount = learnings.filter((l) => l.status === 'pending').length;
  const limit = data?.limits[target] || 0;
  const used = draft[target].length;
  const ratio = limit ? Math.min(1, used / limit) : 0;
  const entries = data ? (target === 'memory' ? data.entries.memory : data.entries.user) : [];
  const history = (data?.history || []).filter((h) => h.target === target).slice(0, 8);
  const mode = settings?.learning.mode || 'auto';

  return (
    <div className="page-scroll">
      <PageHeader
        icon={Brain} title="Memory & learning"
        subtitle="Memory is a frozen snapshot per task: the agent reads it at the start, writes update it for next tasks. Reflection runs only when you ask for it (the ✨ Learn button in a task header) and proposes new memories and skills."
        actions={<Button variant="secondary" icon={Sparkles} onClick={() => openPage('settings', 'context')}>Learning settings</Button>}
      />
      <div className="page-body">
        <div className="memory-grid">
          <section className="card memory-card">
            <div className="memory-card__head">
              <Segmented
                size="md" value={target}
                onChange={(t) => setTarget(t)}
                options={[{ value: 'memory', label: 'MEMORY.md', icon: Brain }, { value: 'user', label: 'USER.md', icon: User }]}
              />
              <span className="grow" />
              <span className="muted" style={{ fontSize: 12 }}>{entries.length} entr{entries.length === 1 ? 'y' : 'ies'}</span>
            </div>
            <div className="memory-card__hint">
              {target === 'memory'
                ? 'Durable agent notes: project conventions, commands that worked, environment quirks, pitfalls.'
                : 'Who the user is and how they like to work — role, preferences, tooling. Never guesses.'}
            </div>
            <div className="memory-budget" title={`${used} / ${limit} characters`}>
              <div className="meter"><div className={cls('meter__fill', ratio >= 0.9 ? 'is-hot' : ratio >= 0.75 ? 'is-warn' : '')} style={{ width: `${Math.max(2, ratio * 100)}%` }} /></div>
              <span className="mono">{used} / {limit} chars</span>
            </div>
            <Textarea
              className="textarea--mono memory-card__editor" rows={13}
              value={draft[target]}
              onChange={(e) => {
                setDraft((d) => ({ ...d, [target]: e.target.value }));
                setDirty((d) => ({ ...d, [target]: true }));
              }}
              placeholder={target === 'memory' ? 'Entries separated by a line containing §…' : 'Tell Salfa about yourself…'}
              data-testid="memory-editor"
            />
            <div className="row">
              <Button variant="primary" icon={Save} loading={saving} disabled={!dirty[target]} onClick={save} data-testid="save-memory">Save {target === 'memory' ? 'MEMORY.md' : 'USER.md'}</Button>
              {dirty[target] && <span className="muted" style={{ fontSize: 12 }}>Unsaved changes</span>}
              <span className="grow" />
              <Button size="sm" variant="ghost" onClick={() => setShowHistory((v) => !v)} data-testid="toggle-history">
                <Clock size={13} /> History ({history.length})
              </Button>
            </div>
            {showHistory && (
              <div className="memory-history" data-testid="memory-history">
                {history.length === 0 && <div className="muted" style={{ fontSize: 12 }}>No snapshots yet — every change (manual, agent or reflection) is recorded here.</div>}
                {history.map((h) => (
                  <div key={h.id} className="memory-history__row">
                    <div className="grow min0">
                      <div className="memory-history__meta">
                        <Badge>{h.source}</Badge>
                        <span>{dateTime(h.created_at)}</span>
                      </div>
                      <div className="mono truncate muted">{h.content.split('\n§\n')[0].slice(0, 90) || '(empty)'}</div>
                    </div>
                    <Button size="xs" variant="secondary" icon={RotateCcw} onClick={() => restore(h.id)} data-testid="restore-memory">Restore</Button>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="card learning-card">
            <div className="learning-card__head">
              <div>
                <div className="card__title row" style={{ gap: 8 }}>
                  <Sparkles size={15} className="muted" /> Learning activity
                  <Badge tone={mode === 'auto' ? 'green' : mode === 'suggest' ? 'amber' : 'neutral'}>mode: {mode}</Badge>
                  {pendingCount > 0 && <Badge tone="amber">{pendingCount} pending</Badge>}
                </div>
                <div className="card__desc">Reflection proposes memory edits and new skills; applied changes are logged with undo.</div>
              </div>
              <Segmented
                size="xs" value={filter} onChange={setFilter}
                options={[{ value: 'all', label: 'All' }, { value: 'pending', label: 'Pending' }, { value: 'applied', label: 'Applied' }]}
              />
            </div>
            <div className="learning-list scroll-y">
              {filtered.length === 0 && (
                <EmptyState icon={Sparkles} title="Nothing learned yet" hint="Finish a task and the reflection pass will save useful facts here — or press “Learn from this task” in the task header." />
              )}
              {filtered.map((l) => {
                const Icon = KIND_ICON[l.kind] || Brain;
                return (
                  <div key={l.id} className={cls('learning-row', `is-${l.status}`)} data-testid="learning-row" data-status={l.status}>
                    <span className="learning-row__icon"><Icon size={14} /></span>
                    <div className="grow min0">
                      <div className="learning-row__summary">{l.summary}</div>
                      <div className="learning-row__meta">
                        <Badge tone={STATUS_TONE[l.status] || 'neutral'}>{l.status}</Badge>
                        <span>{relativeTime(l.created_at)}</span>
                        {l.result?.message && <span className="muted truncate">· {l.result.message}</span>}
                        {l.result?.errors && <span className="muted truncate">· {l.result.errors.join('; ')}</span>}
                      </div>
                    </div>
                    <div className="learning-row__actions">
                      {l.status === 'pending' && (
                        <>
                          <Button size="xs" variant="primary" icon={Check} loading={busy === l.id} onClick={() => act(l, 'accept')} data-testid="learning-accept">Accept</Button>
                          <Button size="xs" variant="ghost" icon={ThumbsDown} onClick={() => act(l, 'dismiss')} data-testid="learning-dismiss">Dismiss</Button>
                        </>
                      )}
                      {l.status === 'applied' && (
                        <Button size="xs" variant="ghost" icon={RotateCcw} loading={busy === l.id} onClick={() => act(l, 'undo')} data-testid="learning-undo">Undo</Button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </section>
        </div>
        {data && (
          <div className="muted" style={{ fontSize: 12 }}>
            Memory file: <span className="mono">{settings?.home || '~/.salfa'}/memory/{(target === 'memory' ? 'MEMORY.md' : 'USER.md')}</span> · Changes never alter a running task’s prompt (that would break the prompt cache). They apply to new tasks (and to an existing task when its prompt epoch is rebuilt).
          </div>
        )}
      </div>
    </div>
  );
}

export default MemoryPage;
export { X };
