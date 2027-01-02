/* Debug tab: captured model requests (exactly what was sent, incl. injected context) and the
   raw response / SSE events, recorded while Settings → Agent & compaction → Debug is enabled. */

import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { Bug, Copy, RefreshCw, Trash2 } from 'lucide-react';
import { api } from '../lib/api';
import { copyText } from '../lib/clipboard';
import { cls } from '../lib/format';
import { useStore } from '../lib/store';
import type { DebugEntry, DebugEntryMeta, Task } from '../lib/types';
import { Badge, Button } from '../components/ui';

type ViewKind = 'request' | 'response' | 'events';

function hhmmss(ts: number): string {
  const d = new Date(ts * 1000);
  const p = (n: number) => String(n).padStart(2, '0');
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

function kb(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)} MB`;
  if (n >= 1000) return `${(n / 1000).toFixed(1)} KB`;
  return `${n} B`;
}

function pretty(value: unknown): string {
  if (value === undefined || value === null) return '(nothing captured)';
  if (typeof value === 'string') {
    try {
      return JSON.stringify(JSON.parse(value), null, 2);
    } catch {
      return value;
    }
  }
  return JSON.stringify(value, null, 2);
}

/** Lightweight JSON syntax highlighter (no extra dependency): keys, strings, numbers,
 *  booleans/null and structural punctuation. Non-JSON text (event separators, empty markers)
 *  passes through unchanged. */
const JSON_TOKEN_RE = /("(?:\\.|[^"\\])*")(\s*:)?|-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b|\b(?:true|false|null)\b|[{}[\],:]/g;

function highlightJson(text: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let last = 0;
  let key = 0;
  let match: RegExpExecArray | null;
  JSON_TOKEN_RE.lastIndex = 0;
  while ((match = JSON_TOKEN_RE.exec(text)) !== null) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    const token = match[0];
    if (match[1] !== undefined) {
      if (match[2] !== undefined) {
        nodes.push(<span key={key++} className="dbg-tok-key">{match[1]}</span>);
        nodes.push(<span key={key++} className="dbg-tok-punct">{match[2]}</span>);
      } else {
        nodes.push(<span key={key++} className="dbg-tok-string">{match[1]}</span>);
      }
    } else if (/^-?\d/.test(token)) {
      nodes.push(<span key={key++} className="dbg-tok-number">{token}</span>);
    } else if (token === 'true' || token === 'false' || token === 'null') {
      nodes.push(<span key={key++} className="dbg-tok-literal">{token}</span>);
    } else {
      nodes.push(<span key={key++} className="dbg-tok-punct">{token}</span>);
    }
    last = match.index + token.length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

export function DebugTab({ task }: { task: Task }) {
  const settings = useStore((s) => s.settings);
  const debugVersion = useStore((s) => s.debugVersion);
  const toast = useStore((s) => s.toast);
  const [entries, setEntries] = useState<DebugEntryMeta[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [entry, setEntry] = useState<DebugEntry | null>(null);
  const [view, setView] = useState<ViewKind>('request');
  const [loading, setLoading] = useState(true);
  const [loadingEntry, setLoadingEntry] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const enabled = !!settings?.debug.enabled;

  const loadEntries = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.debugEntries(task.id);
      setEntries(res.entries);
      setError('');
      setSelectedId((cur) => {
        if (cur && res.entries.some((e) => e.id === cur)) return cur;
        return res.entries.length ? res.entries[res.entries.length - 1].id : null;
      });
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  }, [task.id]);

  useEffect(() => {
    void loadEntries();
  }, [loadEntries, debugVersion]);

  useEffect(() => {
    let cancelled = false;
    if (!selectedId) {
      setEntry(null);
      return;
    }
    setLoadingEntry(true);
    api.debugEntry(task.id, selectedId)
      .then((res) => {
        if (!cancelled) setEntry(res.entry);
      })
      .catch((err) => {
        if (!cancelled) setEntry(null);
        if (!cancelled) setError((err as Error).message);
      })
      .finally(() => {
        if (!cancelled) setLoadingEntry(false);
      });
    return () => {
      cancelled = true;
    };
  }, [task.id, selectedId, debugVersion]);

  const rawEvents = useMemo(() => {
    const res = entry?.response;
    if (!res || typeof res !== 'object') return null;
    const ev = (res as { raw_events?: unknown }).raw_events;
    return Array.isArray(ev) ? ev : null;
  }, [entry]);

  const responseSummary = useMemo(() => {
    const res = entry?.response;
    if (!res || typeof res !== 'object') return res ?? null;
    const { raw_events: _ignored, ...rest } = res as Record<string, unknown>;
    return rest;
  }, [entry]);

  const viewText = useMemo(() => {
    if (!entry) return '';
    if (view === 'request') return pretty(entry.request);
    if (view === 'response') return pretty(responseSummary);
    return rawEvents ? rawEvents.map((ev, i) => `── event ${i + 1} ──\n${pretty(ev)}`).join('\n\n') : '(no stream events captured — the response was not streamed)';
  }, [entry, view, responseSummary, rawEvents]);

  const highlightedView = useMemo(() => highlightJson(viewText), [viewText]);

  const copyView = async () => {
    if (await copyText(viewText)) {
      toast('success', 'Copied', 'The current view was copied to the clipboard as JSON.');
    } else {
      toast('error', 'Copy failed', 'Your browser blocked clipboard access.');
    }
  };

  const clearAll = async () => {
    setBusy(true);
    try {
      const res = await api.clearDebug(task.id);
      toast('info', 'Debug log cleared', `${res.cleared} captured request${res.cleared === 1 ? '' : 's'} removed for this task.`);
      setSelectedId(null);
      setEntry(null);
      await loadEntries();
    } catch (err) {
      toast('error', 'Could not clear the debug log', (err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="dbg" data-testid="debug-tab">
      <div className="dbg__bar">
        <span className="dbg__title"><Bug size={14} /> Debug — model requests &amp; responses</span>
        <span className="dbg__count">{entries.length} capture{entries.length === 1 ? '' : 's'}</span>
        {!enabled && <Badge tone="amber">capture off</Badge>}
        <span className="grow" />
        <Button size="xs" variant="secondary" icon={RefreshCw} onClick={() => void loadEntries()} data-testid="debug-refresh">Refresh</Button>
        <Button size="xs" variant="secondary" icon={Copy} onClick={() => void copyView()} disabled={!entry} data-testid="debug-copy">Copy view</Button>
        <Button size="xs" variant="ghost" icon={Trash2} onClick={() => void clearAll()} disabled={busy || entries.length === 0} data-testid="debug-clear">Clear</Button>
      </div>

      {!enabled && (
        <div className="dbg__banner" data-testid="debug-banner">
          Capture is <b>off</b>. Enable it in Settings → Agent &amp; compaction → Debug to record every request Salfa sends
          (system prompt, injected context, messages, tools) and the raw response. Existing captures stay visible.
        </div>
      )}
      {error && <div className="dbg__banner dbg__banner--err">{error}</div>}

      <div className="dbg__body">
        <aside className="dbg__list scroll-y">
          {loading && entries.length === 0 && <div className="dbg__hint">Loading…</div>}
          {!loading && entries.length === 0 && (
            <div className="dbg__empty" data-testid="debug-empty">
              <Bug size={18} />
              <div>No captured requests yet.</div>
              <small>{enabled ? 'Send a message in the Chat tab — every model call (including title/compaction/reflection) will appear here.' : 'Turn Debug on, then send a message in the Chat tab.'}</small>
            </div>
          )}
          {entries.map((e, i) => (
            <button
              key={e.id}
              className={cls('dbg-entry', selectedId === e.id && 'is-sel')}
              onClick={() => setSelectedId(e.id)}
              data-testid="debug-entry"
              data-entry-id={e.id}
              data-purpose={e.purpose}
              data-status={e.status}
            >
              <div className="dbg-entry__top">
                <span className="mono dbg-entry__idx">#{i + 1}</span>
                <span className={cls('dbg-entry__purpose', `is-${e.purpose}`)}>{e.purpose}</span>
                <span className="grow" />
                <span className={cls('dbg-entry__status', e.status === 'ok' ? 'is-ok' : 'is-bad')}>{e.status}</span>
              </div>
              <div className="dbg-entry__sub mono">{hhmmss(e.created_at)} · {e.latency_ms} ms{e.attempt > 1 ? ` · attempt ${e.attempt}` : ''}</div>
              <div className="dbg-entry__sub">{e.model || e.provider_id || '—'} · ↑{kb(e.request_chars)} ↓{kb(e.response_chars)}</div>
            </button>
          ))}
        </aside>

        <section className="dbg__detail" data-testid="debug-detail">
          {!entry && (
            <div className="dbg__hint">{loadingEntry ? 'Loading capture…' : 'Select a captured request to inspect what was sent and what came back.'}</div>
          )}
          {entry && (
            <>
              <div className="dbg__meta">
                <span className="mono dbg__meta-id">{entry.purpose} · {entry.provider_id || '—'} / {entry.model || '—'}</span>
                <span className="muted">attempt {entry.attempt} · {entry.latency_ms} ms · status {entry.status}</span>
                <span className="grow" />
                <div className="segmented segmented--xs" role="tablist">
                  <button role="tab" aria-selected={view === 'request'} className={cls('segmented__item', view === 'request' && 'is-active')} onClick={() => setView('request')} data-testid="debug-view-request"><span>Request</span></button>
                  <button role="tab" aria-selected={view === 'response'} className={cls('segmented__item', view === 'response' && 'is-active')} onClick={() => setView('response')} data-testid="debug-view-response"><span>Response</span></button>
                  <button role="tab" aria-selected={view === 'events'} className={cls('segmented__item', view === 'events' && 'is-active')} onClick={() => setView('events')} data-testid="debug-view-events">
                    <span>Stream events{rawEvents ? ` (${rawEvents.length})` : ''}</span>
                  </button>
                </div>
              </div>
              <div className="dbg__viewinfo">
                {view === 'request' && 'Exactly what Salfa sent to the provider: URL, redacted headers and the request body — including the full system prompt (with injected context such as references, workflow status and memory), every message and the tool schemas.'}
                {view === 'response' && 'Assembled response: assistant text, reasoning, tool calls, usage/cache numbers, finish reason — or the error that came back.'}
                {view === 'events' && 'The raw response chunks as they arrived from the provider (SSE data events), in order.'}
              </div>
              <pre className="dbg__pre scroll-y" data-testid="debug-json" data-view={view}><code className="dbg__code">{highlightedView}</code></pre>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
