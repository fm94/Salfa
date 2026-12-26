/* App shell: boot gate, connect screen, sidebar + main area + status bar. */

import { useEffect, useState } from 'react';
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

  return (
    <div className="app">
      <Sidebar onNewTask={() => setNewTaskOpen(true)} />
      <main className="app__main">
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
