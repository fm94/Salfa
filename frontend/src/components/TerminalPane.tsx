/* Collapsible right-side terminal panel for regular tasks. The backend opens a PTY shell in
   the task's main working directory over an authenticated WebSocket; this panel shows the
   output, sends a line per Enter, keeps the session alive while collapsed and offers
   Ctrl+C / restart / clear. */

import { useCallback, useEffect, useRef, useState } from 'react';
import { ChevronRight, Loader2, RotateCcw, Terminal, Trash2 } from 'lucide-react';
import { getApiBase, getToken } from '../lib/api';
import { cls } from '../lib/format';
import type { Task } from '../lib/types';

const LS_OPEN = 'salfa.terminal.open';
const MAX_OUTPUT_CHARS = 200_000;

type TermStatus = 'idle' | 'connecting' | 'ready' | 'closed' | 'error';

function readOpenPreference(): boolean {
  try {
    return localStorage.getItem(LS_OPEN) === '1';
  } catch {
    return false;
  }
}

/** Strip ANSI escape sequences and normalize PTY line endings for a plain-text terminal. */
function cleanTerminalOutput(raw: string): string {
  let out = raw;
  // OSC (window title, etc.)
  out = out.replace(/\x1b\][^\x07]*(?:\x07|\x1b\\)/g, '');
  // CSI (colors, cursor movement, bracketed paste…)
  out = out.replace(/\x1b\[[0-?]*[ -/]*[@-~]/g, '');
  // Other two-byte escapes
  out = out.replace(/\x1b[@-_]/g, '');
  out = out.replace(/\r\n/g, '\n');
  out = out.replace(/\r/g, '');
  // Backspaces erase the previous character on the current line.
  if (out.includes('\b')) {
    const lines = out.split('\n').map((line) => {
      const stack: string[] = [];
      for (const ch of line) {
        if (ch === '\b') stack.pop();
        else stack.push(ch);
      }
      return stack.join('');
    });
    out = lines.join('\n');
  }
  return out;
}

function terminalWsUrl(taskId: string): string {
  const base = getApiBase();
  const u = new URL(base);
  const proto = u.protocol === 'https:' ? 'wss:' : 'ws:';
  const prefix = u.pathname.replace(/\/+$/, '');
  return `${proto}//${u.host}${prefix}/api/tasks/${encodeURIComponent(taskId)}/terminal/ws`;
}

function shortDir(path: string): string {
  const parts = path.replace(/[\\/]+$/, '').split(/[\\/]/).filter(Boolean);
  if (parts.length <= 2) return parts.join('/') || path;
  return `…/${parts.slice(-2).join('/')}`;
}

export function TerminalPane({ task }: { task: Task }) {
  const [open, setOpen] = useState(readOpenPreference);
  const [started, setStarted] = useState(readOpenPreference);
  const [status, setStatus] = useState<TermStatus>('idle');
  const [output, setOutput] = useState('');
  const [input, setInput] = useState('');
  const [cwd, setCwd] = useState(task.workdir);
  const [shellName, setShellName] = useState('');
  const [nonce, setNonce] = useState(0);
  const sockRef = useRef<WebSocket | null>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const historyRef = useRef<string[]>([]);
  const historyIdxRef = useRef(-1);

  const setPanelOpen = useCallback((next: boolean) => {
    setOpen(next);
    try { localStorage.setItem(LS_OPEN, next ? '1' : '0'); } catch { /* private mode */ }
    if (next) {
      setStarted(true);
      requestAnimationFrame(() => inputRef.current?.focus());
    }
  }, []);

  const append = useCallback((chunk: string) => {
    if (!chunk) return;
    setOutput((prev) => {
      const next = prev + chunk;
      return next.length > MAX_OUTPUT_CHARS ? next.slice(next.length - MAX_OUTPUT_CHARS) : next;
    });
  }, []);

  // Reset the session whenever the selected task changes (TaskView may be reused).
  useEffect(() => {
    setOutput('');
    setInput('');
    setStatus('idle');
    setCwd(task.workdir);
    setShellName('');
    historyRef.current = [];
    historyIdxRef.current = -1;
    setStarted(open);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [task.id]);

  // Connect only after the panel has been opened once; collapsing keeps the session alive.
  useEffect(() => {
    if (!started || !task.workdir) return;
    setStatus('connecting');
    setOutput('');
    setShellName('');
    setCwd(task.workdir);
    let sock: WebSocket;
    try {
      sock = new WebSocket(terminalWsUrl(task.id), ['salfa', getToken()]);
    } catch {
      sock = new WebSocket(`${terminalWsUrl(task.id)}?token=${encodeURIComponent(getToken())}`);
    }
    sockRef.current = sock;
    let disposed = false;
    sock.onmessage = (ev) => {
      if (disposed) return;
      try {
        const msg = JSON.parse(String(ev.data)) as { type?: string; data?: string; cwd?: string; shell?: string; message?: string };
        if (msg.type === 'ready') {
          setStatus('ready');
          if (msg.cwd) setCwd(msg.cwd);
          if (msg.shell) setShellName(msg.shell);
        } else if (msg.type === 'output') {
          append(cleanTerminalOutput(String(msg.data || '')));
        } else if (msg.type === 'exit') {
          setStatus('closed');
        } else if (msg.type === 'error') {
          setStatus('error');
          append(`\n${msg.message || 'Terminal error'}\n`);
        }
      } catch { /* ignore malformed frame */ }
    };
    sock.onopen = () => { if (!disposed) setStatus((s) => (s === 'connecting' ? 'ready' : s)); };
    sock.onclose = () => {
      if (disposed || sockRef.current !== sock) return;
      setStatus((s) => (s === 'ready' || s === 'connecting' ? 'closed' : s));
    };
    sock.onerror = () => { try { sock.close(); } catch { /* noop */ } };
    return () => {
      disposed = true;
      if (sockRef.current === sock) sockRef.current = null;
      sock.onmessage = null;
      sock.onopen = null;
      sock.onclose = null;
      sock.onerror = null;
      try { sock.send(JSON.stringify({ type: 'close' })); } catch { /* noop */ }
      try { sock.close(); } catch { /* noop */ }
    };
  }, [started, task.id, task.workdir, nonce, append]);

  useEffect(() => {
    if (!open) return;
    const el = bodyRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [output, open, status]);

  const send = (data: string) => {
    const sock = sockRef.current;
    if (!sock || sock.readyState !== WebSocket.OPEN) return;
    sock.send(JSON.stringify({ type: 'input', data }));
  };

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (status !== 'ready') return;
    const cmd = input;
    if (cmd.trim()) {
      historyRef.current = [cmd, ...historyRef.current.filter((h) => h !== cmd)].slice(0, 100);
      historyIdxRef.current = -1;
    }
    send(cmd + '\r');
    setInput('');
  };

  const interrupt = () => {
    send('\x03');
    setInput('');
    requestAnimationFrame(() => inputRef.current?.focus());
  };

  const restart = () => {
    setOutput('');
    setStatus('connecting');
    setNonce((n) => n + 1);
    setStarted(true);
    requestAnimationFrame(() => inputRef.current?.focus());
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.ctrlKey && e.key.toLowerCase() === 'c' && !e.shiftKey) {
      e.preventDefault();
      interrupt();
      return;
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault();
      const hist = historyRef.current;
      if (!hist.length) return;
      historyIdxRef.current = Math.min(hist.length - 1, historyIdxRef.current + 1);
      setInput(hist[historyIdxRef.current] || '');
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      const hist = historyRef.current;
      if (historyIdxRef.current <= 0) {
        historyIdxRef.current = -1;
        setInput('');
      } else {
        historyIdxRef.current -= 1;
        setInput(hist[historyIdxRef.current] || '');
      }
    }
  };

  if (!open) {
    return (
      <aside className="terminal-rail" data-testid="terminal-rail">
        <button
          type="button" className="terminal-rail__btn"
          onClick={() => setPanelOpen(true)}
          title={`Open terminal in ${task.workdir}`}
          data-testid="terminal-open"
        >
          <Terminal size={15} />
          <span>Terminal</span>
        </button>
      </aside>
    );
  }

  return (
    <aside className="terminal-pane" data-testid="terminal-pane">
      <header className="terminal-pane__head">
        <div className="terminal-pane__title" title={cwd || task.workdir}>
          <Terminal size={14} />
          <b>Terminal</b>
          <span className="terminal-pane__cwd mono truncate">{shortDir(cwd || task.workdir)}</span>
          {shellName && <span className="terminal-pane__shell mono">{shellName}</span>}
        </div>
        <div className="terminal-pane__actions">
          <button type="button" className="iconbtn" title="Clear terminal output" onClick={() => setOutput('')} data-testid="terminal-clear">
            <Trash2 size={13} />
          </button>
          <button type="button" className="iconbtn" title="Restart shell" onClick={restart} data-testid="terminal-restart">
            <RotateCcw size={13} />
          </button>
          <button type="button" className="iconbtn" title="Collapse terminal" onClick={() => setPanelOpen(false)} data-testid="terminal-collapse">
            <ChevronRight size={15} />
          </button>
        </div>
      </header>

      <div className={cls('terminal-pane__body', 'scroll-y')} ref={bodyRef}>
        {status === 'connecting' && (
          <div className="terminal-pane__hint"><Loader2 size={12} className="spin" /> Starting shell in {task.workdir}…</div>
        )}
        {status === 'error' && (
          <div className="terminal-pane__hint is-err">
            Could not connect to the terminal. <button type="button" className="linkbtn" onClick={restart}>Retry</button>
          </div>
        )}
        {status === 'closed' && (
          <div className="terminal-pane__hint">
            Session ended. <button type="button" className="linkbtn" onClick={restart}>Restart</button>
          </div>
        )}
        <pre className="terminal-pane__output" data-testid="terminal-output">{output}</pre>
      </div>

      <form className="terminal-pane__form" onSubmit={submit}>
        <span className="terminal-pane__prompt">$</span>
        <input
          ref={inputRef}
          className="terminal-pane__input"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder={status === 'ready' ? 'Type a command and press Enter…' : status === 'connecting' ? 'Starting shell…' : 'Shell not running'}
          disabled={status !== 'ready'}
          autoComplete="off"
          autoCorrect="off"
          autoCapitalize="off"
          spellCheck={false}
          data-testid="terminal-input"
        />
        <button type="submit" className="btn btn--secondary btn--xs" disabled={status !== 'ready'} data-testid="terminal-send" title="Run command (Enter)">↵</button>
      </form>
    </aside>
  );
}

export default TerminalPane;
