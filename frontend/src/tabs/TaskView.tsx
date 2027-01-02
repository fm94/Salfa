/* Task view: header (title, agent, model, workdir, approval mode, actions) + tabs. */

import { lazy, Suspense, useEffect, useRef, useState, type FormEvent } from 'react';
import {
  Bot, Bug, Check, CheckCircle2, ChevronDown, Circle, ExternalLink, FileDiff, FolderTree, GitCompareArrows, GitPullRequest,
  MessageSquare, Minimize2, Plus, RefreshCw, Shield, ShieldAlert,
  ShieldCheck, Sparkles, StickyNote, Trash2, Workflow as WorkflowIcon, XCircle,
} from 'lucide-react';
import { api } from '../lib/api';
import { approvalLabel, cls } from '../lib/format';
import { emptyDetail, useStore } from '../lib/store';
import type { ApprovalMode, TabId, Task, TaskLifecycle } from '../lib/types';
import { Badge, Button, Modal, useDismissable } from '../components/ui';
import { QuickOpen } from '../components/QuickOpen';
import { SkillsMenu } from '../components/SkillsMenu';
import { TerminalPane } from '../components/TerminalPane';
import { ChatTab } from './ChatTab';
import { ProcessStrip } from './chat/ProcessStrip';
import type { FilesIntent } from './FilesTab';

// Non-chat tabs are code-split: CodeMirror (Files), diff tooling (Changes/Review), the workflow
// canvas and the debug viewer only load when the tab is opened. Chat stays in the main chunk.
// Hover/focus preloads the tab's chunk and idle time preloads the small ones so switching tabs
// does not pay the dynamic-import cost on Windows.
const loadFilesTab = () => import('./FilesTab');
const loadNotesTab = () => import('./NotesTab');
const loadChangesTab = () => import('./ChangesTab');
const loadReviewTab = () => import('./ReviewTab');
const loadWorkflowTab = () => import('./WorkflowTab');
const loadDebugTab = () => import('./DebugTab');
const TAB_LOADERS: Record<string, () => Promise<unknown>> = {
  notes: loadNotesTab,
  files: loadFilesTab,
  changes: loadChangesTab,
  review: loadReviewTab,
  workflow: loadWorkflowTab,
  debug: loadDebugTab,
};
function preloadTab(id: string) {
  void TAB_LOADERS[id]?.().catch(() => undefined);
}
const NotesTab = lazy(() => loadNotesTab().then((m) => ({ default: m.NotesTab })));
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

const LIFECYCLE_INFO: Record<TaskLifecycle, { label: string; desc: string; icon: typeof Circle }> = {
  active: { label: 'Active', desc: 'Open task — still in progress or waiting for you.', icon: Circle },
  done: { label: 'Done', desc: 'Completed — kept in the list with a green check.', icon: CheckCircle2 },
  abandoned: { label: 'Abandoned', desc: 'Stopped without finishing — dimmed in the list.', icon: XCircle },
};

function TaskStateIcon({ life, size = 13 }: { life: TaskLifecycle; size?: number }) {
  const Icon = (LIFECYCLE_INFO[life] || LIFECYCLE_INFO.active).icon;
  return <Icon size={size} />;
}

function applyTaskToStore(task: Task): void {
  useStore.setState((s) => ({ tasks: { ...s.tasks, [task.id]: task } }));
}

export function TaskView({ taskId }: { taskId: string }) {
  const task = useStore((s) => s.tasks[taskId]);
  const detail = useStore((s) => s.details[taskId]);
  const agents = useStore((s) => s.agents);
  const settings = useStore((s) => s.settings);
  const patchDetail = useStore((s) => s.patchDetail);
  const toast = useStore((s) => s.toast);
  const refreshDetail = useStore((s) => s.refreshDetail);
  const [approvalOpen, setApprovalOpen] = useState(false);
  const [stateOpen, setStateOpen] = useState(false);
  const [prOpen, setPrOpen] = useState(false);
  const [prRoot, setPrRoot] = useState('');
  const [prUrl, setPrUrl] = useState('');
  const [prError, setPrError] = useState('');
  const [prBusy, setPrBusy] = useState<string | null>(null);
  const [editingTitle, setEditingTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [quickOpen, setQuickOpen] = useState(false);
  const [filesIntent, setFilesIntent] = useState<FilesIntent | null>(null);
  const approvalRef = useDismissable<HTMLDivElement>(approvalOpen, () => setApprovalOpen(false));
  const stateRef = useDismissable<HTMLDivElement>(stateOpen, () => setStateOpen(false));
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
    if (taskKind !== 'task') return;
    const t1 = window.setTimeout(() => {
      preloadTab('notes');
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
    if (taskKind !== 'task') return;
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
  }, [taskId, taskKind, patchDetail]);

  if (!task) {
    return <div className="tv tv--loading"><span className="tg tg--running" /> Loading task…</div>;
  }
  const d = detail || emptyDetail();
  const agent = agents.find((a) => a.id === task.agent_id);
  const tab = d.tab;
  const changeCount = d.changes?.summary.files || 0;
  const approval = APPROVAL_INFO[task.approval_mode] || APPROVAL_INFO.auto;
  const lifecycle: TaskLifecycle = task.lifecycle || 'active';
  const lifeInfo = LIFECYCLE_INFO[lifecycle] || LIFECYCLE_INFO.active;
  const prs = task.prs || [];
  const notesCount = (task.notes || []).length;
  const workflowSteps = task.workflow?.steps || [];
  const workflowDone = workflowSteps.filter((s) => s.status === 'done').length;

  const setTab = (t: TabId) => patchDetail(taskId, { tab: t });

  const quick = task.kind === 'quick';
  // Quick chats are chat-only: no workspace, no task tabs, no task controls.
  const simpleChat = quick;
  const fullTask = !simpleChat;
  const extraDirs = task.extra_dirs || [];
  const wsRoots = [
    ...(task.workdir ? [{ name: task.workdir.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || 'root', path: task.workdir, primary: true }] : []),
    ...extraDirs.map((e) => ({ name: e.name, path: e.path, primary: false })),
  ];

  const setLifecycle = async (next: TaskLifecycle) => {
    setStateOpen(false);
    if (next === lifecycle) return;
    try {
      const res = await api.patchTask(taskId, { lifecycle: next });
      applyTaskToStore(res.task);
      toast('info', `Task marked ${LIFECYCLE_INFO[next].label.toLowerCase()}`, LIFECYCLE_INFO[next].desc);
    } catch (err) {
      toast('error', 'Could not change the task state', (err as Error).message);
    }
  };

  const openPrModal = () => {
    setPrRoot(wsRoots[0]?.name || '');
    setPrError('');
    setPrOpen(true);
  };

  const addPr = async (e: FormEvent) => {
    e.preventDefault();
    const url = prUrl.trim();
    if (!url) {
      setPrError('Paste the pull request link (https://…).');
      return;
    }
    setPrBusy('add');
    setPrError('');
    try {
      const res = await api.addPr(taskId, { root: prRoot, url });
      applyTaskToStore(res.task);
      setPrUrl('');
      toast('success', 'PR link saved', res.task.prs?.[res.task.prs.length - 1]?.title || url);
    } catch (err) {
      setPrError((err as Error).message);
    } finally {
      setPrBusy(null);
    }
  };

  const removePr = async (prId: string) => {
    setPrBusy(prId);
    setPrError('');
    try {
      const res = await api.deletePr(taskId, prId);
      applyTaskToStore(res.task);
    } catch (err) {
      toast('error', 'Could not remove the PR link', (err as Error).message);
    } finally {
      setPrBusy(null);
    }
  };
  const debugEnabled = !!settings?.debug.enabled;
  // Quick chats have no tabs, except Chat + Debug while capture is enabled.
  const taskTab: TabId = tab === 'debug' && !debugEnabled ? 'chat' : tab;
  const effTab: TabId = simpleChat
    ? (tab === 'debug' && debugEnabled ? 'debug' : 'chat')
    : taskTab;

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

  const toggleWorkflow = async () => {
    if (quick || busy) return;
    const next = !task.workflow_enabled;
    setBusy('workflow');
    try {
      const res = await api.patchTask(taskId, { workflow_enabled: next });
      applyTaskToStore(res.task);
      toast(
        'info',
        next ? 'Workflow planning enabled' : 'Workflow planning disabled',
        next ? 'The planning instructions and tools are injected; the agent creates the workflow plan on its next prompt.' : 'Workflow instructions, tools and status are no longer sent for this task.',
      );
    } catch (err) {
      toast('error', 'Could not change workflow planning', (err as Error).message);
    } finally {
      setBusy(null);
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
        </div>

        <div className="tv__controls">
          <SkillsMenu task={task} />
          {fullTask && (
            <button
              type="button"
              className={cls('state-pill wf-toggle', !!task.workflow_enabled && 'is-on')}
              onClick={() => void toggleWorkflow()}
              disabled={busy === 'workflow'}
              aria-pressed={!!task.workflow_enabled}
              title={task.workflow_enabled
                ? 'Workflow planning is on: the agent is instructed to generate and maintain an Execution plan (Workflow tab). Click to turn it off.'
                : 'Workflow planning is off: no workflow instructions or tools are sent. Click to turn it on so the agent generates the workflow.'}
              data-testid="workflow-toggle" data-enabled={task.workflow_enabled ? '1' : '0'}
            >
              <WorkflowIcon size={12} className={busy === 'workflow' ? 'spin' : ''} />
              <span>Workflow</span>
              <b className="wf-toggle__state" data-testid="workflow-toggle-state">{task.workflow_enabled ? 'on' : 'off'}</b>
            </button>
          )}
          <div className="pop-anchor" ref={stateRef}>
            <button
              className={cls('state-pill', `is-${lifecycle}`)}
              onClick={() => setStateOpen((o) => !o)}
              title={`Task state: ${lifeInfo.label}`}
              data-testid="task-state-pill"
            >
              <TaskStateIcon life={lifecycle} />
              <span>{lifeInfo.label}</span>
              <ChevronDown size={12} />
            </button>
            {stateOpen && (
              <div className="popover state-menu" style={{ top: 'calc(100% + 6px)', right: 0, left: 'auto', minWidth: 260 }} data-testid="task-state-menu">
                <div className="menu__label">Task state</div>
                {(Object.keys(LIFECYCLE_INFO) as TaskLifecycle[]).map((life) => {
                  const info = LIFECYCLE_INFO[life];
                  return (
                    <button
                      key={life}
                      className={cls('menu__item', lifecycle === life && 'is-active')}
                      onClick={() => void setLifecycle(life)}
                      data-testid={`task-state-option-${life}`}
                    >
                      <TaskStateIcon life={life} size={14} />
                      <span className="grow"><b style={{ fontWeight: 600 }}>{info.label}</b><small>{info.desc}</small></span>
                      {lifecycle === life && <CheckCircle2 size={13} className="menu__check" />}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
          {fullTask && (
            <button
              className={cls('pr-pill', prs.length > 0 && 'has-prs')}
              onClick={openPrModal}
              title="Pull request links for this task"
              data-testid="pr-button"
            >
              <GitPullRequest size={14} />
              <span>PRs</span>
              {prs.length > 0 && <b className="pr-pill__count" data-testid="pr-count">{prs.length}</b>}
            </button>
          )}
          {fullTask && (
            <span className="tv__meta-chip tv__agent" title={`Agent: ${agent?.name || task.agent_id}`} data-testid="task-agent-chip">
              <Bot size={12} />{agent?.name || task.agent_id}
            </span>
          )}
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
          {fullTask && (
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

      <div className="tv__workspace">
        <div className="tv__content">
      {(!simpleChat || debugEnabled) && (
        <nav className="tv__tabs" role="tablist">
          {fullTask && (
            <>
              <button role="tab" aria-selected={effTab === 'chat'} className={cls('tv__tab', effTab === 'chat' && 'is-active')} onClick={() => setTab('chat')} data-testid="tab-chat">
                <MessageSquare size={14} /><span>Chat</span>
              </button>
              <button role="tab" aria-selected={effTab === 'notes'} className={cls('tv__tab', effTab === 'notes' && 'is-active')} onClick={() => setTab('notes')} onPointerEnter={() => preloadTab('notes')} onFocus={() => preloadTab('notes')} data-testid="tab-notes">
                <StickyNote size={14} /><span>Notes</span>
                {notesCount > 0 && <span className="tv__tab-badge" data-testid="notes-badge">{notesCount}</span>}
              </button>
              <button role="tab" aria-selected={effTab === 'files'} className={cls('tv__tab', effTab === 'files' && 'is-active')} onClick={() => setTab('files')} onPointerEnter={() => preloadTab('files')} onFocus={() => preloadTab('files')} data-testid="tab-files">
                <FolderTree size={14} /><span>Files</span>
              </button>
              {fullTask && (
              <>
              <button role="tab" aria-selected={effTab === 'changes'} className={cls('tv__tab', effTab === 'changes' && 'is-active')} onClick={() => setTab('changes')} onPointerEnter={() => preloadTab('changes')} onFocus={() => preloadTab('changes')} data-testid="tab-changes">
                <FileDiff size={14} /><span>Changes</span>
                {changeCount > 0 && <span className="tv__tab-badge" data-testid="changes-badge">{changeCount}</span>}
              </button>
              <button role="tab" aria-selected={effTab === 'review'} className={cls('tv__tab', effTab === 'review' && 'is-active')} onClick={() => setTab('review')} onPointerEnter={() => preloadTab('review')} onFocus={() => preloadTab('review')} data-testid="tab-review">
                <GitCompareArrows size={14} /><span>Review</span>
              </button>
              <button role="tab" aria-selected={effTab === 'workflow'} className={cls('tv__tab', effTab === 'workflow' && 'is-active')} onClick={() => setTab('workflow')} onPointerEnter={() => preloadTab('workflow')} onFocus={() => preloadTab('workflow')} data-testid="tab-workflow">
                <WorkflowIcon size={14} /><span>Workflow</span>
                {workflowSteps.length > 0 && (
                  <span className="tv__tab-badge" data-testid="workflow-badge" title={`Workflow progress: ${workflowDone}/${workflowSteps.length} steps done`}>
                    {workflowDone}/{workflowSteps.length}
                  </span>
                )}
              </button>
              </>
              )}
            </>
          )}
          {simpleChat && (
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

      <ProcessStrip taskId={task.id} processes={d.processes || []} />

      <div className="tv__body">
        <Suspense fallback={<div className="tv__loading">Loading…</div>}>
          {effTab === 'chat' && <ChatTab task={task} detail={d} />}
          {fullTask && effTab === 'notes' && <NotesTab task={task} />}
          {fullTask && effTab === 'files' && <FilesTab task={task} detail={d} intent={filesIntent} />}
          {fullTask && effTab === 'changes' && <ChangesTab task={task} detail={d} />}
          {fullTask && effTab === 'review' && <ReviewTab task={task} />}
          {fullTask && effTab === 'workflow' && <WorkflowTab task={task} />}
          {debugEnabled && effTab === 'debug' && <DebugTab task={task} />}
        </Suspense>
      </div>
        </div>
        {fullTask && <TerminalPane key={task.id} task={task} />}
      </div>

      <Modal
        open={prOpen}
        onClose={() => setPrOpen(false)}
        title="Pull requests"
        subtitle="Link the pull requests opened for this task (one per repository/folder)."
        width={580}
      >
        <div className="prs" data-testid="pr-dialog">
          {prs.length === 0 ? (
            <div className="prs__empty">
              No PR links yet. When you open a pull request in one of this task's repositories, paste its link below so it stays attached to the task.
            </div>
          ) : (
            <div className="prs__list">
              {prs.map((pr) => (
                <div key={pr.id} className="pr-row" data-testid="pr-item" data-pr-id={pr.id} data-pr-url={pr.url}>
                  <div className="pr-row__main">
                    <div className="pr-row__title">
                      <a href={pr.url} target="_blank" rel="noreferrer noopener" data-testid="pr-link">{pr.title || pr.url}</a>
                      <Badge tone="neutral" className="mono">{pr.root || pr.repo || 'repo'}</Badge>
                    </div>
                    <div className="pr-row__url mono truncate" title={pr.url}>{pr.url}</div>
                  </div>
                  <a className="iconbtn" href={pr.url} target="_blank" rel="noreferrer noopener" title="Open PR in browser" aria-label="Open PR in browser">
                    <ExternalLink size={13} />
                  </a>
                  <button
                    type="button"
                    className="iconbtn iconbtn--danger"
                    title="Remove PR link"
                    aria-label="Remove PR link"
                    disabled={prBusy === pr.id}
                    onClick={() => void removePr(pr.id)}
                    data-testid="pr-remove"
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              ))}
            </div>
          )}
          <form className="pr-form" onSubmit={(e) => void addPr(e)} data-testid="pr-form">
            <div className="pr-form__grid">
              <label className="field">
                <span className="field__label">Repository / folder</span>
                <span className="select-wrap">
                  <select className="select" value={prRoot} onChange={(e) => setPrRoot(e.target.value)} data-testid="pr-root">
                    {wsRoots.map((r) => (
                      <option key={`${r.name}:${r.path}`} value={r.name}>{r.name}{r.primary ? ' (primary)' : ''}</option>
                    ))}
                  </select>
                </span>
              </label>
              <label className="field pr-form__url">
                <span className="field__label">PR link</span>
                <input
                  className="input" placeholder="https://github.com/owner/repo/pull/123"
                  value={prUrl} onChange={(e) => setPrUrl(e.target.value)} data-testid="pr-url"
                />
              </label>
            </div>
            {prError && <div className="inline-error" data-testid="pr-error">{prError}</div>}
            <div className="row">
              <span className="grow" />
              <Button variant="primary" size="sm" icon={Plus} type="submit" loading={prBusy === 'add'} data-testid="pr-submit">Add PR link</Button>
            </div>
          </form>
        </div>
      </Modal>

      <QuickOpen taskId={taskId} open={quickOpen} onClose={() => setQuickOpen(false)} onPick={pickQuickOpenFile} />
    </div>
  );
}

export default TaskView;
