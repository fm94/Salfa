/* Custom window chrome for the frameless desktop app (Electron). Renders nothing in a
   browser. macOS keeps the native traffic lights inset into this drag strip; Windows and
   Linux get our own minimize / maximize / close buttons. */

import { useEffect, useState } from 'react';
import { Copy, Minus, Square, X } from 'lucide-react';
import { desktopApi } from '../lib/desktop';

export function DesktopTitleBar() {
  const api = desktopApi();
  const [maximized, setMaximized] = useState(false);

  useEffect(() => {
    if (!api) return;
    let alive = true;
    void api.isMaximized().then((v) => { if (alive) setMaximized(!!v); }).catch(() => undefined);
    const off = api.onMaximizedChange((v) => setMaximized(v));
    return () => { alive = false; off(); };
  }, [api]);

  if (!api) return null;

  return (
    <div
      className="titlebar" data-testid="desktop-titlebar" data-platform={api.platform}
      onDoubleClick={(e) => {
        if ((e.target as HTMLElement).closest('button')) return;
        api.toggleMaximize();
      }}
    >
      <div className="titlebar__title">Salfa</div>
      {!api.isMac && (
        <div className="titlebar__controls">
          <button
            type="button" className="titlebar__btn" title="Minimize" aria-label="Minimize"
            data-testid="window-minimize" onClick={() => api.minimize()}
          >
            <Minus size={14} />
          </button>
          <button
            type="button" className="titlebar__btn" title={maximized ? 'Restore' : 'Maximize'} aria-label={maximized ? 'Restore' : 'Maximize'}
            data-testid="window-maximize" onClick={() => api.toggleMaximize()}
          >
            {maximized ? <Copy size={12} /> : <Square size={12} />}
          </button>
          <button
            type="button" className="titlebar__btn titlebar__btn--close" title="Close" aria-label="Close"
            data-testid="window-close" onClick={() => api.close()}
          >
            <X size={15} />
          </button>
        </div>
      )}
    </div>
  );
}
