/* Left sidebar: brand, new task, task list with live status, navigation, connection chip. */

import { useMemo, useState } from 'react';
import {
  CheckCircle2, Download, GitPullRequest, MessagesSquare, Plus, Search, Trash2, X, XCircle, Zap,
} from 'lucide-react';
import { useStore } from '../lib/store';
import { ServerSwitcher } from './ServerSwitcher';
import { basename, cls, relativeTime, shortModel } from '../lib/format';
import { NAV_PAGES } from '../lib/nav';
import type { PageId, Task } from '../lib/types';
import { SalfaMark } from './SalfaMark';
import { Modal, Button } from './ui';

const NAV = NAV_PAGES;

function taskGlyphClass(task: Task, unread: boolean): string {
  if (task.status === 'running') return 'tg tg--running';
  if (task.status === 'awaiting_approval' || task.status === 'awaiting_input') return 'tg tg--awaiting';
  if (task.status === 'error') return 'tg tg--error';
  if (task.status === 'interrupted') return 'tg tg--interrupted';
  if (unread) return 'tg tg--done';
  return 'tg tg--idle';
}

function TaskGlyph({ task, unread }: { task: Task; unread: boolean }) {
  const life = task.lifecycle || 'active';
  if (life === 'done') return <CheckCircle2 size={15} className="task-life-icon is-done" data-testid="task-glyph" />;
  if (life === 'abandoned') return <XCircle size={15} className="task-life-icon is-abandoned" data-testid="task-glyph" />;
  return <span className={taskGlyphClass(task, unread)} data-testid="task-glyph" />;
}

function taskStateTag(task: Task): { label: string; tone: string } | null {
  const life = task.lifecycle || 'active';
  if (life === 'done') return { label: 'Done', tone: 'done' };
  if (life === 'abandoned') return { label: 'Abandoned', tone: 'abandoned' };
  if (task.status === 'running') return { label: 'Running', tone: 'running' };
  if (task.status === 'awaiting_approval' || task.status === 'awaiting_input') return { label: 'Waiting', tone: 'waiting' };
  if (task.status === 'error') return { label: 'Error', tone: 'error' };
  return null;
}

export function Sidebar({ onNewTask }: { onNewTask: () => void }) {
  const sidebarOpen = useStore((s) => s.sidebarOpen);
  const setSidebarOpen = useStore((s) => s.setSidebarOpen);
  const createQuickChat = useStore((s) => s.createQuickChat);
  const createComplexChat = useStore((s) => s.createComplexChat);
  const [creatingQuick, setCreatingQuick] = useState(false);
  const [creatingChat, setCreatingChat] = useState(false);
  const tasks = useStore((s) => s.tasks);
  const taskOrder = useStore((s) => s.taskOrder);
  const active = useStore((s) => s.active);
  const details = useStore((s) => s.details);
  const agents = useStore((s) => s.agents);
  const meta = useStore((s) => s.meta);
  const updateStatus = useStore((s) => s.updateStatus);
  const openTask = useStore((s) => s.openTask);
  const openPage = useStore((s) => s.openPage);
  const deleteTask = useStore((s) => s.deleteTask);
  const [query, setQuery] = useState('');
  const [confirmDelete, setConfirmDelete] = useState<Task | null>(null);
  const [deleting, setDeleting] = useState(false);

  const agentName = useMemo(() => {
    const map: Record<string, string> = {};
    for (const a of agents) map[a.id] = a.name;
    return map;
  }, [agents]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = taskOrder.map((id) => tasks[id]).filter(Boolean);
    if (!q) return list;
    return list.filter((t) =>
      [t.title, t.agent_id, agentName[t.agent_id] || '', t.model, t.workdir].some((v) => (v || '').toLowerCase().includes(q)),
    );
  }, [taskOrder, tasks, query, agentName]);

  const isPageActive = (page: PageId) => active && active.kind === 'page' && active.page === page;

  return (
    <aside className={cls('sidebar', sidebarOpen && 'is-open')} data-testid="sidebar">
      <div className="brand">
        <SalfaMark size={28} />
        <span className="brand__name">Salfa</span>
        <span className="brand__ver">v{meta?.version || '0.1.0'}</span>
        {updateStatus?.can_update && (
          <button
            type="button" className="brand__update" data-testid="update-badge"
            title={`Update ${updateStatus.latest_tag || updateStatus.latest_version || ''} available — open Settings → Update`}
            onClick={() => openPage('settings', 'update')}
          >
            <Download size={11} />
          </button>
        )}
      </div>

      <button className="sidebar__close iconbtn" onClick={() => setSidebarOpen(false)} title="Close menu" aria-label="Close menu">
        <X size={16} />
      </button>
      <div className="sidebar__top">
        <button className="newtask-btn" onClick={onNewTask} data-testid="new-task">
          <Plus size={16} strokeWidth={2.4} />
          <span>New task</span>
        </button>
        <button
          className="quickchat-btn" data-testid="quick-chat"
          title="Quick chat — no workspace, no context: just the quick-chat system prompt"
          disabled={creatingQuick}
          onClick={async () => {
            setCreatingQuick(true);
            await createQuickChat(); // always the local server — placeholder title, auto-titled from the first message
            setCreatingQuick(false);
          }}
        >
          <Zap size={14} />
          <span>Quick chat</span>
        </button>
        <button
          className="quickchat-btn complexchat-btn" data-testid="complex-chat"
          title="Complex chat — like a quick chat, with the tools chosen in Settings → Chats (files, shell, web, MCP/custom tools via the shell bridge)"
          disabled={creatingChat}
          onClick={async () => {
            setCreatingChat(true);
            await createComplexChat(); // quick-chat-like: local server, no workspace, auto-titled from the first message
            setCreatingChat(false);
          }}
        >
          <MessagesSquare size={14} />
          <span>Complex chat</span>
        </button>
        <div className="search">
          <Search size={13} />
          <input
            className="input" placeholder="Search tasks…" value={query}
            onChange={(e) => setQuery(e.target.value)} aria-label="Search tasks"
          />
        </div>
      </div>

      <div className="tasklist" data-testid="task-list">
        {filtered.length === 0 ? (
          <div className="tasklist__empty">{query ? 'No tasks match your search.' : 'No tasks yet. Create your first one.'}</div>
        ) : (
          (() => {
            const quickTasks = filtered.filter((t) => t.kind === 'quick');
            const chatTasks = filtered.filter((t) => t.kind === 'chat');
            const normalTasks = filtered.filter((t) => t.kind !== 'quick' && t.kind !== 'chat');
            const renderItem = (t: Task) => {
              const activeTask = active && active.kind === 'task' && active.id === t.id;
              const unread = !!details[t.id]?.unread;
              const isQuick = t.kind === 'quick';
              const isChat = t.kind === 'chat';
              const kindLabel = isQuick ? 'quick chat' : isChat ? 'complex chat' : 'task';
              const life = t.lifecycle || 'active';
              const stateTag = taskStateTag(t);
              const prCount = (t.prs || []).length;
              return (
                <div
                  key={t.id}
                  role="button" tabIndex={0}
                  className={cls(
                    'task-item', activeTask && 'is-active', isQuick && 'task-item--quick', isChat && 'task-item--chat',
                    `task-life-${life}`, stateTag?.tone === 'running' && 'task-item--running',
                  )}
                  onClick={() => openTask(t.id)}
                  onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openTask(t.id); } }}
                  data-testid={`task-item`} data-task-id={t.id} data-status={t.status} data-kind={t.kind || 'task'} data-lifecycle={life}
                >
                  <span className="task-item__glyph">
                    <TaskGlyph task={t} unread={unread} />
                  </span>
                  <span className="task-item__body">
                    <span className="task-item__title">
                      {isQuick && <Zap size={11} className="task-item__quickicon" />}
                      {isChat && <MessagesSquare size={11} className="task-item__chaticon" />}
                      {t.title}
                    </span>
                    <span className="task-item__meta">
                      {isQuick ? (
                        <>
                          <b>Quick chat</b>
                          <span className="dot">·</span>
                          <span>{shortModel(t.model)}</span>
                        </>
                      ) : isChat ? (
                        <>
                          <b>Complex chat</b>
                          <span className="dot">·</span>
                          <span>{shortModel(t.model)}</span>
                        </>
                      ) : (
                        <>
                          <b>{agentName[t.agent_id] || t.agent_id}</b>
                          <span className="dot">·</span>
                          <span>{shortModel(t.model)}</span>
                        </>
                      )}
                      {stateTag && (
                        <>
                          <span className="dot">·</span>
                          <span className={cls('task-state-tag', `is-${stateTag.tone}`)} data-testid="task-state-tag">{stateTag.label}</span>
                        </>
                      )}
                      <span className="dot">·</span>
                      <span>{relativeTime(t.updated_at)}</span>
                      {prCount > 0 && (
                        <span className="task-item__prs" title={`${prCount} pull request link${prCount === 1 ? '' : 's'}`} data-testid="task-pr-count">
                          <GitPullRequest size={10} />{prCount}
                        </span>
                      )}
                    </span>
                  </span>
                  {unread && !activeTask && <span className="task-item__unread" title="Finished while you were away" />}
                  <button
                    className="iconbtn task-item__del" title={`Delete ${kindLabel}`} aria-label={`Delete ${kindLabel}`}
                    data-testid={isQuick ? 'delete-quick-chat' : isChat ? 'delete-chat' : 'delete-task'}
                    onClick={(e) => { e.stopPropagation(); setConfirmDelete(t); }}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              );
            };
            return (
              <>
                {quickTasks.length > 0 && (
                  <>
                    <div className="tasklist__section" data-testid="quick-chats-section"><Zap size={11} /> Quick chats</div>
                    {quickTasks.map(renderItem)}
                  </>
                )}
                {chatTasks.length > 0 && (
                  <>
                    <div className="tasklist__section" data-testid="complex-chats-section"><MessagesSquare size={11} /> Complex chats</div>
                    {chatTasks.map(renderItem)}
                  </>
                )}
                {normalTasks.length > 0 && (quickTasks.length > 0 || chatTasks.length > 0) && <div className="tasklist__section">Tasks</div>}
                {normalTasks.map(renderItem)}
              </>
            );
          })()
        )}
      </div>

      <nav className="sidebar__nav">
        {NAV.map((n) => (
          <button key={n.page} className={cls('navitem', isPageActive(n.page) && 'is-active')} onClick={() => openPage(n.page)}>
            <n.icon size={15} />
            <span>{n.label}</span>
          </button>
        ))}
      </nav>

      <ServerSwitcher />

      <Modal
        open={!!confirmDelete}
        onClose={() => setConfirmDelete(null)}
        title={confirmDelete?.kind === 'quick' ? 'Delete this quick chat?' : confirmDelete?.kind === 'chat' ? 'Delete this complex chat?' : 'Delete this task?'}
        subtitle={confirmDelete ? (
          confirmDelete.kind === 'quick'
            ? `“${confirmDelete.title}” and its conversation will be removed from Salfa. Nothing on disk is touched.`
            : confirmDelete.kind === 'chat'
              ? `“${confirmDelete.title}” and its conversation plus attachments will be removed from Salfa. Nothing on disk is touched.`
              : `“${confirmDelete.title}” and its whole conversation will be removed from Salfa. Files in ${basename(confirmDelete.workdir)} are not touched.`
        ) : ''}
        width={440}
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirmDelete(null)}>Cancel</Button>
            <Button
              variant="danger" loading={deleting} data-testid="confirm-delete"
              onClick={async () => {
                if (!confirmDelete) return;
                setDeleting(true);
                await deleteTask(confirmDelete.id);
                setDeleting(false);
                setConfirmDelete(null);
              }}
            >{confirmDelete?.kind === 'quick' ? 'Delete quick chat' : confirmDelete?.kind === 'chat' ? 'Delete complex chat' : 'Delete task'}</Button>
          </>
        }
      >
        <div className="muted" style={{ fontSize: 12.5 }}>
          {confirmDelete?.kind === 'quick' ? 'The conversation is deleted permanently.' : confirmDelete?.kind === 'chat' ? 'The conversation and its attachments are deleted permanently.' : 'Running work for this task is stopped immediately.'}
        </div>
      </Modal>
    </aside>
  );
}
