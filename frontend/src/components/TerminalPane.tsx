/* Collapsible right-side terminal panel for regular tasks. A real xterm.js terminal is wired
   to the backend PTY over an authenticated WebSocket: keystrokes (including Tab completion,
   Ctrl+C, arrows and colours) go straight to the shell, and the cursor lives inside the
   terminal. Collapsing keeps the xterm + shell alive; only the first open creates them. */

import { useCallback, useEffect, useRef, useState } from 'react';
import { ChevronRight, Loader2, RotateCcw, Terminal as TerminalIcon, Trash2 } from 'lucide-react';
import type { Terminal as XTerm } from '@xterm/xterm';
import type { FitAddon } from '@xterm/addon-fit';
import { getApiBase, getToken } from '../lib/api';
import { cls } from '../lib/format';
import type { Task } from '../lib/types';

const LS_OPEN = 'salfa.terminal.open';

type TermStatus = 'idle' | 'connecting' | 'ready' | 'closed' | 'error';

function readOpenPreference(): boolean {
  try {
    return localStorage.getItem(LS_OPEN) === '1';
  } catch {
    return false;
  }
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

function cssVar(styles: CSSStyleDeclaration, name: string, fallback: string): string {
  return styles.getPropertyValue(name).trim() || fallback;
}

export function TerminalPane({ task }: { task: Task }) {
  const [open, setOpen] = useState(readOpenPreference);
  const [started, setStarted] = useState(readOpenPreference);
  const [status, setStatus] = useState<TermStatus>('idle');
  const [cwd, setCwd] = useState(task.workdir);
  const [shellName, setShellName] = useState('');
  const [nonce, setNonce] = useState(0);
  const sockRef = useRef<WebSocket | null>(null);
  const hostRef = useRef<HTMLDivElement>(null);
  const termRef = useRef<XTerm | null>(null);
  const fitRef = useRef<FitAddon | null>(null);
  const openRef = useRef(open);
  const pendingRef = useRef('');
  openRef.current = open;

  const setPanelOpen = useCallback((next: boolean) => {
    setOpen(next);
    try { localStorage.setItem(LS_OPEN, next ? '1' : '0'); } catch { /* private mode */ }
    if (next) {
      setStarted(true);
      requestAnimationFrame(() => {
        try { fitRef.current?.fit(); } catch { /* not laid out yet */ }
        const t = termRef.current;
        const s = sockRef.current;
        if (t && s && s.readyState === WebSocket.OPEN) {
          s.send(JSON.stringify({ type: 'resize', cols: t.cols, rows: t.rows }));
        }
        t?.focus();
      });
    } else {
      termRef.current?.blur();
    }
  }, []);

  // Reset the session whenever the selected task changes (TaskView may be reused).
  useEffect(() => {
    setStatus('idle');
    setCwd(task.workdir);
    setShellName('');
    pendingRef.current = '';
    setNonce(0);
    setStarted(openRef.current);
  }, [task.id, task.workdir]);

  // Create the xterm instance only after the panel has been opened once. xterm.js + its CSS are
  // loaded on demand so opening a task never downloads the terminal bundle up front. Collapsing
  // only hides the pane (display: none), so the terminal buffer and scrollback survive.
  useEffect(() => {
    if (!started) return;
    const host = hostRef.current;
    if (!host) return;
    let cancelled = false;
    let term: XTerm | null = null;
    let disposeSubs: (() => void) | null = null;
    void Promise.all([
      import('@xterm/xterm'),
      import('@xterm/addon-fit'),
      import('@xterm/xterm/css/xterm.css'),
    ]).then(([{ Terminal: XTermCtor }, { FitAddon: FitAddonCtor }]) => {
      if (cancelled || !host.isConnected) return;
      const styles = getComputedStyle(document.documentElement);
      const t = new XTermCtor({
        cursorBlink: true,
        cursorStyle: 'block',
        fontSize: 12,
        lineHeight: 1.25,
        fontFamily: cssVar(styles, '--font-mono', 'ui-monospace, Menlo, Consolas, monospace'),
        allowTransparency: false,
        convertEol: false,
        scrollback: 5000,
        macOptionIsMeta: true,
        theme: {
          background: cssVar(styles, '--panel', '#0f1117'),
          foreground: cssVar(styles, '--text', '#e9ecf4'),
          cursor: cssVar(styles, '--accent-strong', '#9aa4ff'),
          cursorAccent: cssVar(styles, '--panel', '#0f1117'),
          selectionBackground: 'rgba(125, 139, 255, 0.30)',
        },
      });
      const fit = new FitAddonCtor();
      t.loadAddon(fit);
      t.open(host);
      term = t;
      termRef.current = t;
      fitRef.current = fit;
      if (pendingRef.current) {
        t.write(pendingRef.current);
        pendingRef.current = '';
      }

      const fitNow = () => {
        if (!openRef.current || !host.isConnected) return;
        try { fit.fit(); } catch { /* hidden / zero-size */ }
        const s = sockRef.current;
        if (s && s.readyState === WebSocket.OPEN) {
          s.send(JSON.stringify({ type: 'resize', cols: t.cols, rows: t.rows }));
        }
      };

      const dataSub = t.onData((data) => {
        const s = sockRef.current;
        if (s && s.readyState === WebSocket.OPEN) {
          s.send(JSON.stringify({ type: 'input', data }));
        }
      });

      const ro = new ResizeObserver(() => {
        if (openRef.current) requestAnimationFrame(fitNow);
      });
      ro.observe(host);

      const raf = requestAnimationFrame(() => {
        fitNow();
        t.focus();
      });

      disposeSubs = () => {
        cancelAnimationFrame(raf);
        ro.disconnect();
        dataSub.dispose();
      };
    }).catch(() => {
      if (!cancelled) setStatus('error');
    });

    return () => {
      cancelled = true;
      disposeSubs?.();
      if (term) {
        try { term.dispose(); } catch { /* already gone */ }
        if (termRef.current === term) {
          termRef.current = null;
          fitRef.current = null;
        }
      }
    };
  }, [started, task.id, nonce]);

  // Authenticated PTY WebSocket: raw bytes in, raw escape sequences out to xterm.
  useEffect(() => {
    if (!started || !task.workdir) return;
    setStatus('connecting');
    setCwd(task.workdir);
    setShellName('');
    let sock: WebSocket;
    try {
      sock = new WebSocket(terminalWsUrl(task.id), ['salfa', getToken()]);
    } catch {
      sock = new WebSocket(`${terminalWsUrl(task.id)}?token=${encodeURIComponent(getToken())}`);
    }
    sockRef.current = sock;
    let disposed = false;

    const write = (data: string) => {
      if (!data) return;
      const term = termRef.current;
      if (term) term.write(data);
      else pendingRef.current += data;
    };
    const resize = () => {
      const term = termRef.current;
      if (term && sock.readyState === WebSocket.OPEN) {
        sock.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows }));
      }
    };

    sock.onmessage = (ev) => {
      if (disposed) return;
      try {
        const msg = JSON.parse(String(ev.data)) as { type?: string; data?: string; cwd?: string; shell?: string; message?: string };
        if (msg.type === 'ready') {
          setStatus('ready');
          if (msg.cwd) setCwd(msg.cwd);
          if (msg.shell) setShellName(msg.shell);
          requestAnimationFrame(() => {
            if (!openRef.current) return;
            try { fitRef.current?.fit(); } catch { /* hidden */ }
            resize();
            termRef.current?.focus();
          });
        } else if (msg.type === 'output') {
          write(String(msg.data || ''));
        } else if (msg.type === 'exit') {
          setStatus('closed');
        } else if (msg.type === 'error') {
          setStatus('error');
          write(`\r\n\x1b[31m${msg.message || 'Terminal error'}\x1b[0m\r\n`);
        }
      } catch { /* ignore malformed frame */ }
    };
    sock.onopen = () => {
      if (disposed) return;
      resize();
    };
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
  }, [started, task.id, task.workdir, nonce]);

  // Refit + refocus when reopening a collapsed pane.
  useEffect(() => {
    if (!open || !started) return;
    const raf = requestAnimationFrame(() => {
      if (!openRef.current) return;
      try { fitRef.current?.fit(); } catch { /* hidden */ }
      const t = termRef.current;
      if (t) {
        const s = sockRef.current;
        if (s && s.readyState === WebSocket.OPEN) {
          s.send(JSON.stringify({ type: 'resize', cols: t.cols, rows: t.rows }));
        }
        t.focus();
      }
    });
    return () => cancelAnimationFrame(raf);
  }, [open, started]);

  const clear = () => {
    const term = termRef.current;
    if (!term) return;
    term.clear();
    term.focus();
  };

  const restart = () => {
    pendingRef.current = '';
    setStatus('connecting');
    try { termRef.current?.clear(); } catch { /* noop */ }
    setNonce((n) => n + 1);
    setStarted(true);
    setOpen(true);
    try { localStorage.setItem(LS_OPEN, '1'); } catch { /* private mode */ }
  };

  const rail = (
    <aside className="terminal-rail" data-testid="terminal-rail">
      <button
        type="button" className="terminal-rail__btn"
        onClick={() => setPanelOpen(true)}
        title={`Open terminal in ${task.workdir}`}
        data-testid="terminal-open"
      >
        <TerminalIcon size={15} />
        <span>Terminal</span>
      </button>
    </aside>
  );

  return (
    <>
      {!open && rail}
      <aside className={cls('terminal-pane', !open && 'terminal-pane--hidden')} data-testid="terminal-pane" aria-hidden={!open}>
        <header className="terminal-pane__head">
          <div className="terminal-pane__title" title={cwd || task.workdir}>
            <TerminalIcon size={14} />
            <b>Terminal</b>
            <span className="terminal-pane__cwd mono truncate">{shortDir(cwd || task.workdir)}</span>
            {shellName && <span className="terminal-pane__shell mono">{shellName}</span>}
          </div>
          <div className="terminal-pane__actions">
            <button type="button" className="iconbtn" title="Clear terminal output" onClick={clear} data-testid="terminal-clear">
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

        <div className="terminal-pane__body">
          <div
            ref={hostRef} className="terminal-pane__host" data-testid="terminal-host"
            onClick={() => termRef.current?.focus()}
          />
          {status === 'connecting' && (
            <div className="terminal-pane__overlay" data-testid="terminal-status">
              <Loader2 size={12} className="spin" /> Starting shell in {task.workdir}…
            </div>
          )}
          {status === 'error' && (
            <div className="terminal-pane__overlay is-err" data-testid="terminal-status">
              Could not connect to the terminal. <button type="button" className="linkbtn" onClick={restart}>Retry</button>
            </div>
          )}
          {status === 'closed' && (
            <div className="terminal-pane__overlay" data-testid="terminal-status">
              Session ended. <button type="button" className="linkbtn" onClick={restart}>Restart</button>
            </div>
          )}
        </div>
      </aside>
    </>
  );
}

export default TerminalPane;
