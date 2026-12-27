/* Bottom status bar — configurable segments (Settings → Appearance → Status bar). */

import type { ReactElement } from 'react';
import { ArrowDown, ArrowUp, Coins, Cpu, Flame, Gauge, Hash, Server, Snowflake, Timer, Zap } from 'lucide-react';
import { useStore, useActiveTask } from '../lib/store';
import { cls, fmtCost, fmtNumber, fmtPercent, fmtTokens, shortModel, statusLabel } from '../lib/format';
import { getApiBase } from '../lib/api';

export const STATUS_ITEMS: { id: string; label: string }[] = [
  { id: 'status', label: 'Task status' },
  { id: 'model', label: 'Model' },
  { id: 'context', label: 'Context usage' },
  { id: 'tokens', label: 'Tokens in / out' },
  { id: 'cache', label: 'Cache hit rate' },
  { id: 'cache_state', label: 'Cache state (cold / hot)' },
  { id: 'cost', label: 'Session cost' },
  { id: 'latency', label: 'Latency / speed' },
  { id: 'backend', label: 'Backend' },
];

function costSourceText(task: { tokens_in: number; last_usage?: { cost_source?: string } | null }): string {
  const src = task.last_usage?.cost_source;
  if (src === 'provider') return 'reported by the provider';
  if (src === 'pricing') return 'estimated from the model\u2019s pricing';
  if (src === 'catalog') return 'estimated from the provider\u2019s model pricing catalog (models.dev)';
  if (src === 'unknown') return 'the provider reports no cost and the model has no pricing configured';
  return task.tokens_in > 0 ? 'cost unknown' : 'no model calls yet';
}

function cacheClass(rate: number): string {
  if (rate >= 0.9) return 'good';
  if (rate >= 0.6) return 'warn';
  return 'bad';
}

export function StatusBar() {
  const task = useActiveTask();
  const settings = useStore((s) => s.settings);
  const meta = useStore((s) => s.meta);
  const wsOpen = useStore((s) => s.wsOpen);
  const items = settings?.ui.status_bar?.length ? settings.ui.status_bar : ['status', 'model', 'context', 'tokens', 'cache', 'cache_state', 'cost', 'latency', 'backend'];

  const host = (() => {
    try {
      return new URL(getApiBase()).host;
    } catch {
      return 'backend';
    }
  })();

  if (!task) {
    return (
      <footer className="statusbar" data-testid="statusbar">
        <span className="sb-item sb-item--muted"><Server size={12} />{host}</span>
        <span className="sb-sep" />
        <span className="sb-item sb-item--muted">Salfa v{meta?.version || ''}</span>
        <span className="sb-grow" />
        <span className="sb-item sb-item--muted">
          <span className={cls('conn__dot', wsOpen ? 'is-on' : 'is-off')} style={{ width: 6, height: 6 }} />
          {wsOpen ? 'Live updates on' : 'Reconnecting…'}
        </span>
      </footer>
    );
  }

  const window = task.context_window || 0;
  const ctx = task.context_tokens || 0;
  const ratio = window ? Math.min(1, ctx / window) : 0;
  const last = task.last_usage;
  const cacheRate = task.tokens_in > 0 ? task.tokens_cached / task.tokens_in : 0;
  const turnCache = last && last.input_tokens ? (last.cached_tokens || 0) / last.input_tokens : 0;
  // Cold / hot of the conversation's last model call: hot = some of the prompt was served from
  // the provider's prefix cache; cold = nothing was cached yet (first turn, prompt changed, or
  // the provider didn't reuse it); unknown = no call yet.
  const lastCached = last?.cached_tokens || 0;
  const cacheState: 'hot' | 'cold' | 'unknown' = !last || !last.input_tokens ? 'unknown' : lastCached > 0 ? 'hot' : 'cold';
  const latency = last?.latency_ms || 0;
  const tps = latency > 0 && last?.output_tokens ? Math.round((last.output_tokens / latency) * 1000) : 0;
  const statusTone = task.status === 'running' ? 'running' : task.status === 'awaiting_approval' || task.status === 'awaiting_input' ? 'awaiting' : task.status === 'error' ? 'error' : '';

  const seg: Record<string, ReactElement | null> = {
    status: (
      <span key="status" className={cls('sb-item sb-pill', statusTone && `sb-pill--${statusTone}`)} title={`Task status: ${statusLabel(task.status)}`}>
        <span className={cls('tg', task.status === 'running' ? 'tg--running' : statusTone === 'awaiting' ? 'tg--awaiting' : task.status === 'error' ? 'tg--error' : 'tg--idle')} />
        {statusLabel(task.status)}
      </span>
    ),
    model: (
      <span key="model" className="sb-item" title={`${task.provider_id} / ${task.model}`}>
        <Cpu size={12} />
        {shortModel(task.model)}
      </span>
    ),
    context: window ? (
      <span key="context" className="sb-item" title={`Context window use: ${fmtNumber(ctx)} / ${fmtNumber(window)} tokens (${fmtPercent(ratio, 1)})`} data-testid="sb-context">
        <Gauge size={12} />
        <span className="meter"><span className={cls('meter__fill', ratio >= 0.9 ? 'is-hot' : ratio >= 0.75 ? 'is-warn' : '')} style={{ width: `${Math.max(2, ratio * 100)}%` }} /></span>
        <span>{fmtPercent(ratio, 0)}</span>
      </span>
    ) : null,
    tokens: (
      <span key="tokens" className="sb-item" title={`Session tokens — input ${fmtNumber(task.tokens_in)} (cached ${fmtNumber(task.tokens_cached)}), output ${fmtNumber(task.tokens_out)}`} data-testid="sb-tokens">
        <Hash size={12} />
        <ArrowUp size={11} />{fmtTokens(task.tokens_in)}
        <ArrowDown size={11} />{fmtTokens(task.tokens_out)}
      </span>
    ),
    cache: (
      <span key="cache" className={cls('sb-item sb-cache', cacheClass(cacheRate))} title={`Cache hit rate this session: ${fmtPercent(cacheRate, 1)} (${fmtNumber(task.tokens_cached)} cached of ${fmtNumber(task.tokens_in)} input tokens). Last turn: ${fmtPercent(turnCache, 1)}.\n\nProviders only cache prompts above a minimum size (a few hundred tokens) and report cached tokens only when they support prompt caching — short conversations can legitimately show 0% until the prefix grows. Regular tasks with a frozen prompt epoch typically hit 90%+ from the second turn on.`} data-testid="sb-cache">
        <Zap size={12} />
        <span>cache {fmtPercent(cacheRate, 0)}</span>
      </span>
    ),
    cache_state: (
      <span
        key="cache_state" data-testid="sb-cache-state" data-state={cacheState}
        className={cls('sb-item sb-cstate', `sb-cstate--${cacheState}`)}
        title={
          cacheState === 'hot'
            ? `Cache hot — the last call reused ${fmtPercent(turnCache, 1)} of its prompt from the provider's prompt cache (${fmtNumber(lastCached)} of ${fmtNumber(last?.input_tokens || 0)} input tokens). The prefix is cached, so the next turn should hit it again.`
            : cacheState === 'cold'
              ? `Cache cold — the last call had no cached prefix (0 of ${fmtNumber(last?.input_tokens || 0)} input tokens served from cache): first turn, prompt changed (new epoch / tools), or the provider did not reuse the cache. Now that this prompt is cached, the next turn usually turns hot.`
              : 'Cache state — no model call in this conversation yet. The first answer starts cold; follow-up turns can hit the cached prefix and show hot.'
        }
      >
        {cacheState === 'hot' ? <Flame size={12} /> : <Snowflake size={12} />}
        <span>cache {cacheState}</span>
      </span>
    ),
    cost: (
      <span
        key="cost" className="sb-item" data-testid="sb-cost"
        title={`Session cost: ${fmtCost(task.cost_usd)} — ${costSourceText(task)}.\nProvider-reported when the API returns the cost of each request (GitHub Copilot's copilot_usage.total_nano_aiu, gateways with usage.cost / total_cost); otherwise estimated from the model's pricing in Settings → Providers, or from the provider\u2019s model catalog (models.dev: CommandCode pricing and Copilot fallback, refreshed daily); \u201c—\u201d means the cost is unknown.\nTokens in ${fmtNumber(task.tokens_in)}, out ${fmtNumber(task.tokens_out)}.`}
      >
        <Coins size={12} />{fmtCost(task.cost_usd)}
      </span>
    ),
    latency: latency > 0 ? (
      <span key="latency" className="sb-item" title={`Last model call: ${latency} ms${tps ? `, ~${tps} tok/s` : ''}`}>
        <Timer size={12} />{(latency / 1000).toFixed(1)}s{tps ? ` · ${tps} tok/s` : ''}
      </span>
    ) : null,
    backend: (
      <span key="backend" className="sb-item" title={`Backend: ${getApiBase()}`}>
        <Server size={12} />{host}
      </span>
    ),
  };

  return (
    <footer className="statusbar" data-testid="statusbar">
      {items.map((id, i) => (
        <span key={id} className="sb-cell" style={{ display: 'inline-flex', alignItems: 'center' }}>
          {i > 0 && <span className="sb-sep" />}
          {seg[id] ?? null}
        </span>
      ))}
      <span className="sb-grow" />
      <span className="sb-item sb-item--muted" title="Prompt epoch — bumps when the system prompt is rebuilt (context reload)">
        epoch {task.prompt_epoch}
      </span>
    </footer>
  );
}
