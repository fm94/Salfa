/* Desktop shell bridge (exposed by desktop/preload.js) + helper accessor. */

export interface SalfaDesktopApi {
  isDesktop: true;
  platform: 'darwin' | 'win32' | 'linux' | string;
  isMac: boolean;
  minimize: () => void;
  toggleMaximize: () => void;
  close: () => void;
  isMaximized: () => Promise<boolean>;
  onMaximizedChange: (callback: (maximized: boolean) => void) => () => void;
}

declare global {
  interface Window {
    salfaDesktop?: SalfaDesktopApi;
  }
}

export function desktopApi(): SalfaDesktopApi | null {
  if (typeof window === 'undefined') return null;
  return window.salfaDesktop ?? null;
}
