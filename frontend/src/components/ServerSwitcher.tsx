/* Server switcher: connection chip in the status bar showing the default backend and listing
 * every known server so the default can be switched. It is the first status-bar element. */

import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Check, ChevronDown, Loader2, RefreshCw, Settings2 } from 'lucide-react';
import { useStore } from '../lib/store';
import { serverHost, serverUrl, type ServerProfile } from '../lib/servers';
import { cls } from '../lib/format';

export function ServerSwitcher() {
  const servers = useStore((s) => s.servers);
  const activeServerId = useStore((s) => s.activeServerId);
  const wsOpen = useStore((s) => s.wsOpen);
  const conn = useStore((s) => s.conn);
  const switchServer = useStore((s) => s.switchServer);
  const refreshServerStatuses = useStore((s) => s.refreshServerStatuses);
  const restartServer = useStore((s) => s.restartServer);
  const openPage = useStore((s) => s.openPage);
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ left: number; bottom: number; width: number } | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [restartingId, setRestartingId] = useState<string | null>(null);
  const btnRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const active = servers.find((s) => s.id === activeServerId) || servers.find((s) => s.isLocal) || servers[0];

  const toggle = () => {
    if (open) {
      setOpen(false);
      return;
    }
    const rect = btnRef.current?.getBoundingClientRect();
    if (rect) {
      const width = Math.min(360, Math.max(280, window.innerWidth - 16));
      const left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8));
      // The chip sits in the bottom status bar, so the menu opens upward.
      setPos({ left, bottom: Math.max(8, window.innerHeight - rect.top + 6), width });
    }
    setOpen(true);
    void refreshServerStatuses();
  };

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (menuRef.current?.contains(e.target as Node) || btnRef.current?.contains(e.target as Node)) return;
      setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const pick = async (id: string) => {
    setOpen(false);
    if (id === activeServerId) return;
    setBusyId(id);
    await switchServer(id);
    setBusyId(null);
  };

  const restart = async (s: ServerProfile) => {
    if (restartingId) return;
    setRestartingId(s.id);
    try {
      await restartServer(s.id);
    } finally {
      setRestartingId(null);
    }
  };

  const restOnline = conn === 'connected';
  const chipLabel = wsOpen ? 'Live' : restOnline ? 'Connected' : 'Reconnecting…';
  const chipTitle = active
    ? `${active.name} — ${serverUrl(active)}${restOnline && !wsOpen ? ' (connected; live updates reconnecting…)' : ''} (click to switch server)`
    : 'Servers';

  return (
    <>
      <button
        ref={btnRef} type="button" className="conn conn--btn conn--status" onClick={toggle}
        title={chipTitle}
        data-testid="server-switcher-statusbar" data-active-server={active?.name || ''}
        data-connected={restOnline ? '1' : '0'} data-ws-open={wsOpen ? '1' : '0'}
      >
        <span className={cls('conn__dot', (wsOpen || restOnline) ? 'is-on' : 'is-off')} />
        <span className="conn__text">{chipLabel} · {active ? active.name : 'local'}</span>
        <ChevronDown size={11} className="conn__chev" />
      </button>
      {open && pos && createPortal(
        <div
          ref={menuRef} className="popover servermenu"
          style={{ position: 'fixed', left: pos.left, bottom: pos.bottom, width: pos.width, top: 'auto', right: 'auto' }}
          data-testid="server-menu"
        >
          <div className="menu__label">Servers <span className="servermenu__hint">· active is checked</span></div>
          {servers.map((s) => {
            const isActive = s.id === activeServerId;
            const restarting = restartingId === s.id;
            return (
              <div key={s.id} className={cls('servermenu__row', isActive && 'is-active')} data-testid="server-menu-row">
                <button
                  type="button" className={cls('menu__item servermenu__item', isActive && 'is-active')}
                  disabled={busyId !== null || restartingId !== null} onClick={() => pick(s.id)}
                  data-testid="server-option" data-server-id={s.id} data-server-name={s.name}
                >
                  <span
                    className={cls('srv-dot', `is-${s.status}`)}
                    title={s.error || (s.status === 'online' ? 'Connected' : s.status === 'offline' ? 'Offline' : 'Checking…')}
                  />
                  <span className="servermenu__text">
                    <span className="servermenu__name">
                      <span className="servermenu__title">{s.name}</span>
                      <span className={cls('servermenu__tag', s.isLocal ? 'is-local' : 'is-remote')}>{s.isLocal ? 'local' : 'remote'}</span>
                    </span>
                    <small className="servermenu__meta">
                      <span className="servermenu__where">{s.isLocal ? 'this device' : serverHost(s)}</span>
                      {s.version && (
                        <>
                          <span className="servermenu__dot">·</span>
                          <span className="servermenu__ver">v{s.version}</span>
                        </>
                      )}
                      {s.status === 'offline' && s.error && (
                        <>
                          <span className="servermenu__dot">·</span>
                          <span className="servermenu__err">{s.error}</span>
                        </>
                      )}
                    </small>
                  </span>
                  {busyId === s.id ? <span className="servermenu__busy">…</span> : isActive ? <Check size={14} className="servermenu__check" /> : null}
                </button>
                <button
                  type="button" className="iconbtn servermenu__restart"
                  title={`Restart ${s.name} backend`} aria-label={`Restart ${s.name} backend`}
                  disabled={busyId !== null || restartingId !== null}
                  onClick={() => void restart(s)}
                  data-testid="server-restart" data-server-id={s.id} data-server-name={s.name}
                >
                  {restarting ? <Loader2 size={13} className="spin" /> : <RefreshCw size={13} />}
                </button>
              </div>
            );
          })}
          <div className="menu__sep" />
          <button type="button" className="menu__item" onClick={() => { setOpen(false); openPage('settings', 'backend'); }} data-testid="server-manage">
            <Settings2 size={13} /> Manage servers…
          </button>
        </div>,
        document.body,
      )}
    </>
  );
}

export default ServerSwitcher;
