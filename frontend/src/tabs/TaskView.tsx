/* Task view: header (title, agent, model, workdir, approval mode, actions) + tabs. */

import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import {
  Bot, Bug, Check, ChevronDown, FileDiff, Folder, FolderTree, GitCompareArrows, MessageSquare, Minimize2, RefreshCw, Shield, ShieldAlert,
  ShieldCheck, Sparkles, Workflow as WorkflowIcon,
} from 'lucide-react';
import { api } from '../lib/api';
import { approvalLabel, cls, shortenPath } from '../lib/format';
import { emptyDetail, useStore } from '../lib/store';
import type { ApprovalMode, TabId } from '../lib/types';
import { useDismissable } from '../components/ui';
import { EffortPicker } from '../components/EffortPicker';
import { ModelPicker } from '../components/ModelPicker';
import { QuickOpen } from '../components/QuickOpen';
import { ChatTab } from './ChatTab';
import type { FilesIntent } from './FilesTab';

// Non-chat tabs are code-split: CodeMirror (Files), diff tooling (Changes/Review), the workflow
// canvas and the debug viewer only load when the tab is opened. Chat stays in the main chunk.
// Hover/focus preloads the tab's chunk and idle time preloads the small ones so switching tabs
// does not pay the dynamic-import cost on Windows.
const loadFilesTab = () => import('./FilesTab');
const loadChangesTab = () => import('./ChangesTab');
const loadReviewTab = () => import('./ReviewTab');
const loadWorkflowTab = () => import('./WorkflowTab');
const loadDebugTab = () => import('./DebugTab');
const TAB_LOADERS: Record<string, () => Promise<unknown>> = {
  files: loadFilesTab,
  changes: loadChangesTab,
  review: loadReviewTab,
  workflow: loadWorkflowTab,
  debug: loadDebugTab,
};
function preloadTab(id: string) {
  void TAB_LOADERS[id]?.().catch(() => undefined);
}
const FilesTab = lazy(() => loadFilesTab().then((m) => ({ default: m.FilesTab })));
const ChangesTab = lazy(() => loadChangesTab().then((m) => ({ default: m.ChangesTab })));
const ReviewTab = lazy(() => loadReviewTab().then((m) => ({ default: m.ReviewTab })));
const WorkflowTab = lazy(() => loadWorkflowTab().then((m) => ({ default: m.WorkflowTab })));
const DebugTab = lazy(() => loadDebugTab().then((m) => ({ default: m.DebugTab })));

const APPROVAL_INFO: Record<ApprovalMode, { label: string; desc: string; icon: typeof Shield }> = {
  ask: { label: 'Manual approval', desc: 'Every shell command, file write and mutating tool asks first.', icon: ShieldAlert },
  auto: { label: 'Auto approval', desc: 'Read-only actions run freely; edits, commands and mutating tools ask.', icon: Shield },
  yolo: { label: 'YOLO mode', desc: 'Everything is auto-approved without asking. Use with care.', icon: ShieldCheck },
};

export function TaskView({ taskId }: { taskId: string }) {
  const task = useStore((s) => s.tasks[taskId]);
  const detail = useStore((s) => s.details[taskId]);
  const agents = useStore((s) => s.agents);
  const settings = useStore((s) => s.settings);
  const patchDetail = useStore((s) => s.patchDetail);
  const toast = useStore((s) => s.toast);
  const refreshDetail = useStore((s) => s.refreshDetail);
  const [approvalOpen, setApprovalOpen] = useState(false);
  const [editingTitle, setEditingTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [quickOpen, setQuickOpen] = useState(false);
  const [filesIntent, setFilesIntent] = useState<FilesIntent | null>(null);
  const approvalRef = useDismissable<HTMLDivElement>(approvalOpen, () => setApprovalOpen(false));
  const titleRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (editingTitle) {
      requestAnimationFrame(() => {
        titleRef.current?.focus();
        titleRef.current?.select();
      });
    }
  }, [editingTitle]);

  // Warm the lazy tab chunks in the background once a task is open (small tabs first; the
  // CodeMirror-heavy Files tab a little later) so tab switches are instant.
  const taskKind = task?.kind;
  useEffect(() => {
    if (!taskKind || taskKind === 'quick') return;
    const t1 = window.setTimeout(() => {
      preloadTab('changes');
      preloadTab('review');
      preloadTab('workflow');
    }, 700);
    const t2 = window.setTimeout(() => preloadTab('files'), 2200);
    return () => {
      window.clearTimeout(t1);
      window.clearTimeout(t2);
    };
  }, [taskId, taskKind]);

  // VS Code–style global shortcuts: Ctrl+Shift+F (project search), Ctrl+Shift+P (quick open),
  // Ctrl+F (find in file — forwarded to the editor when it isn't focused itself).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      if (!mod || e.altKey) return;
      const target = e.target as HTMLElement | null;
      const inEditor = !!target?.closest?.('.cm-editor');
      const key = e.key.toLowerCase();
      if (e.shiftKey && key === 'f') {
        e.preventDefault();
        setFilesIntent({ kind: 'search', nonce: Date.now() });
        patchDetail(taskId, { tab: 'files' });
      } else if (e.shiftKey && key === 'p') {
        e.preventDefault();
        setQuickOpen(true);
      } else if (!e.shiftKey && key === 'f' && !inEditor) {
        const cur = useStore.getState().details[taskId] || emptyDetail();
        if (cur.tab !== 'files' || !cur.filePath) return;
        e.preventDefault();
        setFilesIntent({ kind: 'find', nonce: Date.now() });
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [taskId, patchDetail]);

  if (!task) {
    return <div className="tv tv--loading"><span className="tg tg--running" /> Loading task…</div>;
  }
  const d = detail || emptyDetail();
  const agent = agents.find((a) => a.id === task.agent_id);
  const tab = d.tab;
  const changeCount = d.changes?.summary.files || 0;
  const approval = APPROVAL_INFO[task.approval_mode] || APPROVAL_INFO.auto;

  const setTab = (t: TabId) => patchDetail(taskId, { tab: t });

  const quick = task.kind === 'quick';
  const extraDirs = task.extra_dirs || [];
  const debugEnabled = !!settings?.debug.enabled;
  // Debug tab: present in regular tasks and quick chats alike while capture is enabled.
  const effTab: TabId = quick
    ? (tab === 'debug' && debugEnabled ? 'debug' : 'chat')
    : (tab === 'debug' && !debugEnabled ? 'chat' : tab);

  // splitRootPath: "other-project/src/a.js" with extra_dirs [other-project] → { root: 'other-project', path: 'src/a.js' }
  const splitRootPath = (path: string): { root: string; path: string } => {
    for (const d of extraDirs) {
      if (path === d.name || path.startsWith(d.name + '/')) {
        return { root: d.name, path: path.slice(d.name.length).replace(/^\//, '') };
      }
    }
    return { root: '', path };
  };

  const pickQuickOpenFile = (path: string) => {
    const cur = useStore.getState().details[taskId] || emptyDetail();
    const { root, path: rel } = splitRootPath(path);
    const changed = !root && !!cur.changes?.files.some((f) => f.path === rel || f.path.endsWith('/' + rel));
    patchDetail(taskId, { tab: 'files', fileRoot: root, filePath: rel, fileMode: changed ? 'diff' : 'code' });
    setQuickOpen(false);
  };

  const saveTitle = async () => {
    setEditingTitle(false);
    const value = titleDraft.trim();
    if (!value || value === task.title) return;
    try {
      await api.patchTask(taskId, { title: value });
    } catch (err) {
      toast('error', 'Could not rename the task', (err as Error).message);
    }
  };

  const setApprovalMode = async (mode: ApprovalMode) => {
    setApprovalOpen(false);
    try {
      await api.patchTask(taskId, { approval_mode: mode });
      toast('info', `Approval mode: ${APPROVAL_INFO[mode].label}`, APPROVAL_INFO[mode].desc);
    } catch (err) {
      toast('error', 'Could not change the approval mode', (err as Error).message);
    }
  };

  const reloadContext = async () => {
    setBusy('reload');
    try {
      const res = await api.reloadContext(taskId);
      toast('success', 'Context reloaded', `New prompt epoch (${res.task?.prompt_epoch}). Memory, skills and AGENTS.md are re-read; the prompt cache restarts next turn.`);
      await refreshDetail(taskId);
    } catch (err) {
      toast('error', 'Could not reload context', (err as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const compact = async () => {
    setBusy('compact');
    try {
      const res = await api.compactTask(taskId);
      if (res.compacted) toast('success', 'Context compacted', `${res.removed} earlier messages summarized into a handoff note.`);
      else toast('info', 'Nothing to compact', String(res.reason || 'The conversation is still short.'));
      await refreshDetail(taskId);
    } catch (err) {
      toast('error', 'Compaction failed', (err as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const learn = async () => {
    setBusy('learn');
    try {
      const res = await api.learnNow(taskId);
      if (res.error) toast('error', 'Learning failed', String(res.error));
      else if (res.skipped) toast('info', 'Nothing learned', String(res.skipped));
      else if (!res.proposals) toast('info', 'Nothing new to learn', 'The reflection pass found nothing worth saving.');
      else toast('success', 'Reflection complete', `${res.proposals} proposal${res.proposals === 1 ? '' : 's'} processed — see Memory & learning.`);
    } catch (err) {
      toast('error', 'Learning failed', (err as Error).message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="tv" data-testid="task-view">
      <header className="tv__head">
        <div className="tv__titleblock">
          {editingTitle ? (
            <input
              ref={titleRef} className="tv__title-input" value={titleDraft}
              onChange={(e) => setTitleDraft(e.target.value)}
              onBlur={saveTitle}
              onKeyDown={(e) => { if (e.key === 'Enter') void saveTitle(); if (e.key === 'Escape') setEditingTitle(false); }}
              data-testid="task-title-input"
            />
          ) : (
            <button className="tv__title" onClick={() => { setTitleDraft(task.title); setEditingTitle(true); }} title="Click to rename" data-testid="task-title">
              {task.title}
            </button>
          )}
          {!quick && (
            <div className="tv__meta">
              <span className="tv__meta-chip" title={`Agent: ${agent?.name || task.agent_id}`}>
                <Bot size={12} />{agent?.name || task.agent_id}
              </span>
              <span className="tv__meta-chip mono" title={[task.workdir, ...extraDirs.map((e) => `${e.name}: ${e.path}`)].join('\n')}>
                <Folder size={12} />{shortenPath(task.workdir, 34)}
                {extraDirs.length > 0 && <b className="tv__meta-plus" title={extraDirs.map((e) => e.name).join(', ')}>+{extraDirs.length}</b>}
              </span>
            </div>
          )}
        </div>

        <div className="tv__controls">
          <ModelPicker task={task} />
          <EffortPicker task={task} />
          {!quick && <div className="pop-anchor" ref={approvalRef}>
            <button className={cls('approval-pill', task.approval_mode === 'yolo' && 'is-yolo', task.approval_mode === 'ask' && 'is-ask')} onClick={() => setApprovalOpen((o) => !o)} title="Approval mode" data-testid="approval-pill">
              <approval.icon size={13} />
              <span>{approvalLabel(task.approval_mode)}</span>
              <ChevronDown size={12} />
            </button>
            {approvalOpen && (
              <div className="popover" style={{ top: 'calc(100% + 6px)', right: 0, left: 'auto', minWidth: 290 }}>
                <div className="menu__label">Approval mode</div>
                {(Object.keys(APPROVAL_INFO) as ApprovalMode[]).map((mode) => {
                  const info = APPROVAL_INFO[mode];
                  const Icon = info.icon;
                  return (
                    <button key={mode} className={cls('menu__item', task.approval_mode === mode && 'is-active')} onClick={() => setApprovalMode(mode)} data-testid={`approval-option-${mode}`}>
                      <Icon size={14} />
                      <span className="grow"><b style={{ fontWeight: 600 }}>{info.label}</b><small>{info.desc}</small></span>
                      {task.approval_mode === mode && <Check size={13} className="menu__check" />}
                    </button>
                  );
                })}
              </div>
            )}
          </div>}
          {!quick && (
            <>
              <span className="tv__divider" />
              <button className="iconbtn" title="Reload context (new prompt epoch — re-reads memory, skills, AGENTS.md)" onClick={reloadContext} disabled={busy === 'reload'} data-testid="reload-context">
                <RefreshCw size={15} className={busy === 'reload' ? 'spin' : ''} />
              </button>
              <button className="iconbtn" title="Compact context now (summarize earlier messages)" onClick={compact} disabled={busy === 'compact'} data-testid="compact-context">
                <Minimize2 size={15} />
              </button>
              <button className="iconbtn" title="Learn from this task now (memory + skills)" onClick={learn} disabled={busy === 'learn'} data-testid="learn-now">
                <Sparkles size={15} className={busy === 'learn' ? 'spin' : ''} />
              </button>
            </>
          )}
        </div>
      </header>

      {(!quick || debugEnabled) && (
        <nav className="tv__tabs" role="tablist">
          {!quick && (
            <>
              <button role="tab" aria-selected={effTab === 'chat'} className={cls('tv__tab', effTab === 'chat' && 'is-active')} onClick={() => setTab('chat')} data-testid="tab-chat">
                <MessageSquare size={14} /><span>Chat</span>
              </button>
              <button role="tab" aria-selected={effTab === 'files'} className={cls('tv__tab', effTab === 'files' && 'is-active')} onClick={() => setTab('files')} onPointerEnter={() => preloadTab('files')} onFocus={() => preloadTab('files')} data-testid="tab-files">
                <FolderTree size={14} /><span>Files</span>
              </button>
              <button role="tab" aria-selected={effTab === 'changes'} className={cls('tv__tab', effTab === 'changes' && 'is-active')} onClick={() => setTab('changes')} onPointerEnter={() => preloadTab('changes')} onFocus={() => preloadTab('changes')} data-testid="tab-changes">
                <FileDiff size={14} /><span>Changes</span>
                {changeCount > 0 && <span className="tv__tab-badge" data-testid="changes-badge">{changeCount}</span>}
              </button>
              <button role="tab" aria-selected={effTab === 'review'} className={cls('tv__tab', effTab === 'review' && 'is-active')} onClick={() => setTab('review')} onPointerEnter={() => preloadTab('review')} onFocus={() => preloadTab('review')} data-testid="tab-review">
                <GitCompareArrows size={14} /><span>Review</span>
              </button>
              <button role="tab" aria-selected={effTab === 'workflow'} className={cls('tv__tab', effTab === 'workflow' && 'is-active')} onClick={() => setTab('workflow')} onPointerEnter={() => preloadTab('workflow')} onFocus={() => preloadTab('workflow')} data-testid="tab-workflow">
                <WorkflowIcon size={14} /><span>Workflow</span>
                {task.workflow_id && (task.workflow_state?.completed || []).length > 0 && <span className="tv__tab-badge" data-testid="workflow-badge" title="Completed workflow stages">{task.workflow_state!.completed!.length}</span>}
              </button>
            </>
          )}
          {quick && (
            <button role="tab" aria-selected={effTab === 'chat'} className={cls('tv__tab', effTab === 'chat' && 'is-active')} onClick={() => setTab('chat')} data-testid="tab-chat">
              <MessageSquare size={14} /><span>Chat</span>
            </button>
          )}
          {debugEnabled && (
            <button role="tab" aria-selected={effTab === 'debug'} className={cls('tv__tab', effTab === 'debug' && 'is-active')} onClick={() => setTab('debug')} data-testid="tab-debug" title="Captured model requests & responses (Settings → Agent & compaction → Debug)">
              <Bug size={14} /><span>Debug</span>
            </button>
          )}
        </nav>
      )}

      <div className="tv__body">
        <Suspense fallback={<div className="tv__loading">Loading…</div>}>
          {effTab === 'chat' && <ChatTab task={task} detail={d} />}
          {!quick && effTab === 'files' && <FilesTab task={task} detail={d} intent={filesIntent} />}
          {!quick && effTab === 'changes' && <ChangesTab task={task} detail={d} />}
          {!quick && effTab === 'review' && <ReviewTab task={task} />}
          {!quick && effTab === 'workflow' && <WorkflowTab task={task} />}
          {debugEnabled && effTab === 'debug' && <DebugTab task={task} />}
        </Suspense>
      </div>

      <QuickOpen taskId={taskId} open={quickOpen} onClose={() => setQuickOpen(false)} onPick={pickQuickOpenFile} />
    </div>
  );
}

export default TaskView;
