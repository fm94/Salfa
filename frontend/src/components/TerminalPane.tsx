/* Collapsible bottom terminal panel for regular tasks with multiple shell tabs. Each tab is a
   real xterm.js terminal wired to its own backend PTY over an authenticated WebSocket:
   keystrokes (Tab completion, Ctrl+C, arrows, colours) go straight to the shell. Collapsing
   keeps every session alive; tabs stay loaded (inactive ones are hidden) until closed. */

import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from 'react';
import { ChevronDown, Loader2, Plus, RotateCcw, Terminal as TerminalIcon, Trash2, X } from 'lucide-react';
import type { Terminal as XTerm } from '@xterm/xterm';
import type { FitAddon } from '@xterm/addon-fit';
import { getApiBase, getToken } from '../lib/api';
import { cls } from '../lib/format';
import type { Task } from '../lib/types';

const LS_OPEN = 'salfa.terminal.open';
const LS_HEIGHT = 'salfa.terminal.height';
const DEFAULT_HEIGHT = 260;
const MIN_HEIGHT = 140;

type TermStatus = 'idle' | 'connecting' | 'ready' | 'closed' | 'error';

interface TerminalTab { id: string; number: number; name: string; nonce: number }
interface TabMeta { status: TermStatus; cwd: string; shell: string }
export interface TerminalSessionHandle { clear(): void; focus(): void; fit(): void }

function tabLabel(tab: TerminalTab): string {
  return tab.name || `Terminal ${tab.number}`;
}

function readOpenPreference(): boolean {
  try {
    return localStorage.getItem(LS_OPEN) === '1';
  } catch {
    return false;
  }
}

function readHeightPreference(): number {
  try {
    const raw = Number(localStorage.getItem(LS_HEIGHT) || '');
    if (Number.isFinite(raw) && raw >= MIN_HEIGHT) return Math.min(raw, 900);
  } catch { /* private mode */ }
  return DEFAULT_HEIGHT;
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

/* --------------------------------------------------------------------- one shell tab */

interface SessionProps {
  task: Task;
  tabId: string;
  nonce: number;
  active: boolean;
  onMeta: (tabId: string, meta: TabMeta) => void;
  onRestart: (tabId: string) => void;
}

const TerminalSession = forwardRef<TerminalSessionHandle, SessionProps>(function TerminalSession(
  { task, tabId, nonce, active, onMeta, onRestart }, ref,
) {
  const [status, setStatus] = useState<TermStatus>('connecting');
  const [cwd, setCwd] = useState(task.workdir);
  const [shellName, setShellName] = useState('');
  const sockRef = useRef<WebSocket | null>(null);
  const hostRef = useRef<HTMLDivElement>(null);
  const termRef = useRef<XTerm | null>(null);
  const fitRef = useRef<FitAddon | null>(null);
  const pendingRef = useRef('');
  const activeRef = useRef(active);
  activeRef.current = active;

  const fitNow = useCallback(() => {
    if (!activeRef.current) return;
    const host = hostRef.current;
    const t = termRef.current;
    if (!host || !t || !host.isConnected || host.clientWidth === 0 || host.clientHeight === 0) return;
    try { fitRef.current?.fit(); } catch { /* hidden / zero-size */ }
    const s = sockRef.current;
    if (s && s.readyState === WebSocket.OPEN) {
      s.send(JSON.stringify({ type: 'resize', cols: t.cols, rows: t.rows }));
    }
  }, []);

  useImperativeHandle(ref, () => ({
    clear: () => {
      const t = termRef.current;
      if (!t) return;
      t.clear();
      if (activeRef.current) t.focus();
    },
    focus: () => {
      if (activeRef.current) termRef.current?.focus();
    },
    fit: fitNow,
  }), [fitNow]);

  useEffect(() => {
    onMeta(tabId, { status, cwd, shell: shellName });
  }, [tabId, status, cwd, shellName, onMeta]);

  // Create the xterm instance once this tab mounts (xterm + CSS are dynamically imported so a
  // task without a terminal never downloads them). Restart bumps `nonce` and recreates both.
  useEffect(() => {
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

      const dataSub = t.onData((data) => {
        const s = sockRef.current;
        if (s && s.readyState === WebSocket.OPEN) {
          s.send(JSON.stringify({ type: 'input', data }));
        }
      });

      const ro = new ResizeObserver(() => {
        if (activeRef.current) requestAnimationFrame(fitNow);
      });
      ro.observe(host);

      const raf = requestAnimationFrame(() => {
        fitNow();
        if (activeRef.current) t.focus();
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
  }, [task.id, nonce, fitNow]);

  // Authenticated PTY WebSocket: raw bytes in, raw escape sequences out to xterm.
  useEffect(() => {
    if (!task.workdir) {
      setStatus('error');
      return;
    }
    setStatus('connecting');
    setCwd(task.workdir);
    setShellName('');
    pendingRef.current = '';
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
            if (!activeRef.current) return;
            fitNow();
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
  }, [task.id, task.workdir, nonce, fitNow]);

  // Refit + refocus when this tab becomes active (tab switch or reopening a collapsed pane).
  useEffect(() => {
    if (!active) {
      termRef.current?.blur();
      return;
    }
    const raf = requestAnimationFrame(() => {
      if (!activeRef.current) return;
      fitNow();
      termRef.current?.focus();
    });
    return () => cancelAnimationFrame(raf);
  }, [active, fitNow]);

  return (
    <div className={cls('terminal-session', !active && 'is-hidden')} data-testid="terminal-session" data-active={active ? '1' : '0'}>
      <div
        ref={hostRef} className="terminal-pane__host" data-testid="terminal-host"
        onClick={() => { if (activeRef.current) termRef.current?.focus(); }}
      />
      {active && status === 'connecting' && (
        <div className="terminal-pane__overlay" data-testid="terminal-status">
          <Loader2 size={12} className="spin" /> Starting shell in {task.workdir}…
        </div>
      )}
      {active && status === 'error' && (
        <div className="terminal-pane__overlay is-err" data-testid="terminal-status">
          Could not connect to the terminal. <button type="button" className="linkbtn" onClick={() => onRestart(tabId)}>Retry</button>
        </div>
      )}
      {active && status === 'closed' && (
        <div className="terminal-pane__overlay" data-testid="terminal-status">
          Session ended. <button type="button" className="linkbtn" onClick={() => onRestart(tabId)}>Restart</button>
        </div>
      )}
    </div>
  );
});

/* --------------------------------------------------------------------- tabbed panel */

export function TerminalPane({ task }: { task: Task }) {
  const [open, setOpen] = useState(readOpenPreference);
  const [tabs, setTabs] = useState<TerminalTab[]>(() => (open ? [{ id: 'term-1', number: 1, name: '', nonce: 0 }] : []));
  const [activeId, setActiveId] = useState<string>(() => (open ? 'term-1' : ''));
  const nextNumRef = useRef(open ? 2 : 1);
  const [meta, setMeta] = useState<Record<string, TabMeta>>({});
  const [height, setHeight] = useState(readHeightPreference);
  const sessionRefs = useRef<Record<string, TerminalSessionHandle | null>>({});
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editName, setEditName] = useState('');
  const [tabMenu, setTabMenu] = useState<{ id: string; x: number; y: number } | null>(null);
  const renameInputRef = useRef<HTMLInputElement>(null);
  const skipBlurRef = useRef(false);

  useEffect(() => {
    if (!editingId) return;
    const input = renameInputRef.current;
    if (input) {
      input.focus();
      input.select();
    }
  }, [editingId]);

  useEffect(() => {
    if (!tabMenu) return;
    const close = () => setTabMenu(null);
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setTabMenu(null); };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', onKey);
    window.addEventListener('resize', close);
    window.addEventListener('scroll', close, true);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', onKey);
      window.removeEventListener('resize', close);
      window.removeEventListener('scroll', close, true);
    };
  }, [tabMenu]);

  const startRename = (tab: TerminalTab) => {
    setTabMenu(null);
    skipBlurRef.current = false;
    setEditingId(tab.id);
    setEditName(tabLabel(tab));
  };

  const cancelRename = () => {
    skipBlurRef.current = true;
    setEditingId(null);
    setEditName('');
  };

  const commitRename = () => {
    if (skipBlurRef.current) {
      skipBlurRef.current = false;
      return;
    }
    if (!editingId) return;
    const id = editingId;
    const name = editName.trim().slice(0, 40);
    skipBlurRef.current = false;
    setTabs((prev) => prev.map((t) => (t.id === id ? { ...t, name } : t)));
    setEditingId(null);
    setEditName('');
  };

  useEffect(() => {
    try { localStorage.setItem(LS_HEIGHT, String(height)); } catch { /* private mode */ }
  }, [height]);

  const addTab = useCallback(() => {
    const n = nextNumRef.current++;
    const tab: TerminalTab = { id: `term-${n}`, number: n, name: '', nonce: 0 };
    setTabs((prev) => [...prev, tab]);
    setActiveId(tab.id);
    setOpen(true);
    try { localStorage.setItem(LS_OPEN, '1'); } catch { /* private mode */ }
    return tab;
  }, []);

  const setPanelOpen = useCallback((next: boolean) => {
    setOpen(next);
    try { localStorage.setItem(LS_OPEN, next ? '1' : '0'); } catch { /* private mode */ }
  }, []);

  // Opening a collapsed panel creates the first tab if none exist yet.
  useEffect(() => {
    if (open && tabs.length === 0) addTab();
  }, [open, tabs.length, addTab]);

  const closeTab = (id: string) => {
    const idx = tabs.findIndex((t) => t.id === id);
    if (idx < 0) return;
    const next = tabs.filter((t) => t.id !== id);
    setTabs(next);
    if (editingId === id) cancelRename();
    setTabMenu(null);
    setMeta((prev) => {
      if (!(id in prev)) return prev;
      const copy = { ...prev };
      delete copy[id];
      return copy;
    });
    delete sessionRefs.current[id];
    if (activeId === id) {
      const fallback = next[idx] || next[idx - 1] || null;
      if (fallback) {
        setActiveId(fallback.id);
      } else {
        setActiveId('');
        setPanelOpen(false);
      }
    }
  };

  const restartTab = useCallback((id: string) => {
    setTabs((prev) => prev.map((t) => (t.id === id ? { ...t, nonce: t.nonce + 1 } : t)));
  }, []);

  const handleMeta = useCallback((id: string, next: TabMeta) => {
    setMeta((prev) => {
      const cur = prev[id];
      if (cur && cur.status === next.status && cur.cwd === next.cwd && cur.shell === next.shell) return prev;
      return { ...prev, [id]: next };
    });
  }, []);

  const startResize = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const startY = e.clientY;
    const startH = height;
    const onMove = (ev: PointerEvent) => {
      const max = Math.max(MIN_HEIGHT, Math.round(window.innerHeight * 0.75));
      const next = Math.min(max, Math.max(MIN_HEIGHT, startH + startY - ev.clientY));
      setHeight(next);
    };
    const onUp = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onUp);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onUp);
  };

  const activeTab = tabs.find((t) => t.id === activeId) || tabs[0];
  const activeMeta = activeTab ? meta[activeTab.id] : undefined;
  const activeCwd = activeMeta?.cwd || task.workdir;
  const activeShell = activeMeta?.shell || '';

  const rail = (
    <aside className="terminal-rail" data-testid="terminal-rail">
      <button
        type="button" className="terminal-rail__btn"
        onClick={() => setPanelOpen(true)}
        title={`Open terminal in ${task.workdir}`}
        data-testid="terminal-open"
      >
        <TerminalIcon size={14} />
        <span>Terminal</span>
        {tabs.length > 0 && <b className="terminal-rail__count">{tabs.length}</b>}
      </button>
    </aside>
  );

  return (
    <>
      {!open && rail}
      <aside
        className={cls('terminal-pane', !open && 'terminal-pane--hidden')}
        data-testid="terminal-pane" aria-hidden={!open}
        style={{ height }}
      >
        <div className="terminal-pane__resize" onPointerDown={startResize} title="Drag to resize terminal" data-testid="terminal-resize" />
        <header className="terminal-pane__head">
          <div className="terminal-tabs" role="tablist">
            {tabs.map((tab) => {
              const selected = open && tab.id === activeId;
              const tabMeta = meta[tab.id];
              const label = tabLabel(tab);
              const editing = editingId === tab.id;
              return (
                <div
                  key={tab.id}
                  role="tab"
                  aria-selected={selected}
                  className={cls('terminal-tab', selected && 'is-active', editing && 'is-editing')}
                  title={`${label} — ${tabMeta?.cwd || task.workdir}${tabMeta?.shell ? ` (${tabMeta.shell})` : ''} · double-click to rename, right-click for options`}
                  onClick={() => { if (!editing) { setActiveId(tab.id); sessionRefs.current[tab.id]?.focus(); } }}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    setTabMenu({
                      id: tab.id,
                      x: Math.max(6, Math.min(e.clientX, window.innerWidth - 160)),
                      y: Math.max(6, Math.min(e.clientY, window.innerHeight - 84)),
                    });
                  }}
                  data-testid="terminal-tab" data-tab-id={tab.id} data-active={selected ? '1' : '0'}
                >
                  <TerminalIcon size={12} />
                  {editing ? (
                    <input
                      ref={renameInputRef}
                      className="terminal-tab__rename"
                      value={editName}
                      maxLength={40}
                      aria-label={`Rename ${label}`}
                      onClick={(e) => e.stopPropagation()}
                      onChange={(e) => setEditName(e.target.value)}
                      onBlur={commitRename}
                      onKeyDown={(e) => {
                        e.stopPropagation();
                        if (e.key === 'Enter') { e.preventDefault(); commitRename(); }
                        else if (e.key === 'Escape') { e.preventDefault(); skipBlurRef.current = true; cancelRename(); }
                      }}
                      data-testid="terminal-tab-rename-input"
                    />
                  ) : (
                    <span
                      className="terminal-tab__label"
                      onDoubleClick={(e) => { e.stopPropagation(); startRename(tab); }}
                      data-testid="terminal-tab-name"
                    >
                      {label}
                    </span>
                  )}
                  {tabMeta?.status === 'closed' && <span className="terminal-tab__state" title="Session ended" />}
                  <button
                    type="button" className="terminal-tab__close"
                    title={`Close ${label}`} aria-label={`Close ${label}`}
                    onClick={(e) => { e.stopPropagation(); closeTab(tab.id); }}
                    data-testid="terminal-tab-close"
                  >
                    <X size={11} />
                  </button>
                </div>
              );
            })}
            <button
              type="button" className="iconbtn terminal-newtab"
              title="New terminal" aria-label="New terminal"
              onClick={() => addTab()}
              data-testid="terminal-new-tab"
            >
              <Plus size={14} />
            </button>
          </div>
          <div className="terminal-pane__meta" title={activeCwd}>
            <span className="terminal-pane__cwd mono truncate">{shortDir(activeCwd)}</span>
            {activeShell && <span className="terminal-pane__shell mono">{activeShell}</span>}
          </div>
          <div className="terminal-pane__actions">
            <button
              type="button" className="iconbtn" title="Clear terminal output"
              onClick={() => { if (activeTab) sessionRefs.current[activeTab.id]?.clear(); }}
              data-testid="terminal-clear"
            >
              <Trash2 size={13} />
            </button>
            <button
              type="button" className="iconbtn" title="Restart shell"
              onClick={() => { if (activeTab) restartTab(activeTab.id); }}
              data-testid="terminal-restart"
            >
              <RotateCcw size={13} />
            </button>
            <button
              type="button" className="iconbtn" title="Collapse terminal"
              onClick={() => setPanelOpen(false)}
              data-testid="terminal-collapse"
            >
              <ChevronDown size={15} />
            </button>
          </div>
        </header>

        <div className="terminal-pane__body">
          {tabs.map((tab) => (
            <TerminalSession
              key={tab.id}
              ref={(handle) => {
                if (handle) sessionRefs.current[tab.id] = handle;
                else delete sessionRefs.current[tab.id];
              }}
              task={task}
              tabId={tab.id}
              nonce={tab.nonce}
              active={open && tab.id === activeId}
              onMeta={handleMeta}
              onRestart={restartTab}
            />
          ))}
        </div>
      </aside>
      {tabMenu && (
        <div
          className="terminal-ctxmenu"
          style={{ left: tabMenu.x, top: tabMenu.y }}
          onMouseDown={(e) => e.stopPropagation()}
          role="menu"
          data-testid="terminal-tab-menu"
        >
          <button
            type="button" role="menuitem" className="terminal-ctxmenu__item"
            autoFocus
            onClick={() => {
              const tab = tabs.find((t) => t.id === tabMenu.id);
              if (tab) startRename(tab);
            }}
            data-testid="terminal-tab-menu-rename"
          >
            Rename
          </button>
          <button
            type="button" role="menuitem" className="terminal-ctxmenu__item is-danger"
            onClick={() => closeTab(tabMenu.id)}
            data-testid="terminal-tab-menu-close"
          >
            Close
          </button>
        </div>
      )}
    </>
  );
}

export default TerminalPane;
