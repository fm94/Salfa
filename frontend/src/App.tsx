/* App shell: boot gate, connect screen, sidebar + main area + status bar. */

import { lazy, Suspense, useEffect, useState } from 'react';
import { ArrowLeft } from 'lucide-react';
import { Sidebar } from './components/Sidebar';
import { StatusBar } from './components/StatusBar';
import { SalfaMark } from './components/SalfaMark';
import { ConnectScreen } from './components/ConnectScreen';
import { HomeScreen } from './components/HomeScreen';
import { Landing } from './components/Landing';
import { NewTaskDialog } from './components/NewTaskDialog';
import { Toasts } from './components/ui';
import { useStore } from './lib/store';

// Pages (Tools, MCP, Agents, Skills, Memory, Settings) load on demand — keeps the initial
// bundle to the task workspace and defers the settings/codepath-heavy chunks.
const Pages = lazy(() => import('./pages/Pages').then((m) => ({ default: m.Pages })));
// TaskView (chat transcript, markdown + highlight.js, composer, quick open, model picker) is
// also split out: the landing/home screen and boot path only need the shell.
const TaskView = lazy(() => import('./tabs/TaskView').then((m) => ({ default: m.TaskView })));

export default function App() {
  const booted = useStore((s) => s.booted);
  const conn = useStore((s) => s.conn);
  const active = useStore((s) => s.active);
  const sidebarOpen = useStore((s) => s.sidebarOpen);
  const setSidebarOpen = useStore((s) => s.setSidebarOpen);
  const tasks = useStore((s) => s.tasks);
  const mobile = useStore((s) => s.mobile);
  const [newTaskOpen, setNewTaskOpen] = useState(false);
  const [newTaskMode, setNewTaskMode] = useState<'task' | 'chat'>('task');
  const openNewTask = () => { setNewTaskMode('task'); setNewTaskOpen(true); };
  const openNewChat = () => { setNewTaskMode('chat'); setNewTaskOpen(true); };

  useEffect(() => {
    void useStore.getState().boot();
  }, []);

  // Track the phone breakpoint (<= 860px): phones land on the task list and use the
  // back button in the top bar instead of the desktop sidebar.
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia('(max-width: 860px)');
    const onChange = () => useStore.getState().setMobile(mq.matches);
    onChange();
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  if (!booted) {
    return (
      <div className="boot">
        <div className="boot__inner">
          <SalfaMark size={44} />
          <span>Starting Salfa…</span>
        </div>
      </div>
    );
  }

  if (conn === 'need_connection') return <ConnectScreen />;

  const activeTask = active?.kind === 'task' ? tasks[active.id] : undefined;
  const title = active?.kind === 'task' ? (activeTask?.title || 'Task') : active?.kind === 'page' ? active.page : 'Salfa';

  return (
    <div className={sidebarOpen ? 'app is-sidebar-open' : 'app'}>
      <Sidebar onNewTask={openNewTask} onNewChat={openNewChat} />
      {sidebarOpen && <div className="sidebar-backdrop" onClick={() => setSidebarOpen(false)} />}
      <main className="app__main">
        {active?.kind !== 'home' && (
          <div className="mobilebar" data-testid="mobilebar">
            <button
              className="iconbtn mobilebar__menu" onClick={() => useStore.getState().openHome()}
              aria-label="Back to tasks" title="Back to tasks" data-testid="mobile-home"
            >
              <ArrowLeft size={18} />
            </button>
            <span className="mobilebar__title truncate">{title}</span>
          </div>
        )}
        {active?.kind === 'task' ? (
          <Suspense fallback={null}><TaskView key={active.id} taskId={active.id} /></Suspense>
        ) : active?.kind === 'page' ? (
          <Suspense fallback={null}><Pages page={active.page} param={active.param} /></Suspense>
        ) : mobile ? (
          <HomeScreen onNewTask={openNewTask} onNewChat={openNewChat} />
        ) : (
          <Landing onNewTask={openNewTask} />
        )}
      </main>
      <StatusBar />
      <Toasts />
      <NewTaskDialog open={newTaskOpen} onClose={() => setNewTaskOpen(false)} mode={newTaskMode} />
    </div>
  );
}
