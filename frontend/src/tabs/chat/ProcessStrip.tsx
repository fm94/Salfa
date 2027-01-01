/* Compact running-process strip shown above the task body while background commands run. */

import { useEffect, useState } from 'react';
import { Loader2, Square, SquareTerminal } from 'lucide-react';
import { api } from '../../lib/api';
import { useStore } from '../../lib/store';
import type { ProcessInfo } from '../../lib/types';

function elapsedSeconds(p: ProcessInfo): number {
  const start = Number(p.started_at || 0);
  const end = p.ended_at != null ? Number(p.ended_at) : Date.now() / 1000;
  return start ? Math.max(0, Math.floor(end - start)) : 0;
}

function formatElapsed(seconds: number): string {
  if (seconds < 60) return `${seconds}s`;
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  if (mins < 60) return `${mins}m ${secs}s`;
  return `${Math.floor(mins / 60)}h ${mins % 60}m`;
}

export function ProcessStrip({ taskId, processes }: { taskId: string; processes: ProcessInfo[] }) {
  const running = (processes || []).filter((p) => p.status === 'running');
  const toast = useStore((s) => s.toast);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (running.length === 0) return;
    const timer = window.setInterval(() => setTick((t) => t + 1), 1000);
    return () => window.clearInterval(timer);
  }, [running.length]);

  if (running.length === 0) return null;
  // `tick` is intentionally read so the elapsed label re-renders once per second.
  void tick;

  const stop = async (p: ProcessInfo) => {
    try {
      await api.killProcess(taskId, p.id);
    } catch (err) {
      toast('error', 'Could not stop process', (err as Error).message);
    }
  };

  return (
    <div className="procstrip" data-testid="process-strip" aria-label="Background processes">
      {running.map((p) => (
        <div key={p.id} className="procbar" data-testid="process-bar" data-process-id={p.id}>
          <Loader2 size={12} className="spin procbar__spin" aria-hidden="true" />
          <span className="procbar__state">running</span>
          <SquareTerminal size={12} className="procbar__icon" aria-hidden="true" />
          <code className="procbar__cmd" title={p.command}>{p.command}</code>
          <span className="procbar__time" title="Elapsed time">{formatElapsed(elapsedSeconds(p))}</span>
          <button
            type="button"
            className="procbar__kill"
            onClick={() => void stop(p)}
            title="Stop this background process"
            aria-label={`Stop process: ${p.command}`}
            data-testid="process-kill"
          >
            <Square size={10} />
          </button>
        </div>
      ))}
    </div>
  );
}
