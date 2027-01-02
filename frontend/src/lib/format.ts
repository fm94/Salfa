/* Formatting helpers. */

export function fmtTokens(n: number | null | undefined): string {
  const v = Number(n || 0);
  if (v >= 1_000_000) return (v / 1_000_000).toFixed(v >= 10_000_000 ? 0 : 1).replace(/\.0$/, '') + 'M';
  if (v >= 10_000) return Math.round(v / 1000) + 'k';
  if (v >= 1000) return (v / 1000).toFixed(1).replace(/\.0$/, '') + 'k';
  return String(v);
}

export function formatBytes(size: number | null | undefined): string {
  const n = Number(size) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export function fmtNumber(n: number | null | undefined): string {
  return Number(n || 0).toLocaleString('en-US');
}

export function fmtCost(n: number | null | undefined): string {
  const v = Number(n || 0);
  if (v <= 0) return '—';
  if (v < 0.01) return '$' + v.toFixed(4);
  if (v < 1) return '$' + v.toFixed(3);
  return '$' + v.toFixed(2);
}

export function fmtDuration(ms: number | null | undefined): string {
  const v = Number(ms || 0);
  if (!Number.isFinite(v) || v <= 0) return '';
  if (v < 1000) return `${Math.max(1, Math.round(v))}ms`;
  const secs = v / 1000;
  if (secs < 10) return `${secs.toFixed(1)}s`;
  if (secs < 60) return `${Math.round(secs)}s`;
  const total = Math.round(secs);
  const mins = Math.floor(total / 60);
  const rem = total % 60;
  if (mins < 60) return `${mins}m ${String(rem).padStart(2, '0')}s`;
  const hours = Math.floor(mins / 60);
  return `${hours}h ${String(mins % 60).padStart(2, '0')}m`;
}

export function fmtPercent(n: number | null | undefined, digits = 0): string {
  return (Number(n || 0) * 100).toFixed(digits) + '%';
}

export function relativeTime(ts: number | null | undefined): string {
  if (!ts) return '';
  const diff = Date.now() / 1000 - ts;
  if (diff < 45) return 'just now';
  if (diff < 3600) return `${Math.round(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.round(diff / 3600)}h ago`;
  if (diff < 86400 * 7) return `${Math.round(diff / 86400)}d ago`;
  return new Date(ts * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

export function clockTime(ts: number | null | undefined): string {
  if (!ts) return '';
  return new Date(ts * 1000).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
}

export function dateTime(ts: number | null | undefined): string {
  if (!ts) return '';
  return new Date(ts * 1000).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

export function basename(path: string): string {
  const p = (path || '').replace(/[\\/]+$/, '');
  const i = Math.max(p.lastIndexOf('/'), p.lastIndexOf('\\'));
  return i >= 0 ? p.slice(i + 1) : p;
}

export function shortModel(model: string): string {
  const m = model || '';
  const parts = m.split('/');
  const tail = parts[parts.length - 1] || m;
  return tail.length > 28 ? tail.slice(0, 27) + '…' : tail;
}

export function shortenPath(path: string, max = 42): string {
  if (!path) return '';
  const home = path.replace(/^\/root\b/, '~');
  if (home.length <= max) return home;
  const parts = home.split(/[\\/]/);
  const tail = parts.slice(-2).join('/');
  return '…/' + tail;
}

export function statusLabel(status: string): string {
  switch (status) {
    case 'running': return 'Working';
    case 'awaiting_approval': return 'Needs approval';
    case 'awaiting_input': return 'Waiting for you';
    case 'error': return 'Error';
    case 'interrupted': return 'Interrupted';
    default: return 'Idle';
  }
}

export function approvalLabel(mode: string): string {
  return mode === 'ask' ? 'Manual' : mode === 'auto' ? 'Auto' : 'YOLO';
}

export function uid(prefix = 'x'): string {
  return prefix + '_' + Math.random().toString(36).slice(2, 10);
}

export function cls(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(' ');
}

export function parseErrorText(err: unknown): string {
  if (!err) return 'Unknown error';
  if (typeof err === 'string') return err;
  if (err instanceof Error) return err.message;
  return String(err);
}
