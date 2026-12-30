/* Phone home: the default view on small screens — a clean list of quick chats and tasks
   (tap one to open it) plus New task / Quick chat buttons and a page menu icon. */

import { useMemo, useState } from 'react';
import {
  ChevronRight, LayoutGrid, MessagesSquare, Plus, Search, Zap,
} from 'lucide-react';
import { useStore } from '../lib/store';
import { cls, relativeTime, shortModel } from '../lib/format';
import { NAV_PAGES } from '../lib/nav';
import type { Task } from '../lib/types';
import { SalfaMark } from './SalfaMark';
import { Modal } from './ui';

function HomeRow({ task, agentName, unread }: { task: Task; agentName: string; unread: boolean }) {
  const openTask = useStore((s) => s.openTask);
  const quick = task.kind === 'quick';
  const chat = task.kind === 'chat';
  const simple = quick || chat;
  const running = task.status === 'running';
  const waiting = task.status === 'awaiting_approval' || task.status === 'awaiting_input';
  const sub = [
    simple ? '' : (agentName || task.agent_id),
    simple ? '' : shortModel(task.model),
    chat ? 'Complex chat' : null,
    running ? 'working…' : waiting ? 'needs you' : relativeTime(task.updated_at),
  ].filter(Boolean).join(' · ');
  return (
    <button
      type="button" className="home-row" data-testid="home-row" data-kind={task.kind} data-id={task.id}
      onClick={() => openTask(task.id)}
    >
      <span className="home-row__title">
        {quick && <Zap size={12} className="home-row__quick" />}
        {chat && <MessagesSquare size={12} className="home-row__quick" />}
        <span>{task.title}</span>
        {(unread || running || waiting) && <i className={cls('home-row__dot', (running || waiting) && 'is-busy')} />}
      </span>
      <span className="home-row__meta">{sub}</span>
    </button>
  );
}

export function HomeScreen({ onNewTask }: { onNewTask: () => void }) {
  const tasks = useStore((s) => s.tasks);
  const taskOrder = useStore((s) => s.taskOrder);
  const agents = useStore((s) => s.agents);
  const details = useStore((s) => s.details);
  const createQuickChat = useStore((s) => s.createQuickChat);
  const createComplexChat = useStore((s) => s.createComplexChat);
  const openPage = useStore((s) => s.openPage);
  const toast = useStore((s) => s.toast);
  const [pagesOpen, setPagesOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [creating, setCreating] = useState(false);

  const agentName = useMemo(() => Object.fromEntries(agents.map((a) => [a.id, a.name])), [agents]);
  const list = useMemo(() => {
    const q = query.trim().toLowerCase();
    return taskOrder.map((id) => tasks[id]).filter(Boolean).filter((t) =>
      !q || [t.title, t.model, agentName[t.agent_id] || ''].some((v) => (v || '').toLowerCase().includes(q)),
    );
  }, [taskOrder, tasks, query, agentName]);
  const quicks = list.filter((t) => t.kind === 'quick');
  const chats = list.filter((t) => t.kind === 'chat');
  const normals = list.filter((t) => t.kind !== 'quick' && t.kind !== 'chat');

  const startQuick = async () => {
    setCreating(true);
    try {
      await createQuickChat();
    } catch (err) {
      toast('error', 'Could not start a quick chat', (err as Error).message);
    } finally {
      setCreating(false);
    }
  };

  const startComplex = async () => {
    setCreating(true);
    try {
      await createComplexChat();
    } catch (err) {
      toast('error', 'Could not start a complex chat', (err as Error).message);
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="home" data-testid="home-list">
      <header className="home__head">
        <div className="home__brand"><SalfaMark size={26} /><span>Salfa</span></div>
        <button
          type="button" className="iconbtn home__pages-btn" onClick={() => setPagesOpen(true)}
          title="Tools, MCP servers, agents, skills, memory & settings" aria-label="Pages" data-testid="home-pages"
        >
          <LayoutGrid size={19} />
        </button>
      </header>

      <div className="home__actions">
        <button type="button" className="home__action home__action--primary" onClick={onNewTask} data-testid="home-new-task">
          <Plus size={16} strokeWidth={2.4} /><span>New task</span>
        </button>
        <button type="button" className="home__action" onClick={startQuick} disabled={creating} data-testid="home-quick-chat">
          <Zap size={15} /><span>Quick chat</span>
        </button>
        <button type="button" className="home__action" onClick={startComplex} disabled={creating} data-testid="home-complex-chat">
          <MessagesSquare size={15} /><span>Complex chat</span>
        </button>
      </div>

      <label className="home__search">
        <Search size={14} />
        <input
          className="home__search-input" placeholder="Search tasks…" value={query}
          onChange={(e) => setQuery(e.target.value)} aria-label="Search tasks" data-testid="home-search"
        />
      </label>

      <div className="home__scroll scroll-y">
        {quicks.length > 0 && (
          <section data-testid="home-quick-section">
            <h3 className="home__section"><Zap size={12} /> Quick chats <span className="home__count">{quicks.length}</span></h3>
            {quicks.map((t) => (
              <HomeRow key={t.id} task={t} agentName={agentName[t.agent_id] || t.agent_id} unread={!!details[t.id]?.unread} />
            ))}
          </section>
        )}
        {chats.length > 0 && (
          <section data-testid="home-chat-section">
            <h3 className="home__section"><MessagesSquare size={12} /> Complex chats <span className="home__count">{chats.length}</span></h3>
            {chats.map((t) => (
              <HomeRow key={t.id} task={t} agentName={agentName[t.agent_id] || t.agent_id} unread={!!details[t.id]?.unread} />
            ))}
          </section>
        )}
        {normals.length > 0 && (
          <section data-testid="home-task-section">
            <h3 className="home__section">Tasks <span className="home__count">{normals.length}</span></h3>
            {normals.map((t) => (
              <HomeRow key={t.id} task={t} agentName={agentName[t.agent_id] || t.agent_id} unread={!!details[t.id]?.unread} />
            ))}
          </section>
        )}
        {list.length === 0 && (
          <div className="home__empty" data-testid="home-empty">
            {query ? 'No tasks match your search.' : 'No tasks yet — start one above.'}
          </div>
        )}
      </div>

      <Modal
        open={pagesOpen} onClose={() => setPagesOpen(false)} width={430}
        title="Pages" subtitle="Tools, servers, agents and settings — away from your task list."
      >
        <div className="home__pages" data-testid="pages-sheet">
          {NAV_PAGES.map((p) => (
            <button
              key={p.page} type="button" className="home-page-row" data-testid={`home-page-${p.page}`}
              onClick={() => { setPagesOpen(false); openPage(p.page); }}
            >
              <p.icon size={16} /><span>{p.label}</span><ChevronRight size={14} />
            </button>
          ))}
        </div>
      </Modal>
    </div>
  );
}

export default HomeScreen;
