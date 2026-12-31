/* Desktop shell bridge (exposed by desktop/preload.js) + helper accessor. */

interface SalfaDesktopApi {
  isDesktop: true;
  platform: 'darwin' | 'win32' | 'linux' | string;
  minimize: () => void;
  toggleMaximize: () => void;
  close: () => void;
  isMaximized: () => Promise<boolean>;
  onMaximizedChange: (callback: (maximized: boolean) => void) => () => void;
  installUpdate: (info: DesktopUpdateRequest) => Promise<{ ok: boolean; error?: string }>;
  onUpdateProgress: (callback: (progress: DesktopUpdateProgress) => void) => () => void;
}

interface DesktopUpdateRequest {
  version: string;
  asset: string;
  asset_url: string;
  sha256_url?: string;
  asset_digest?: string;
  asset_size?: number;
}

interface DesktopUpdateProgress {
  phase: 'downloading' | 'verifying' | 'installing';
  percent?: number;
  received?: number;
  total?: number;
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
