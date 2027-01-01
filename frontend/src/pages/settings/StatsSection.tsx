/* Settings → Statistics: token usage, cost, cache efficiency, tasks and learning for a period. */

import { useCallback, useEffect, useMemo, useState } from 'react';
import { Activity, BarChart3, Brain, CheckCircle2, Circle, Clock, Coins, Database, Flame, GitPullRequest, ListChecks, RefreshCw, Sparkles, Zap } from 'lucide-react';
import { api } from '../../lib/api';
import { cls, clockTime, fmtCost, fmtNumber, fmtPercent, fmtTokens, relativeTime } from '../../lib/format';
import { useStore } from '../../lib/store';
import type { StatsData, StatsDaily } from '../../lib/types';
import { Button, InlineError, SectionCard, Segmented } from '../../components/ui';

const PERIODS: { value: number; label: string }[] = [
  { value: 7, label: '7 days' },
  { value: 30, label: '30 days' },
  { value: 90, label: '90 days' },
  { value: 365, label: '1 year' },
  { value: 0, label: 'All time' },
];

const PURPOSE_LABEL: Record<string, string> = {
  main: 'Tasks (main loop)',
  subagent: 'Subagents',
  title: 'Title generation',
  compaction: 'Context compaction',
  reflection: 'Reflection (learning)',
  vision: 'Vision (images)',
  skill_assist: 'Skill assistant',
  review: 'Review',
};

function shortDate(iso: string): string {
  const parts = iso.split('-');
  return parts.length === 3 ? `${parts[1]}/${parts[2]}` : iso;
}

function DailyChart({ daily, loading }: { daily: StatsDaily[]; loading: boolean }) {
  const W = 760;
  const H = 200;
  const padL = 8;
  const padR = 8;
  const plotTop = 16;
  const plotH = 128;
  const plotW = W - padL - padR;
  const n = daily.length;
  const max = Math.max(1, ...daily.map((d) => d.tokens_total || 0));
  const gap = n > 120 ? 0.6 : n > 45 ? 1 : n > 20 ? 2 : 4;
  const slot = n ? plotW / n : plotW;
  const barW = Math.max(1, slot - gap);
  const labelEvery = Math.max(1, Math.ceil(n / 7));
  const hasData = daily.some((d) => (d.tokens_total || 0) > 0);

  if (!n) return <div className="stats-chart__empty">No usage data in this period yet.</div>;

  return (
    <div className="stats-chart" data-testid="stats-chart">
      <div className="stats-chart__legend">
        <span><i className="is-cached" />Cached input</span>
        <span><i className="is-uncached" />Uncached input</span>
        <span><i className="is-output" />Output</span>
        <span className="stats-chart__max">peak {fmtTokens(max)} tokens</span>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Daily token usage" preserveAspectRatio="none">
        {[0.25, 0.5, 0.75, 1].map((frac) => (
          <line key={frac} x1={padL} x2={W - padR} y1={plotTop + plotH - frac * plotH} y2={plotTop + plotH - frac * plotH} className="stats-chart__grid" />
        ))}
        <line x1={padL} x2={W - padR} y1={plotTop + plotH} y2={plotTop + plotH} className="stats-chart__axis" />
        {daily.map((d, i) => {
          const x = padL + i * slot + (slot - barW) / 2;
          const cachedH = ((d.tokens_cached || 0) / max) * plotH;
          const uncachedH = ((d.uncached_tokens || 0) / max) * plotH;
          const outH = ((d.tokens_out || 0) / max) * plotH;
          const baseY = plotTop + plotH;
          const yCached = baseY - cachedH;
          const yUncached = yCached - uncachedH;
          const yOut = yUncached - outH;
          return (
            <g key={d.date}>
              <title>{`${d.date}: ${fmtNumber(d.tokens_total)} tokens (${fmtNumber(d.tokens_cached)} cached in, ${fmtNumber(d.uncached_tokens)} uncached in, ${fmtNumber(d.tokens_out)} out) · ${d.requests} calls · ${fmtCost(d.cost_usd)}`}</title>
              {cachedH > 0 && <rect x={x} y={yCached} width={barW} height={cachedH} rx={barW > 3 ? 1 : 0} className="stats-bar is-cached" />}
              {uncachedH > 0 && <rect x={x} y={yUncached} width={barW} height={uncachedH} className="stats-bar is-uncached" />}
              {outH > 0 && <rect x={x} y={yOut} width={barW} height={outH} rx={barW > 3 ? 1 : 0} className="stats-bar is-output" />}
            </g>
          );
        })}
        {daily.map((d, i) => {
          if (i % labelEvery !== 0 && i !== n - 1) return null;
          return (
            <text key={`l-${d.date}`} x={padL + i * slot + slot / 2} y={H - 28} textAnchor={i === 0 ? 'start' : i === n - 1 ? 'end' : 'middle'} className="stats-chart__label">
              {shortDate(d.date)}
            </text>
          );
        })}
        {!hasData && !loading && (
          <text x={W / 2} y={plotTop + plotH / 2} textAnchor="middle" className="stats-chart__nolabel">No token usage in this period yet</text>
        )}
      </svg>
    </div>
  );
}

function CacheMeter({ rate }: { rate: number }) {
  return (
    <span className="stats-meter" title={`${fmtPercent(rate, 1)} cached`}>
      <span className={cls('stats-meter__fill', rate >= 0.8 ? 'is-good' : rate >= 0.5 ? 'is-mid' : 'is-low')} style={{ width: `${Math.max(2, Math.min(100, rate * 100))}%` }} />
    </span>
  );
}

export function StatsSection() {
  const openTask = useStore((s) => s.openTask);
  const [days, setDays] = useState(30);
  const [data, setData] = useState<StatsData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = useCallback(async (period: number) => {
    setLoading(true);
    setError('');
    try {
      const res = await api.stats(period);
      setData(res);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(days);
  }, [days, load]);

  const periodLabel = useMemo(() => PERIODS.find((p) => p.value === days)?.label || `${days} days`, [days]);
  const t = data?.totals;

  return (
    <div className="stats" data-testid="stats-section">
      <div className="stats__bar">
        <div className="stats__bar-text">
          <div className="stats__title"><BarChart3 size={16} /> Usage statistics</div>
          <div className="stats__sub">
            {data ? (
              <>Updated {clockTime(data.generated_at)} · {data.days === 0 ? 'all recorded usage' : `last ${data.days} days`}</>
            ) : 'Token usage, cost, cache efficiency and task activity'}
          </div>
        </div>
        <div className="stats__bar-actions">
          <Segmented
            value={String(days)}
            onChange={(v) => setDays(Number(v))}
            options={PERIODS.map((p) => ({ value: String(p.value), label: p.label, testId: `stats-period-${p.value}` }))}
          />
          <Button variant="ghost" size="sm" icon={RefreshCw} loading={loading} onClick={() => void load(days)} data-testid="stats-refresh" title="Refresh statistics">Refresh</Button>
        </div>
      </div>

      {error && <InlineError>{error}</InlineError>}

      {!data && loading && (
        <div className="stats__loading" data-testid="stats-loading"><RefreshCw size={15} className="spin" /> Loading statistics…</div>
      )}

      {data && t && (
        <>
          <div className="stats-kpis" data-testid="stats-kpis">
            <div className="stats-kpi stats-kpi--accent" data-testid="stat-total-tokens">
              <div className="stats-kpi__label"><Database size={12} /> Total tokens</div>
              <div className="stats-kpi__value" title={`${fmtNumber(t.tokens_total)} tokens`}>{fmtTokens(t.tokens_total)}</div>
              <div className="stats-kpi__sub">↑ {fmtTokens(t.tokens_in)} in · ↓ {fmtTokens(t.tokens_out)} out</div>
            </div>
            <div className="stats-kpi" data-testid="stat-cache-hit">
              <div className="stats-kpi__label"><Flame size={12} /> Cache hit rate</div>
              <div className="stats-kpi__value">{fmtPercent(t.cache_hit_rate, 1)}</div>
              <div className="stats-kpi__sub">{fmtTokens(t.tokens_cached)} cached · {fmtTokens(t.uncached_tokens)} uncached</div>
            </div>
            <div className="stats-kpi" data-testid="stat-cost">
              <div className="stats-kpi__label"><Coins size={12} /> Total cost</div>
              <div className="stats-kpi__value">{fmtCost(t.cost_usd)}</div>
              <div className="stats-kpi__sub">{t.tasks_created > 0 ? `${fmtCost(t.cost_per_task)} / task created` : 'no tasks created in period'}</div>
            </div>
            <div className="stats-kpi" data-testid="stat-requests">
              <div className="stats-kpi__label"><Zap size={12} /> Model calls</div>
              <div className="stats-kpi__value">{fmtNumber(t.requests)}</div>
              <div className="stats-kpi__sub">{t.requests > 0 ? `${fmtTokens(Math.round(t.tokens_total / t.requests))} avg · ${(t.avg_latency_ms / 1000).toFixed(1)}s latency` : 'no calls in period'}</div>
            </div>
            <div className="stats-kpi" data-testid="stat-tasks">
              <div className="stats-kpi__label"><ListChecks size={12} /> Tasks created</div>
              <div className="stats-kpi__value">{fmtNumber(t.tasks_created)}</div>
              <div className="stats-kpi__sub">{t.tasks_total} total · {fmtTokens(t.tokens_per_task)} tokens / task</div>
            </div>
            <div className="stats-kpi" data-testid="stat-tokens-text">
              <div className="stats-kpi__label"><Activity size={12} /> Input / output split</div>
              <div className="stats-kpi__value">{fmtTokens(t.tokens_in)} <small>/ {fmtTokens(t.tokens_out)}</small></div>
              <div className="stats-kpi__sub">output share {fmtPercent(t.tokens_total ? t.tokens_out / t.tokens_total : 0, 0)}</div>
            </div>
          </div>

          <SectionCard
            title="Tokens per day"
            description="Cached input, uncached input and output tokens per day. Hover a bar for exact numbers, calls and cost."
            className="stats-card"
          >
            <DailyChart daily={data.daily} loading={loading} />
          </SectionCard>

          <div className="stats-grid">
            <SectionCard title="By model" description="Where your tokens and cost went." className="stats-card" >
              <div className="stats-table" data-testid="stats-models">
                {data.by_model.length === 0 ? (
                  <div className="stats-empty">No model calls recorded in this period yet.</div>
                ) : (
                  <table>
                    <thead>
                      <tr><th>Model</th><th>Calls</th><th>Tokens</th><th>Cache</th><th>Cost</th></tr>
                    </thead>
                    <tbody>
                      {data.by_model.map((m) => (
                        <tr key={`${m.provider_id}/${m.model}`}>
                          <td>
                            <div className="stats-table__name mono truncate" title={`${m.provider_id} / ${m.model}`}>{m.model || 'unknown'}</div>
                            <div className="stats-table__sub truncate">{m.provider_id || 'provider'}</div>
                          </td>
                          <td className="num">{fmtNumber(m.requests)}</td>
                          <td className="num" title={`${fmtNumber(m.tokens_in)} in · ${fmtNumber(m.tokens_out)} out`}>
                            <div>{fmtTokens(m.tokens_total)}</div>
                            <div className="stats-table__sub">↑{fmtTokens(m.tokens_in)} ↓{fmtTokens(m.tokens_out)}</div>
                          </td>
                          <td><div className="stats-cachecell"><CacheMeter rate={m.cache_hit_rate} /><span>{fmtPercent(m.cache_hit_rate, 0)}</span></div></td>
                          <td className="num">{fmtCost(m.cost_usd)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </SectionCard>

            <SectionCard title="By purpose" description="Main task loop vs auxiliary calls." className="stats-card">
              <div className="stats-table" data-testid="stats-purposes">
                {data.by_purpose.length === 0 ? (
                  <div className="stats-empty">No calls recorded in this period yet.</div>
                ) : (
                  <table>
                    <thead>
                      <tr><th>Purpose</th><th>Calls</th><th>Tokens</th><th>Cost</th></tr>
                    </thead>
                    <tbody>
                      {data.by_purpose.map((p) => (
                        <tr key={p.purpose}>
                          <td><div className="stats-table__name">{PURPOSE_LABEL[p.purpose] || p.purpose}</div><div className="stats-table__sub">{fmtPercent(t.tokens_total ? p.tokens_total / t.tokens_total : 0, 0)} of tokens</div></td>
                          <td className="num">{fmtNumber(p.requests)}</td>
                          <td className="num">{fmtTokens(p.tokens_total)}</td>
                          <td className="num">{fmtCost(p.cost_usd)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </SectionCard>
          </div>

          <div className="stats-grid">
            <SectionCard title="Tasks" description="Current lifecycle across all tasks, plus tasks created in the selected period." className="stats-card">
              <div className="stats-tasks" data-testid="stats-tasks">
                <div className="stats-tasktile is-active"><Circle size={13} /><b>{data.tasks.by_lifecycle.active}</b><span>Active</span></div>
                <div className="stats-tasktile is-done"><CheckCircle2 size={13} /><b>{data.tasks.by_lifecycle.done}</b><span>Done</span></div>
                <div className="stats-tasktile is-abandoned"><span className="stats-tasktile__x">×</span><b>{data.tasks.by_lifecycle.abandoned}</b><span>Abandoned</span></div>
                <div className="stats-tasktile"><ListChecks size={13} /><b>{data.tasks.created_in_period}</b><span>Created ({periodLabel})</span></div>
              </div>
              <div className="stats-taskmeta">
                {Object.entries(data.tasks.by_status).filter(([, n]) => n > 0).map(([k, n]) => (
                  <span key={k} className="stats-pill">{k}: <b>{n}</b></span>
                ))}
              </div>
              <div className="stats-learning">
                <div className="stats-learning__head"><Brain size={13} /> Learning (manual reflection)</div>
                <div className="stats-learning__row">
                  <span><Sparkles size={12} /> Applied <b>{data.learnings.applied || 0}</b></span>
                  <span>Pending <b>{data.learnings.pending || 0}</b></span>
                  <span>Undone <b>{data.learnings.undone || 0}</b></span>
                </div>
              </div>
            </SectionCard>

            <SectionCard title="Top tasks" description="Tasks that used the most tokens in the selected period." className="stats-card">
              <div className="stats-top" data-testid="stats-top-tasks">
                {data.top_tasks.length === 0 ? (
                  <div className="stats-empty">No task usage in this period yet.</div>
                ) : (
                  data.top_tasks.map((task) => (
                    <button key={task.id} type="button" className="stats-toprow" onClick={() => openTask(task.id)} data-testid="stats-top-task" title="Open task">
                      <span className={cls('stats-toprow__dot', `is-${task.lifecycle || 'active'}`)} />
                      <span className="stats-toprow__main">
                        <span className="stats-toprow__title truncate">{task.title}</span>
                        <span className="stats-toprow__meta">{task.lifecycle} · {task.status} · {fmtNumber(task.requests)} calls · {relativeTime(data.generated_at)}</span>
                      </span>
                      <span className="stats-toprow__num">{fmtTokens(task.tokens_total)}<small>{fmtCost(task.cost_usd)}</small></span>
                    </button>
                  ))
                )}
              </div>
            </SectionCard>
          </div>

          <div className="stats__foot">
            <Clock size={11} /> Period: {periodLabel}{data.since ? ` · since ${new Date(data.since * 1000).toLocaleDateString()}` : ''} · All token/cost totals come from recorded model calls; cache hit rate = cached input / input tokens.
            <span className="grow" />
            <GitPullRequest size={11} /> {data.totals.tasks_created} task{data.totals.tasks_created === 1 ? '' : 's'} created in this period
          </div>
        </>
      )}
    </div>
  );
}

export default StatsSection;
