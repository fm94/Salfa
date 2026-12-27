/* Left sidebar: brand, new task, task list with live status, navigation, connection chip. */

import { useMemo, useState } from 'react';
import {
  BookOpen, Bot, Brain, Plug, Plus, Search, Settings, Trash2, Wrench, X, Zap,
} from 'lucide-react';
import { useStore, type ActiveView } from '../lib/store';
import { basename, cls, relativeTime, shortModel } from '../lib/format';
import type { PageId, Task } from '../lib/types';
import { SalfaMark } from './SalfaMark';
import { Modal, Button } from './ui';

const NAV: { page: PageId; label: string; icon: typeof Wrench }[] = [
  { page: 'tools', label: 'Tools', icon: Wrench },
  { page: 'mcp', label: 'MCP servers', icon: Plug },
  { page: 'agents', label: 'Agents', icon: Bot },
  { page: 'skills', label: 'Skills', icon: BookOpen },
  { page: 'memory', label: 'Memory & learning', icon: Brain },
  { page: 'settings', label: 'Settings', icon: Settings },
];

export function taskGlyphClass(task: Task, unread: boolean): string {
  if (task.status === 'running') return 'tg tg--running';
  if (task.status === 'awaiting_approval' || task.status === 'awaiting_input') return 'tg tg--awaiting';
  if (task.status === 'error') return 'tg tg--error';
  if (task.status === 'interrupted') return 'tg tg--interrupted';
  if (unread) return 'tg tg--done';
  return 'tg tg--idle';
}

export function Sidebar({ onNewTask }: { onNewTask: () => void }) {
  const sidebarOpen = useStore((s) => s.sidebarOpen);
  const setSidebarOpen = useStore((s) => s.setSidebarOpen);
  const createTask = useStore((s) => s.createTask);
  const [creatingQuick, setCreatingQuick] = useState(false);
  const tasks = useStore((s) => s.tasks);
  const taskOrder = useStore((s) => s.taskOrder);
  const active = useStore((s) => s.active);
  const details = useStore((s) => s.details);
  const agents = useStore((s) => s.agents);
  const conn = useStore((s) => s.conn);
  const wsOpen = useStore((s) => s.wsOpen);
  const meta = useStore((s) => s.meta);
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
  const host = meta?.home ? 'local' : 'remote';

  return (
    <aside className={cls('sidebar', sidebarOpen && 'is-open')} data-testid="sidebar">
      <div className="brand">
        <SalfaMark size={28} />
        <span className="brand__name">Salfa</span>
        <span className="brand__ver">v{meta?.version || '0.1.0'}</span>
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
            await createTask({ kind: 'quick' }); // placeholder title "Quick chat"; auto-titled from the first message
            setCreatingQuick(false);
          }}
        >
          <Zap size={14} />
          <span>Quick chat</span>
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
            const normalTasks = filtered.filter((t) => t.kind !== 'quick');
            const renderItem = (t: Task) => {
              const activeTask = active && active.kind === 'task' && active.id === t.id;
              const unread = !!details[t.id]?.unread;
              const isQuick = t.kind === 'quick';
              return (
                <div
                  key={t.id}
                  role="button" tabIndex={0}
                  className={cls('task-item', activeTask && 'is-active', isQuick && 'task-item--quick')}
                  onClick={() => openTask(t.id)}
                  onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openTask(t.id); } }}
                  data-testid={`task-item`} data-task-id={t.id} data-status={t.status} data-kind={t.kind || 'task'}
                >
                  <span className="task-item__glyph">
                    <span className={taskGlyphClass(t, unread)} data-testid="task-glyph" />
                  </span>
                  <span className="task-item__body">
                    <span className="task-item__title">
                      {isQuick && <Zap size={11} className="task-item__quickicon" />}
                      {t.title}
                    </span>
                    <span className="task-item__meta">
                      {isQuick ? (
                        <>
                          <b>Quick chat</b>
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
                      <span className="dot">·</span>
                      <span>{relativeTime(t.updated_at)}</span>
                    </span>
                  </span>
                  {unread && !activeTask && <span className="task-item__unread" title="Finished while you were away" />}
                  <button
                    className="iconbtn task-item__del" title={isQuick ? 'Delete quick chat' : 'Delete task'} aria-label={isQuick ? 'Delete quick chat' : 'Delete task'}
                    data-testid={isQuick ? 'delete-quick-chat' : 'delete-task'}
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
                {normalTasks.length > 0 && quickTasks.length > 0 && <div className="tasklist__section">Tasks</div>}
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

      <div className="conn" title={wsOpen ? 'Connected — live updates flowing' : 'Reconnecting to the backend…'}>
        <span className={cls('conn__dot', wsOpen ? 'is-on' : 'is-off')} />
        <span className="conn__text">{conn === 'connected' ? (wsOpen ? 'Live' : 'Reconnecting…') : 'Offline'} · {host}</span>
      </div>

      <Modal
        open={!!confirmDelete}
        onClose={() => setConfirmDelete(null)}
        title={confirmDelete?.kind === 'quick' ? 'Delete this quick chat?' : 'Delete this task?'}
        subtitle={confirmDelete ? (confirmDelete.kind === 'quick' ? `“${confirmDelete.title}” and its conversation will be removed from Salfa. Nothing on disk is touched.` : `“${confirmDelete.title}” and its whole conversation will be removed from Salfa. Files in ${basename(confirmDelete.workdir)} are not touched.`) : ''}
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
            >{confirmDelete?.kind === 'quick' ? 'Delete quick chat' : 'Delete task'}</Button>
          </>
        }
      >
        <div className="muted" style={{ fontSize: 12.5 }}>
          {confirmDelete?.kind === 'quick' ? 'The conversation is deleted permanently.' : 'Running work for this task is stopped immediately.'}
        </div>
      </Modal>
    </aside>
  );
}

export function isTaskActive(active: ActiveView, id: string): boolean {
  return !!active && active.kind === 'task' && active.id === id;
}
