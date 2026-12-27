/* App shell: boot gate, connect screen, sidebar + main area + status bar. */

import { useEffect, useState } from 'react';
import { Menu } from 'lucide-react';
import { Sidebar } from './components/Sidebar';
import { StatusBar } from './components/StatusBar';
import { SalfaMark } from './components/SalfaMark';
import { ConnectScreen } from './components/ConnectScreen';
import { Landing } from './components/Landing';
import { NewTaskDialog } from './components/NewTaskDialog';
import { Toasts } from './components/ui';
import { TaskView } from './tabs/TaskView';
import { Pages } from './pages/Pages';
import { useStore } from './lib/store';

export default function App() {
  const booted = useStore((s) => s.booted);
  const conn = useStore((s) => s.conn);
  const active = useStore((s) => s.active);
  const sidebarOpen = useStore((s) => s.sidebarOpen);
  const setSidebarOpen = useStore((s) => s.setSidebarOpen);
  const tasks = useStore((s) => s.tasks);
  const [newTaskOpen, setNewTaskOpen] = useState(false);

  useEffect(() => {
    void useStore.getState().boot();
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
      <Sidebar onNewTask={() => setNewTaskOpen(true)} />
      {sidebarOpen && <div className="sidebar-backdrop" onClick={() => setSidebarOpen(false)} />}
      <main className="app__main">
        <div className="mobilebar" data-testid="mobilebar">
          <button className="iconbtn mobilebar__menu" onClick={() => setSidebarOpen(true)} aria-label="Open menu" data-testid="mobile-menu">
            <Menu size={18} />
          </button>
          <span className="mobilebar__title truncate">{title}</span>
        </div>
        {active?.kind === 'task' ? (
          <TaskView key={active.id} taskId={active.id} />
        ) : active?.kind === 'page' ? (
          <Pages page={active.page} param={active.param} />
        ) : (
          <Landing onNewTask={() => setNewTaskOpen(true)} />
        )}
      </main>
      <StatusBar />
      <Toasts />
      <NewTaskDialog open={newTaskOpen} onClose={() => setNewTaskOpen(false)} />
    </div>
  );
}
