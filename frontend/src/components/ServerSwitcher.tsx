/* Server switcher: shows the active/default backend and lists every known server so the
 * default can be switched from the status bar or the sidebar connection chip. */

import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Check, ChevronDown, Server, Settings2 } from 'lucide-react';
import { useStore } from '../lib/store';
import { serverHost, serverUrl } from '../lib/servers';
import { cls } from '../lib/format';

export function ServerSwitcher({ variant = 'statusbar' }: { variant?: 'statusbar' | 'statusbar-empty' | 'conn' }) {
  const servers = useStore((s) => s.servers);
  const activeServerId = useStore((s) => s.activeServerId);
  const wsOpen = useStore((s) => s.wsOpen);
  const meta = useStore((s) => s.meta);
  const switchServer = useStore((s) => s.switchServer);
  const refreshServerStatuses = useStore((s) => s.refreshServerStatuses);
  const openPage = useStore((s) => s.openPage);
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ left: number; bottom: number; width: number } | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const btnRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const active = servers.find((s) => s.id === activeServerId) || servers.find((s) => s.isLocal) || servers[0];
  const host = active ? serverHost(active) : 'backend';

  const toggle = () => {
    if (open) {
      setOpen(false);
      return;
    }
    const rect = btnRef.current?.getBoundingClientRect();
    if (rect) {
      const width = Math.min(340, Math.max(260, window.innerWidth - 16));
      const left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8));
      // The status bar sits at the bottom, so the menu opens upward.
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

  const trigger = variant === 'conn' ? (
    <button
      ref={btnRef} type="button" className="conn conn--btn" onClick={toggle}
      title={active ? `${active.name} — ${serverUrl(active)} (click to switch server)` : 'Servers'}
      data-testid={variant === 'conn' ? 'server-switcher-sidebar' : 'server-switcher-statusbar'} data-active-server={active?.name || ''}
    >
      <span className={cls('conn__dot', wsOpen ? 'is-on' : 'is-off')} />
      <span className="conn__text">{wsOpen ? 'Live' : 'Reconnecting…'} · {active ? active.name : 'local'}</span>
      <ChevronDown size={11} className="conn__chev" />
    </button>
  ) : (
    <button
      ref={btnRef} type="button" className="sb-item sb-server" onClick={toggle}
      title={active ? `Default server: ${active.name} — ${serverUrl(active)} (click to switch)` : 'Servers'}
      data-testid="server-switcher-statusbar" data-active-server={active?.name || ''}
    >
      <Server size={12} />
      <span className="truncate">{active ? active.name : host}</span>
      {variant === 'statusbar-empty' && (meta?.version || active?.version) ? (
        <span className="sb-server__ver">v{meta?.version || active?.version}</span>
      ) : null}
      <ChevronDown size={11} />
    </button>
  );

  return (
    <>
      {trigger}
      {open && pos && createPortal(
        <div
          ref={menuRef} className="popover servermenu"
          style={{ position: 'fixed', left: pos.left, bottom: pos.bottom, width: pos.width, top: 'auto', right: 'auto' }}
          data-testid="server-menu"
        >
          <div className="menu__label">Servers <span className="servermenu__hint">· active is checked</span></div>
          {servers.map((s) => {
            const isActive = s.id === activeServerId;
            return (
              <button
                key={s.id} type="button" className={cls('menu__item servermenu__item', isActive && 'is-active')}
                disabled={busyId !== null} onClick={() => pick(s.id)}
                data-testid="server-option" data-server-id={s.id} data-server-name={s.name}
              >
                <span
                  className={cls('srv-dot', `is-${s.status}`)}
                  title={s.error || (s.status === 'online' ? 'Connected' : s.status === 'offline' ? 'Offline' : 'Checking…')}
                />
                <span className="servermenu__text">
                  <span className="servermenu__name">
                    {s.name}
                    {s.isLocal && <span className="servermenu__tag">local</span>}
                  </span>
                  <small>
                    {s.isLocal ? 'this device' : serverUrl(s)}
                    {s.version ? ` · v${s.version}` : ''}
                    {s.status === 'offline' && s.error ? ` · ${s.error}` : ''}
                  </small>
                </span>
                {busyId === s.id ? <span className="servermenu__busy">…</span> : isActive ? <Check size={13} className="menu__check" /> : null}
              </button>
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
