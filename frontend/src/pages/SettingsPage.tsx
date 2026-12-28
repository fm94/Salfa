/* Settings page: sectioned sub-navigation with focused forms for every part of Salfa. */

import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Bot, Brain, Check, CheckCircle2, ChevronDown, Cpu, GitBranch, GitCommitHorizontal, Info, KeyRound, Loader2, Palette, Plus,
  RefreshCw, Save, Server, ShieldCheck, SlidersHorizontal, Trash2, Unplug, XCircle,
} from 'lucide-react';
import { api } from '../lib/api';
import { cls, dateTime, relativeTime } from '../lib/format';
import { applySettingsPatch } from '../lib/settings';
import { useStore } from '../lib/store';
import { STATUS_ITEMS } from '../components/StatusBar';
import { Badge, Button, Field, InlineError, Input, Modal, PageHeader, SectionCard, Segmented, Select, Switch, Textarea } from '../components/ui';
import { ProvidersSettings } from './settings/ProvidersSettings';
import type { ApprovalMode, AuxTask, SendMode, UpdateApplyResult, UpdateStatus, WebSettings } from '../lib/types';

const SECTIONS: { id: string; label: string; icon: typeof Info; desc: string }[] = [
  { id: 'general', label: 'General', icon: SlidersHorizontal, desc: 'Defaults for new tasks' },
  { id: 'providers', label: 'Providers', icon: KeyRound, desc: 'Endpoints, keys, models' },
  { id: 'models', label: 'Models & auxiliary', icon: Cpu, desc: 'Default model + per-purpose routing' },
  { id: 'agent', label: 'Agent & compaction', icon: Bot, desc: 'Loop, shell, compaction, web access' },
  { id: 'approvals', label: 'Approvals', icon: ShieldCheck, desc: 'Modes and allow rules' },
  { id: 'context', label: 'Context & learning', icon: Brain, desc: 'Standards, memory, skills, reflection' },
  { id: 'appearance', label: 'Appearance', icon: Palette, desc: 'Theme, accent, status bar' },
  { id: 'backend', label: 'Backend', icon: Server, desc: 'Host, token, connections' },
  { id: 'update', label: 'Update', icon: RefreshCw, desc: 'Pull, rebuild, restart' },
  { id: 'about', label: 'About', icon: Info, desc: 'Version & paths' },
];

const EFFORTS = [
  { value: '', label: 'Provider default' }, { value: 'off', label: 'Off' }, { value: 'low', label: 'Low' }, { value: 'high', label: 'High' }, { value: 'max', label: 'Max' },
];

const ACCENTS: { id: string; label: string; color: string }[] = [
  { id: 'indigo', label: 'Indigo', color: '#7d8bff' }, { id: 'violet', label: 'Violet', color: '#a78bfa' },
  { id: 'sky', label: 'Sky', color: '#38bdf8' }, { id: 'emerald', label: 'Emerald', color: '#34d399' },
  { id: 'amber', label: 'Amber', color: '#f59e0b' }, { id: 'rose', label: 'Rose', color: '#fb7185' },
];

/* ------------------------------------------------------------------ general */

function GeneralSection() {
  const settings = useStore((s) => s.settings)!;
  const toast = useStore((s) => s.toast);
  const providers = Object.entries(settings.providers).filter(([, p]) => p.enabled);
  const [provider, setProvider] = useState(settings.model.provider || '');
  const [model, setModel] = useState(settings.model.model || '');
  const [approval, setApproval] = useState<ApprovalMode>(settings.agent.approval_mode);
  const [sendMode, setSendMode] = useState<SendMode>(settings.agent.send_mode);
  const [effort, setEffort] = useState(settings.agent.reasoning_effort || '');
  const [maxSteps, setMaxSteps] = useState(String(settings.agent.max_steps));
  const [saving, setSaving] = useState(false);

  const save = async () => {
    setSaving(true);
    try {
      await applySettingsPatch({
        model: { provider: provider || null, model: model || null },
        agent: { approval_mode: approval, send_mode: sendMode, reasoning_effort: effort || null, max_steps: Math.max(1, Number(maxSteps) || 100) },
      });
      toast('success', 'General settings saved');
    } catch { /* toast handled */ } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <SectionCard title="Default model for new tasks" description="Tasks start with the selected agent's model if it has one, otherwise this default. You can switch any task's model later in its header.">
        <div className="grid-2">
          <Field label="Provider">
            <Select value={provider} onChange={(e) => {
              const p = e.target.value;
              setProvider(p);
              const first = p ? settings.providers[p]?.models[0]?.id || '' : '';
              setModel(first);
            }} data-testid="default-provider">
              <option value="">First available provider</option>
              {providers.map(([pid, p]) => <option key={pid} value={pid}>{p.name || pid}</option>)}
            </Select>
          </Field>
          <Field label="Model">
            <Select value={model} onChange={(e) => setModel(e.target.value)} data-testid="default-model">
              <option value="">First model</option>
              {(settings.providers[provider]?.models || []).map((m) => <option key={m.id} value={m.id}>{m.id}</option>)}
            </Select>
          </Field>
        </div>
      </SectionCard>

      <SectionCard title="Defaults for new tasks">
        <div className="grid-2">
          <Field label="Approval mode" hint={approval === 'ask' ? 'Every side-effect action asks first.' : approval === 'auto' ? 'Reads run freely; edits, commands and mutating tools ask.' : 'Everything is auto-approved.'}>
            <Segmented size="md" value={approval} onChange={setApproval} options={[{ value: 'ask', label: 'Manual' }, { value: 'auto', label: 'Auto' }, { value: 'yolo', label: 'YOLO' }]} />
          </Field>
          <Field label="Sending while the agent works" hint="Queue waits for the current turn; steer injects your message at the next step.">
            <Segmented size="md" value={sendMode} onChange={setSendMode} options={[{ value: 'queue', label: 'Queue' }, { value: 'steer', label: 'Steer' }]} />
          </Field>
        </div>
        <div className="grid-2" style={{ marginTop: 12 }}>
          <Field label="Reasoning effort default" hint="Applies to reasoning models (DeepSeek: off / low / high / max).">
            <Select value={effort} onChange={(e) => setEffort(e.target.value)}>
              {EFFORTS.map((e) => <option key={e.value} value={e.value}>{e.label}</option>)}
            </Select>
          </Field>
          <Field label="Max steps per turn" hint="Model calls (with their tool batches) before the agent pauses for you.">
            <Input type="number" min={1} max={1000} value={maxSteps} onChange={(e) => setMaxSteps(e.target.value)} />
          </Field>
        </div>
        <div className="row" style={{ marginTop: 14 }}>
          <Button variant="primary" icon={Save} loading={saving} onClick={save} data-testid="save-general">Save general settings</Button>
        </div>
      </SectionCard>
    </>
  );
}

/* ----------------------------------------------------------- models & aux */

const AUX_ROWS: { purpose: 'title' | 'compaction' | 'reflection'; label: string; icon: typeof Info; desc: string }[] = [
  { purpose: 'title', label: 'Title generation', icon: Info, desc: 'Names a new task from its first message. Runs once per task.' },
  { purpose: 'compaction', label: 'Context compaction', icon: Info, desc: 'Summarizes earlier messages into a handoff note when the context fills.' },
  { purpose: 'reflection', label: 'Reflection (learning)', icon: Brain, desc: 'Reviews a finished turn and proposes memory updates and new skills.' },
];

function AuxRow({ purpose, label, desc, icon: Icon }: { purpose: 'title' | 'compaction' | 'reflection'; label: string; desc: string; icon: typeof Info }) {
  const settings = useStore((s) => s.settings)!;
  const toast = useStore((s) => s.toast);
  const aux: AuxTask = settings.auxiliary[purpose];
  const providers = Object.entries(settings.providers).filter(([, p]) => p.enabled);
  const [enabled, setEnabled] = useState(aux.enabled);
  const [provider, setProvider] = useState(aux.provider || '');
  const [model, setModel] = useState(aux.model || '');
  const [effort, setEffort] = useState(aux.reasoning_effort || '');

  const patch = async (next: Partial<{ enabled: boolean; provider: string; model: string; effort: string }>) => {
    const v = {
      enabled: next.enabled !== undefined ? next.enabled : enabled,
      provider: next.provider !== undefined ? next.provider : provider,
      model: next.model !== undefined ? next.model : model,
      effort: next.effort !== undefined ? next.effort : effort,
    };
    setEnabled(v.enabled); setProvider(v.provider); setModel(v.model); setEffort(v.effort);
    try {
      await applySettingsPatch({ auxiliary: { [purpose]: { enabled: v.enabled, provider: v.provider || null, model: v.model || null, reasoning_effort: v.effort || null } } });
    } catch {
      toast('error', 'Could not update auxiliary routing');
    }
  };

  return (
    <div className="aux-row" data-testid={`aux-row-${purpose}`}>
      <div className="aux-row__label">
        <span className="aux-row__icon"><Icon size={14} /></span>
        <div>
          <div style={{ fontWeight: 600, fontSize: 13 }}>{label}</div>
          <div className="muted" style={{ fontSize: 11.5, lineHeight: 1.45 }}>{desc}</div>
        </div>
      </div>
      <div className="aux-row__controls">
        <Switch checked={enabled} onChange={(v) => patch({ enabled: v })} label={`${label} enabled`} />
        <Select value={provider} onChange={(e) => {
          const p = e.target.value;
          const first = p ? settings.providers[p]?.models[0]?.id || '' : '';
          void patch({ provider: p, model: first });
        }} data-testid={`aux-provider-${purpose}`}>
          <option value="">Same as the task’s model</option>
          {providers.map(([pid, p]) => <option key={pid} value={pid}>{p.name || pid}</option>)}
        </Select>
        <Select value={model} disabled={!provider} onChange={(e) => patch({ model: e.target.value })} data-testid={`aux-model-${purpose}`}>
          {!provider && <option value="">Task’s model</option>}
          {(settings.providers[provider]?.models || []).map((m) => <option key={m.id} value={m.id}>{m.id}</option>)}
        </Select>
        <Select value={effort} onChange={(e) => patch({ effort: e.target.value })}>
          {EFFORTS.map((e) => <option key={e.value} value={e.value}>{e.label}</option>)}
        </Select>
      </div>
    </div>
  );
}

function ModelsSection() {
  return (
    <>
      <SectionCard
        title="Auxiliary model routing"
        description="Like Hermes: each background job can use its own provider and model, or follow the task’s model. Leave on “Same as the task’s model” to keep one key and one billing line."
      >
        <div className="aux-list">
          {AUX_ROWS.map((r) => <AuxRow key={r.purpose} {...r} />)}
        </div>
      </SectionCard>
      <SectionCard title="Why route auxiliary work separately?" description="Title generation is tiny — a cheap fast model is plenty. Reflection and compaction read a lot but write little, so a low reasoning effort keeps them cheap. Pinning them to a different provider keeps them working even if the main provider is rate-limited.">
        <div className="muted" style={{ fontSize: 12.5, lineHeight: 1.6 }}>
          Auxiliary calls never touch the conversation’s prompt prefix, so they don’t affect the main cache hit rate. Their usage is logged separately (per purpose) and is not counted in the task’s session totals.
        </div>
      </SectionCard>
    </>
  );
}

/* ---------------------------------------------------------- agent settings */

function AgentSection() {
  const settings = useStore((s) => s.settings)!;
  const toast = useStore((s) => s.toast);
  const [d, setD] = useState({
    max_steps: settings.agent.max_steps,
    compaction_enabled: settings.agent.compaction.enabled,
    threshold: Math.round(settings.agent.compaction.auto_threshold * 100),
    keep: settings.agent.compaction.keep_recent_tokens,
    summary_max: settings.agent.compaction.summary_max_tokens,
    shell_timeout: settings.agent.shell.timeout_s,
    shell_chars: settings.agent.shell.max_output_chars,
  });
  const [saving, setSaving] = useState(false);

  const save = async () => {
    setSaving(true);
    try {
      await applySettingsPatch({
        agent: {
          max_steps: Math.max(1, Number(d.max_steps) || 100),
          compaction: {
            enabled: d.compaction_enabled,
            auto_threshold: Math.min(0.98, Math.max(0.2, (Number(d.threshold) || 85) / 100)),
            keep_recent_tokens: Math.max(1000, Number(d.keep) || 100000),
            summary_max_tokens: Math.max(500, Number(d.summary_max) || 4000),
          },
          shell: { timeout_s: Math.max(5, Number(d.shell_timeout) || 120), max_output_chars: Math.max(2000, Number(d.shell_chars) || 60000) },
        },
      });
      toast('success', 'Agent settings saved');
    } catch { /* handled */ } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <SectionCard title="Context compaction" description="Compaction summarizes the oldest part of the conversation into a handoff note and keeps a recent tail. It changes the message prefix, so the next turn starts a fresh prompt cache — that’s why it runs late (default 85%).">
        <div className="row" style={{ justifyContent: 'space-between', padding: '2px 0 12px' }}>
          <div><div style={{ fontWeight: 550, fontSize: 13 }}>Automatic compaction</div><div className="muted" style={{ fontSize: 12 }}>Trigger when estimated context use crosses the threshold.</div></div>
          <Switch checked={d.compaction_enabled} onChange={(v) => setD({ ...d, compaction_enabled: v })} label="Automatic compaction" />
        </div>
        <div className="grid-3">
          <Field label="Threshold (%)" hint="Share of the model’s context window. DeepSeek V4.1 Flash has 1M tokens — 85% is 850k.">
            <Input type="number" min={20} max={98} value={d.threshold} onChange={(e) => setD({ ...d, threshold: Number(e.target.value) })} data-testid="compaction-threshold" />
          </Field>
          <Field label="Keep recent tokens" hint="The tail kept verbatim after a compaction.">
            <Input type="number" min={1000} step={5000} value={d.keep} onChange={(e) => setD({ ...d, keep: Number(e.target.value) })} />
          </Field>
          <Field label="Summary max tokens" hint="Output budget of the handoff summary.">
            <Input type="number" min={500} step={500} value={d.summary_max} onChange={(e) => setD({ ...d, summary_max: Number(e.target.value) })} />
          </Field>
        </div>
      </SectionCard>

      <SectionCard title="Loop & shell">
        <div className="grid-3">
          <Field label="Max steps per turn" hint="Model calls per user turn before pausing."><Input type="number" min={1} value={d.max_steps} onChange={(e) => setD({ ...d, max_steps: Number(e.target.value) })} /></Field>
          <Field label="Shell timeout (seconds)" hint="Default per command; the model can pass timeout_ms."><Input type="number" min={5} value={d.shell_timeout} onChange={(e) => setD({ ...d, shell_timeout: Number(e.target.value) })} /></Field>
          <Field label="Max shell output (chars)" hint="Head+tail truncation keeps big outputs out of your context."><Input type="number" min={2000} step={5000} value={d.shell_chars} onChange={(e) => setD({ ...d, shell_chars: Number(e.target.value) })} /></Field>
        </div>
        <div className="row" style={{ marginTop: 14 }}>
          <Button variant="primary" icon={Save} loading={saving} onClick={save} data-testid="save-agent-settings">Save agent settings</Button>
        </div>
      </SectionCard>
    </>
  );
}

/* ---------------------------------------------------------------------- web */

function WebSection() {
  const settings = useStore((s) => s.settings)!;
  const toast = useStore((s) => s.toast);
  const w = settings.web;
  const draft = () => ({
    enabled: w.enabled,
    search_backend: w.search_backend,
    searxng_url: w.searxng_url,
    max_results: w.max_results,
    timeout_s: w.timeout_s,
    extract_max_chars: w.extract_max_chars,
    allow_private_urls: w.allow_private_urls,
  });
  const [d, setD] = useState(draft);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setD({
      enabled: w.enabled,
      search_backend: w.search_backend,
      searxng_url: w.searxng_url,
      max_results: w.max_results,
      timeout_s: w.timeout_s,
      extract_max_chars: w.extract_max_chars,
      allow_private_urls: w.allow_private_urls,
    });
  }, [w.enabled, w.search_backend, w.searxng_url, w.max_results, w.timeout_s, w.extract_max_chars, w.allow_private_urls]);

  const save = async () => {
    setSaving(true);
    try {
      await applySettingsPatch({
        web: {
          enabled: d.enabled,
          search_backend: d.search_backend,
          searxng_url: d.searxng_url.trim(),
          max_results: Math.min(20, Math.max(1, Number(d.max_results) || 8)),
          timeout_s: Math.min(120, Math.max(5, Number(d.timeout_s) || 20)),
          extract_max_chars: Math.min(100000, Math.max(1000, Number(d.extract_max_chars) || 15000)),
          allow_private_urls: d.allow_private_urls,
        },
      });
      toast('success', 'Web access settings saved');
    } catch { /* handled */ } finally {
      setSaving(false);
    }
  };

  return (
    <SectionCard
      title="Web access"
      description="Free, keyless web tools for the agent: web_search (DuckDuckGo metasearch through the ddgs package — or your own SearXNG instance) and web_extract (clean page content as markdown). Both are read-only and never ask for approval. Turning this off removes them from new tasks and the prompt rule; existing tasks pick it up after “Reload context” (a call made anyway is refused)."
    >
      <div className="row" style={{ justifyContent: 'space-between', padding: '2px 0 12px' }}>
        <div>
          <div style={{ fontWeight: 550, fontSize: 13 }}>Enable web tools</div>
          <div className="muted" style={{ fontSize: 12 }}>Offer web_search and web_extract to agents with web access allowed.</div>
        </div>
        <Switch testId="web-enabled" checked={d.enabled} onChange={(v) => setD({ ...d, enabled: v })} label="Enable web tools" />
      </div>
      <div className="grid-3">
        <Field label="Search backend" hint="Auto uses ddgs and falls back to SearXNG when an instance URL is set.">
          <Select value={d.search_backend} onChange={(e) => setD({ ...d, search_backend: e.target.value as WebSettings['search_backend'] })} data-testid="web-backend">
            <option value="auto">Auto (ddgs → SearXNG)</option>
            <option value="ddgs">ddgs only (DuckDuckGo, free)</option>
            <option value="searxng">SearXNG only</option>
          </Select>
        </Field>
        <Field label="SearXNG URL" hint="Optional self-hosted instance with the JSON API enabled, e.g. http://localhost:8080.">
          <Input placeholder="http://localhost:8080" value={d.searxng_url} onChange={(e) => setD({ ...d, searxng_url: e.target.value })} className="mono" data-testid="web-searxng-url" />
        </Field>
        <Field label="Results per search" hint="Default for web_search (1–20).">
          <Input type="number" min={1} max={20} value={d.max_results} onChange={(e) => setD({ ...d, max_results: Number(e.target.value) })} data-testid="web-max-results" />
        </Field>
        <Field label="Timeout (seconds)" hint="Cap per search and per page fetch.">
          <Input type="number" min={5} max={120} value={d.timeout_s} onChange={(e) => setD({ ...d, timeout_s: Number(e.target.value) })} data-testid="web-timeout" />
        </Field>
        <Field label="Page budget (chars)" hint="Default per-page budget for web_extract; long pages are truncated head+tail.">
          <Input type="number" min={1000} max={100000} step={1000} value={d.extract_max_chars} onChange={(e) => setD({ ...d, extract_max_chars: Number(e.target.value) })} data-testid="web-extract-chars" />
        </Field>
        <Field label="Local pages" hint="Allow web_extract to fetch localhost/LAN addresses. Cloud metadata endpoints stay blocked. Off by default (SSRF guard).">
          <div className="row" style={{ justifyContent: 'space-between', padding: '4px 0' }}>
            <span className="muted" style={{ fontSize: 12.5 }}>{d.allow_private_urls ? 'allowed' : 'blocked — public URLs only'}</span>
            <Switch testId="web-allow-private" checked={d.allow_private_urls} onChange={(v) => setD({ ...d, allow_private_urls: v })} label="Allow local URLs" />
          </div>
        </Field>
      </div>
      <div className="row" style={{ marginTop: 14 }}>
        <Button variant="primary" icon={Save} loading={saving} onClick={save} data-testid="save-web-settings">Save web settings</Button>
      </div>
    </SectionCard>
  );
}

/* -------------------------------------------------------------------- debug */

function DebugSection() {
  const settings = useStore((s) => s.settings)!;
  const toast = useStore((s) => s.toast);
  const dbg = settings.debug;
  const [d, setD] = useState({
    enabled: dbg.enabled,
    max_entries: dbg.max_entries,
    max_chars: Math.round(dbg.max_chars / 1000),
  });
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setD({ enabled: dbg.enabled, max_entries: dbg.max_entries, max_chars: Math.round(dbg.max_chars / 1000) });
  }, [dbg.enabled, dbg.max_entries, dbg.max_chars]);

  const save = async () => {
    setSaving(true);
    try {
      await applySettingsPatch({
        debug: {
          enabled: d.enabled,
          max_entries: Math.min(500, Math.max(1, Number(d.max_entries) || 30)),
          max_chars: Math.min(5000, Math.max(2, Number(d.max_chars) || 400)) * 1000,
        },
      });
      toast('success', 'Debug settings saved', d.enabled ? 'A Debug tab now appears in every task — captured requests & responses are kept per task.' : 'Request capture disabled.');
    } catch { /* handled */ } finally {
      setSaving(false);
    }
  };

  return (
    <SectionCard
      title="Debug — request & response capture"
      description="When enabled, every model call of a task is recorded: the exact request body sent to the provider (URL, redacted headers, system prompt with all injected context, full message history, tool schemas, reasoning effort) and what came back (raw SSE events, assembled text/reasoning/tool calls, usage/cache numbers or the error). Inspect captures in the task's Debug tab. API keys are never stored (headers are redacted)."
    >
      <div className="row" style={{ justifyContent: 'space-between', padding: '2px 0 12px' }}>
        <div>
          <div style={{ fontWeight: 550, fontSize: 13 }}>Capture model requests</div>
          <div className="muted" style={{ fontSize: 12 }}>Adds a Debug tab to every task. Auxiliary calls (title, compaction, reflection) are captured too.</div>
        </div>
        <Switch testId="debug-enabled" checked={d.enabled} onChange={(v) => setD({ ...d, enabled: v })} label="Capture model requests" />
      </div>
      <div className="grid-3">
        <Field label="Captures kept per task" hint="Older captures are pruned beyond this (1–500).">
          <Input type="number" min={1} max={500} value={d.max_entries} onChange={(e) => setD({ ...d, max_entries: Number(e.target.value) })} data-testid="debug-max-entries" />
        </Field>
        <Field label="Max payload size (KB)" hint="Cap per stored request and per response; larger payloads are truncated with a visible marker (2–5000 KB).">
          <Input type="number" min={2} max={5000} step={50} value={d.max_chars} onChange={(e) => setD({ ...d, max_chars: Number(e.target.value) })} data-testid="debug-max-chars" />
        </Field>
      </div>
      <div className="row" style={{ marginTop: 14 }}>
        <Button variant="primary" icon={Save} loading={saving} onClick={save} data-testid="save-debug-settings">Save debug settings</Button>
      </div>
    </SectionCard>
  );
}

/* ---------------------------------------------------------------- approvals */

function ApprovalsSection() {
  const settings = useStore((s) => s.settings)!;
  const toast = useStore((s) => s.toast);
  const [tool, setTool] = useState('');
  const [prefix, setPrefix] = useState('');

  const rules = settings.approvals.rules;

  const saveRules = async (next: { tool: string; prefix: string | null }[], message = 'Approval rules saved') => {
    try {
      await applySettingsPatch({ approvals: { rules: next } });
      toast('success', message);
    } catch { /* handled */ }
  };

  const add = async () => {
    const t = tool.trim();
    if (!t) return;
    const rule = { tool: t, prefix: prefix.trim() || null };
    if (rules.some((r) => r.tool === rule.tool && (r.prefix || null) === rule.prefix)) {
      toast('info', 'That rule already exists');
      return;
    }
    await saveRules([...rules.map((r) => ({ tool: r.tool, prefix: r.prefix || null })), rule], 'Rule added — those calls will be auto-approved');
    setTool(''); setPrefix('');
  };

  return (
    <>
      <SectionCard title="How approval modes work" description="Set per task from the task header; this page manages the “always allow” rules shared by all tasks.">
        <div className="approval-modes">
          <div className="approval-mode"><Badge tone="amber">Manual</Badge><span>Every shell command, file write and mutating tool asks first. Read-only tools (read_file, skill_view) run freely.</span></div>
          <div className="approval-mode"><Badge tone="accent">Auto</Badge><span>Read-only actions run freely; shell commands, file writes and non-read-only MCP/custom tools ask.</span></div>
          <div className="approval-mode"><Badge tone="red">YOLO</Badge><span>Everything is auto-approved. Questions from ask_user still wait for you.</span></div>
        </div>
      </SectionCard>

      <SectionCard title={`Allow rules (${rules.length})`} description="A rule with only a tool name auto-approves that tool. A shell rule with a prefix auto-approves commands that start with it (exact command text from the “Always allow” button).">
        {rules.length === 0 && <div className="muted" style={{ fontSize: 12.5, padding: '2px 0 10px' }}>No rules yet — every mutating action asks in Manual/Auto mode.</div>}
        <div className="rule-list">
          {rules.map((r, i) => (
            <div key={`${r.tool}:${r.prefix || ''}`} className="rule-row" data-testid="rule-row">
              <span className="mono rule-row__tool">{r.tool}</span>
              {r.prefix ? <span className="mono muted truncate grow" title={r.prefix}>$ {r.prefix}</span> : <span className="muted grow" style={{ fontSize: 12 }}>any call</span>}
              <button className="iconbtn iconbtn--danger" title="Remove rule" onClick={() => saveRules(rules.filter((_, idx) => idx !== i).map((x) => ({ tool: x.tool, prefix: x.prefix || null })), 'Rule removed')}>
                <Trash2 size={13} />
              </button>
            </div>
          ))}
        </div>
        <div className="row" style={{ marginTop: 12 }}>
          <Input placeholder="tool name (e.g. shell, write_file, mcp.github.issue_create)" value={tool} onChange={(e) => setTool(e.target.value)} className="mono" style={{ maxWidth: 280 }} data-testid="rule-tool" />
          <Input placeholder="shell prefix (optional, e.g. npm test)" value={prefix} onChange={(e) => setPrefix(e.target.value)} className="mono grow" />
          <Button variant="secondary" icon={Plus} onClick={add} data-testid="add-rule">Add rule</Button>
        </div>
      </SectionCard>
    </>
  );
}

/* ------------------------------------------------------------------ context */

function ContextSection() {
  const settings = useStore((s) => s.settings)!;
  const openPage = useStore((s) => s.openPage);
  const toast = useStore((s) => s.toast);
  const [stdFiles, setStdFiles] = useState(settings.standards.files.join('\n'));
  const [stdPer, setStdPer] = useState(String(settings.standards.max_chars_per_file));
  const [stdTotal, setStdTotal] = useState(String(settings.standards.max_total_chars));
  const [memLimit, setMemLimit] = useState(String(settings.memory.memory_char_limit));
  const [userLimit, setUserLimit] = useState(String(settings.memory.user_char_limit));
  const [skillItems, setSkillItems] = useState(String(settings.skills.max_index_items));
  const [skillDesc, setSkillDesc] = useState(String(settings.skills.index_desc_limit));
  const [maxWrites, setMaxWrites] = useState(String(settings.learning.max_writes_per_task));
  const [saving, setSaving] = useState<string | null>(null);
  const cx = settings.context;
  const [cxFlags, setCxFlags] = useState<Record<string, boolean>>({
    identity: cx.identity, agent_profile: cx.agent_profile, rules: cx.rules, environment: cx.environment,
    location: cx.location, standards: cx.standards, memory: cx.memory, skills: cx.skills,
  });
  const [cxCustom, setCxCustom] = useState(cx.custom_instructions);
  const [cxQuick, setCxQuick] = useState(cx.quick_chat_prompt);

  const patch = async (key: string, body: Record<string, unknown>, msg: string) => {
    setSaving(key);
    try {
      await applySettingsPatch(body);
      toast('success', msg);
    } catch { /* handled */ } finally {
      setSaving(null);
    }
  };

  const CX_TOGGLES: { key: keyof typeof cxFlags; label: string; hint: string }[] = [
    { key: 'identity', label: 'Identity line', hint: '“You are Salfa, an agentic assistant…” at the top of the prompt.' },
    { key: 'agent_profile', label: 'Agent profile', hint: 'Agent name, description and soul for this task.' },
    { key: 'rules', label: 'Operating rules', hint: 'How to use tools, the CLI bridge, approvals, verification rules.' },
    { key: 'environment', label: 'Environment', hint: 'OS, shell, date/time and git branch.' },
    { key: 'location', label: 'Location', hint: 'Host name, working directory and extra workspace folders.' },
    { key: 'standards', label: 'Project standards', hint: 'AGENTS.md / CLAUDE.md / … from the project tree (still honours the switch below).' },
    { key: 'memory', label: 'Memory snapshot', hint: 'MEMORY.md and USER.md frozen at epoch start (still honours the Memory switch).' },
    { key: 'skills', label: 'Skill index', hint: 'Names + descriptions of skills the agent can load with skill_view.' },
  ];

  return (
    <>
      <SectionCard
        title="Context injection"
        description="Exactly what Salfa puts into a task's system prompt. Each block is stamped once per prompt epoch, so turning a block off and reloading context keeps prefix caching hot. Quick chats ignore all of this and use only the quick-chat prompt below."
        actions={
          <Button
            variant="primary" size="sm" icon={Save} loading={saving === 'ctx'} data-testid="save-context"
            onClick={() => patch('ctx', { context: { ...cxFlags, custom_instructions: cxCustom.trim(), quick_chat_prompt: cxQuick.trim() } }, 'Context injection saved')}
          >
            Save context settings
          </Button>
        }
      >
        <div className="ctx-grid">
          {CX_TOGGLES.map((t) => (
            <label key={t.key} className={cls('ctx-toggle', cxFlags[t.key] && 'is-on')} title={t.hint}>
              <Switch checked={!!cxFlags[t.key]} onChange={(v) => setCxFlags((f) => ({ ...f, [t.key]: v }))} label={t.label} testId={`ctx-toggle-${t.key}`} />
              <span className="ctx-toggle__body">
                <b>{t.label}</b>
                <small>{t.hint}</small>
              </span>
            </label>
          ))}
        </div>
        <div className="grid-2" style={{ marginTop: 12 }}>
          <Field label="Custom instructions" hint="Appended to every task's system prompt as “# Custom instructions” (e.g. coding conventions, tone, do-nots). Empty = none.">
            <Textarea rows={4} value={cxCustom} onChange={(e) => setCxCustom(e.target.value)} placeholder="e.g. Always answer in English. Prefer small commits. Never touch the legacy/ folder." data-testid="ctx-custom" />
          </Field>
          <Field label="Quick-chat system prompt" hint="Quick chats send ONLY this system prompt — no environment, memory, skills, tools or standards.">
            <Textarea rows={4} value={cxQuick} onChange={(e) => setCxQuick(e.target.value)} data-testid="ctx-quick-prompt" />
          </Field>
        </div>
        <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
          Changes apply to new tasks and to existing tasks after “Reload context” (⟳ in the task header).
        </div>
      </SectionCard>

      <SectionCard
        title="Project standards (AGENTS.md and friends)"
        description="Files read from the working directory and its parents when a task starts, plus the global copy. They enter the system prompt once per prompt epoch. Also supports CLAUDE.md, GEMINI.md, .cursorrules and any custom names."
        actions={<Switch checked={settings.standards.enabled} onChange={(v) => patch('std-en', { standards: { enabled: v } }, v ? 'Standards enabled' : 'Standards disabled')} label="Standards enabled" />}
      >
        <div className="grid-3">
          <Field label="File names (one per line)" className="span-2">
            <Textarea className="textarea--mono" rows={3} value={stdFiles} onChange={(e) => setStdFiles(e.target.value)} />
          </Field>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <Field label="Max chars / file"><Input type="number" value={stdPer} onChange={(e) => setStdPer(e.target.value)} /></Field>
            <Field label="Max chars total"><Input type="number" value={stdTotal} onChange={(e) => setStdTotal(e.target.value)} /></Field>
          </div>
        </div>
        <Button
          variant="secondary" icon={Save} loading={saving === 'std'} style={{ marginTop: 12 }}
          onClick={() => patch('std', { standards: { files: stdFiles.split('\n').map((s) => s.trim()).filter(Boolean), max_chars_per_file: Number(stdPer) || 12000, max_total_chars: Number(stdTotal) || 30000 } }, 'Standards saved')}
        >
          Save standards
        </Button>
      </SectionCard>

      <SectionCard title="Memory" description="Two markdown files edited on the Memory page. Budgets are enforced on every add/replace (the agent is told to consolidate when full).">
        <div className="grid-3">
          <Field label="MEMORY.md budget (chars)"><Input type="number" min={200} value={memLimit} onChange={(e) => setMemLimit(e.target.value)} /></Field>
          <Field label="USER.md budget (chars)"><Input type="number" min={200} value={userLimit} onChange={(e) => setUserLimit(e.target.value)} /></Field>
          <Field label="When memory updates apply" hint="next_task keeps the prompt cache intact; new_epoch rebuilds the prompt on the next message.">
            <Select value={settings.memory.refresh} onChange={(e) => patch('mem-refresh', { memory: { refresh: e.target.value } }, 'Memory refresh policy saved')}>
              <option value="next_task">Next task (cache-safe)</option>
              <option value="new_epoch">Immediately (new prompt epoch)</option>
            </Select>
          </Field>
        </div>
        <div className="row" style={{ marginTop: 12, gap: 14 }}>
          <div className="row"><Switch checked={settings.memory.enabled} onChange={(v) => patch('mem-en', { memory: { enabled: v } }, v ? 'Memory enabled' : 'Memory disabled')} label="Memory enabled" /><span style={{ fontSize: 12.5 }}>Memory enabled</span></div>
          <Button variant="secondary" icon={Save} loading={saving === 'mem'} onClick={() => patch('mem', { memory: { memory_char_limit: Number(memLimit) || 2200, user_char_limit: Number(userLimit) || 1375 } }, 'Memory budgets saved')}>Save budgets</Button>
          <Button variant="ghost" onClick={() => openPage('memory')}>Open Memory page →</Button>
        </div>
      </SectionCard>

      <SectionCard title="Skills index" description="Only the index (name + description) is in the prompt. The body loads with skill_view on demand.">
        <div className="grid-3">
          <Field label="Max skills in the index"><Input type="number" min={1} max={200} value={skillItems} onChange={(e) => setSkillItems(e.target.value)} /></Field>
          <Field label="Description limit (chars)"><Input type="number" min={40} max={400} value={skillDesc} onChange={(e) => setSkillDesc(e.target.value)} /></Field>
          <div className="row" style={{ paddingTop: 20 }}><Switch checked={settings.skills.enabled} onChange={(v) => patch('sk-en', { skills: { enabled: v } }, v ? 'Skills enabled' : 'Skills disabled')} label="Skills enabled" /><span style={{ fontSize: 12.5 }}>Skills enabled</span></div>
        </div>
        <Button variant="secondary" icon={Save} loading={saving === 'sk'} style={{ marginTop: 12 }} onClick={() => patch('sk', { skills: { max_index_items: Number(skillItems) || 40, index_desc_limit: Number(skillDesc) || 160 } }, 'Skill index saved')}>Save skill index</Button>
      </SectionCard>

      <SectionCard title="Learning (reflection)" description="After runs, a reflection pass reviews the transcript with an auxiliary model and proposes memory edits and skills. Auto applies them; Suggest keeps proposals pending for your review; Off disables automatic reflection.">
        <div className="grid-3">
          <Field label="Mode">
            <Segmented<typeof settings.learning.mode> size="md" value={settings.learning.mode} onChange={(v) => patch('learn-mode', { learning: { mode: v } }, `Learning mode: ${v}`)} options={[{ value: 'auto', label: 'Auto' }, { value: 'suggest', label: 'Suggest' }, { value: 'off', label: 'Off' }]} />
          </Field>
          <Field label="When to reflect">
            <Select value={settings.learning.trigger} onChange={(e) => patch('learn-trigger', { learning: { trigger: e.target.value } }, 'Learning trigger saved')}>
              <option value="turn_end">After each run finishes</option>
              <option value="task_end">Only when the task goes idle (same as after a run)</option>
              <option value="manual">Only when I ask (“Learn from this task”)</option>
            </Select>
          </Field>
          <Field label="Max auto-writes per task" hint="Further proposals wait as pending suggestions.">
            <div className="row"><Input type="number" min={0} max={50} value={maxWrites} onChange={(e) => setMaxWrites(e.target.value)} /><Button variant="secondary" icon={Save} onClick={() => patch('learn-max', { learning: { max_writes_per_task: Number(maxWrites) || 8 } }, 'Learning cap saved')}>Save</Button></div>
          </Field>
        </div>
        <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>Reflection model: configure it under <button className="linklike" onClick={() => {/* stays in settings */}}>Models & auxiliary → Reflection</button>. Manual triggers always work (task header ✨ or `salfa learn`).</div>
      </SectionCard>
    </>
  );
}

/* ---------------------------------------------------------------- appearance */

function AppearanceSection() {
  const settings = useStore((s) => s.settings)!;
  const toast = useStore((s) => s.toast);
  const ui = settings.ui;
  const patch = async (next: Record<string, unknown>) => {
    try {
      await applySettingsPatch({ ui: next });
    } catch {
      toast('error', 'Could not update appearance');
    }
  };
  const toggleItem = (id: string) => {
    const cur = ui.status_bar || [];
    const next = cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id];
    void patch({ status_bar: next });
  };
  return (
    <>
      <SectionCard
        title="Chat transcript"
        description="How much of the agent's working process the Chat tab shows. Your messages, final answers, approvals, questions and error cards are always visible — each turn collapses its intermediate work into one collapsible thinking section between your question and the answer."
      >
        <Field
          label="Detail level"
          hint="Everything: the thinking section holds every round with its reasoning, intermediate text and its tool cards (expand it to inspect calls and output). Answers + thinking: the thinking section holds only the reasoning of all rounds, tool cards are summarised as a tool-name line. Answers only: hides the thinking section entirely — just the conversation and final answers."
        >
          <Segmented
            size="md"
            value={ui.chat_detail || 'everything'}
            onChange={(v) => patch({ chat_detail: v })}
            options={[
              { value: 'everything', label: 'Everything', testId: 'chat-detail-everything' },
              { value: 'thinking', label: 'Answers + thinking', testId: 'chat-detail-thinking' },
              { value: 'answer', label: 'Answers only', testId: 'chat-detail-answer' },
            ]}
          />
        </Field>
        <div className="muted" style={{ fontSize: 12, marginTop: 10 }} data-testid="chat-detail-current">
          Current: <b>{ui.chat_detail === 'answer' ? 'Answers only' : ui.chat_detail === 'thinking' ? 'Answers + thinking' : 'Everything'}</b> — applies immediately to all open chats.
        </div>
      </SectionCard>
      <SectionCard title="Theme">
        <div className="grid-3">
          <Field label="Mode">
            <Segmented size="md" value={ui.theme} onChange={(v) => patch({ theme: v })} options={[{ value: 'dark', label: 'Dark' }, { value: 'light', label: 'Light' }]} />
          </Field>
          <Field label="Density">
            <Segmented size="md" value={ui.density} onChange={(v) => patch({ density: v })} options={[{ value: 'comfortable', label: 'Comfortable' }, { value: 'compact', label: 'Compact' }]} />
          </Field>
        </div>
        <div className="field" style={{ marginTop: 14 }}>
          <span className="field__label">Accent colour</span>
          <div className="accent-row">
            {ACCENTS.map((a) => (
              <button
                key={a.id} className={cls('accent-swatch', ui.accent === a.id && 'is-on')} onClick={() => patch({ accent: a.id })}
                title={a.label} aria-label={a.label} data-testid={`accent-${a.id}`}
              >
                <span className="accent-swatch__dot" style={{ background: a.color }} />
                <span>{a.label}</span>
                {ui.accent === a.id && <Check size={13} />}
              </button>
            ))}
          </div>
        </div>
      </SectionCard>
      <SectionCard title="Status bar" description="Pick the segments shown along the bottom. Token totals, cache hit rate, cold/hot cache state, context meter, cost and latency are per task.">
        <div className="status-items">
          {STATUS_ITEMS.map((it) => {
            const on = (ui.status_bar || []).includes(it.id);
            return (
              <button key={it.id} className={cls('status-item', on && 'is-on')} onClick={() => toggleItem(it.id)} data-testid={`status-item-${it.id}`}>
                <span className={cls('status-item__check', on && 'is-on')}>{on && <Check size={11} />}</span>
                {it.label}
              </button>
            );
          })}
        </div>
        <div className="muted" style={{ fontSize: 12, marginTop: 12, lineHeight: 1.55 }} data-testid="status-cost-help">
          <b>Session cost</b> is provider-reported when the API returns the cost of each request (GitHub Copilot&apos;s copilot_usage.total_nano_aiu, gateways with usage.cost / total_cost); otherwise it is estimated from the model&apos;s pricing in Settings → Providers, or from the provider&apos;s model catalog (models.dev: CommandCode pricing and Copilot fallback, refreshed daily). “—” means the cost is unknown.
        </div>
      </SectionCard>
    </>
  );
}

/* ------------------------------------------------------------------- backend */

function BackendSection() {
  const settings = useStore((s) => s.settings)!;
  const meta = useStore((s) => s.meta);
  const conn = useStore((s) => s.conn);
  const wsOpen = useStore((s) => s.wsOpen);
  const toast = useStore((s) => s.toast);
  const disconnect = useStore((s) => s.disconnect);
  const [host, setHost] = useState(settings.server.host);
  const [port, setPort] = useState(String(settings.server.port));
  const [saving, setSaving] = useState(false);

  const save = async () => {
    setSaving(true);
    try {
      await applySettingsPatch({ server: { host: host.trim() || '127.0.0.1', port: Number(port) || 8788 } });
      toast('success', 'Backend bind saved', 'Restart `salfa serve` for a new host/port to take effect.');
    } catch { /* handled */ } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <SectionCard title="Backend bind address" description="Where `salfa serve` listens when no --host/--port flags are passed. Keep 127.0.0.1 for local-only use; use 0.0.0.0 to reach the backend from another machine (clients must sign in with the token).">
        <div className="grid-3">
          <Field label="Host"><Input className="mono" value={host} onChange={(e) => setHost(e.target.value)} data-testid="server-host" /></Field>
          <Field label="Port"><Input className="mono" type="number" value={port} onChange={(e) => setPort(e.target.value)} data-testid="server-port" /></Field>
          <div style={{ display: 'flex', alignItems: 'flex-end' }}><Button variant="primary" icon={Save} loading={saving} onClick={save} data-testid="save-backend">Save</Button></div>
        </div>
      </SectionCard>
      <SectionCard title="This connection">
        <div className="kv-grid">
          <div className="kv"><span>Status</span><b className={conn === 'connected' && wsOpen ? 'tone-green' : 'tone-amber'}>{conn === 'connected' ? (wsOpen ? 'Connected · live' : 'Connected · reconnecting') : conn}</b></div>
          <div className="kv"><span>Backend URL</span><b className="mono">{settings.home || '—'}</b></div>
          <div className="kv"><span>Salfa home</span><b className="mono">{meta?.home || '—'}</b></div>
          <div className="kv"><span>Platform (backend)</span><b>{meta?.platform || '—'}</b></div>
          <div className="kv"><span>Token file</span><b className="mono">{(meta?.home || '~/.salfa') + '/token'}</b></div>
        </div>
        <div className="row" style={{ marginTop: 14 }}>
          <Button variant="secondary" icon={Unplug} onClick={disconnect} data-testid="disconnect-backend">Disconnect / connect to another backend</Button>
          <span className="muted" style={{ fontSize: 12 }}>Use the token shown by `salfa serve` (also stored in ~/.salfa/token) to connect from another browser or host.</span>
        </div>
      </SectionCard>
    </>
  );
}


/* ---------------------------------------------------------------------- update */

const UPDATE_REASON: Record<string, string> = {
  up_to_date: 'Up to date',
  update_available: 'Update available',
  dirty: 'Local changes — commit or stash them first',
  diverged: 'Branch diverged — fast-forward is not possible',
  ahead: 'Local commits not pushed yet',
  fetch_failed: 'Could not reach the remote',
  no_remote: 'No such git remote',
  no_repo: 'Not a git checkout',
  no_branch: 'Remote branch not found',
};

function UpdateSection() {
  const settings = useStore((s) => s.settings)!;
  const toast = useStore((s) => s.toast);
  const up = settings.update;
  // editable settings draft
  const [enabled, setEnabled] = useState(up.enabled);
  const [remote, setRemote] = useState(up.remote);
  const [branch, setBranch] = useState(up.branch);
  const [autoRestart, setAutoRestart] = useState(up.restart);
  const [installCmd, setInstallCmd] = useState(up.install_command);
  const [buildCmd, setBuildCmd] = useState(up.build_command);
  const [saving, setSaving] = useState(false);
  // update state
  const [status, setStatus] = useState<UpdateStatus | null>(null);
  const [checking, setChecking] = useState(false);
  const [checkError, setCheckError] = useState('');
  const [applying, setApplying] = useState(false);
  const [applyRes, setApplyRes] = useState<UpdateApplyResult | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [restartMsg, setRestartMsg] = useState('');

  const loadLocal = useCallback(async () => {
    try {
      const st = await api.updateStatus(false);
      setStatus(st);
      setCheckError('');
    } catch (err) {
      setCheckError((err as Error).message);
    }
  }, []);

  useEffect(() => {
    void loadLocal();
  }, [loadLocal]);

  const check = async () => {
    setChecking(true);
    setCheckError('');
    setApplyRes(null);
    try {
      const st = await api.updateStatus(true);
      setStatus(st);
      if (st.reason === 'up_to_date') toast('success', 'Salfa is up to date', `${st.branch} @ ${st.sha}`);
      else if (st.reason === 'update_available') toast('info', `${st.behind} new commit${st.behind === 1 ? '' : 's'} available`);
    } catch (err) {
      setCheckError((err as Error).message);
    } finally {
      setChecking(false);
    }
  };

  const waitForRestart = async () => {
    const started = Date.now();
    for (let i = 0; i < 90; i++) {
      await new Promise((r) => window.setTimeout(r, 1000));
      try {
        const h = await api.health();
        if (h.ok) {
          setRestartMsg('Backend is back — reloading…');
          window.setTimeout(() => window.location.reload(), 700);
          return;
        }
      } catch { /* still restarting */ }
      if (Date.now() - started > 60_000) break;
    }
    setRestartMsg('The backend did not come back within 60 s — check the terminal running `salfa serve` (restart log: ~/.salfa/logs/restart.log).');
  };

  const apply = async () => {
    setConfirming(false);
    setApplying(true);
    setApplyRes(null);
    setRestartMsg('');
    try {
      const res = await api.updateApply(true);
      setApplyRes(res);
      setStatus(res.status);
      if (!res.ok) {
        toast('error', 'Update failed', res.error || 'See the step log below.');
      } else {
        toast('success', 'Update applied', res.restarting ? 'Restarting the backend…' : 'New code is live.');
        if (res.restarting) {
          setRestartMsg('Backend is restarting — waiting for it to come back…');
          void waitForRestart();
        }
      }
    } catch (err) {
      const msg = (err as Error).message;
      setApplyRes({ ok: false, error: msg, before: '', after: '', steps: [], status: status as UpdateStatus, restarting: false });
      toast('error', 'Update request failed', msg);
    } finally {
      setApplying(false);
    }
  };

  const save = async () => {
    setSaving(true);
    try {
      await applySettingsPatch({
        update: {
          enabled, remote: remote.trim() || 'origin', branch: branch.trim(), restart: autoRestart,
          install_command: installCmd.trim(), build_command: buildCmd.trim(),
        },
      });
      toast('success', 'Update settings saved');
      await loadLocal();
    } catch { /* toast handled */ } finally {
      setSaving(false);
    }
  };

  const reason = status?.reason || '';
  const canUpdate = !!status?.can_update && enabled && !applying;
  const ahead = status?.ahead || 0;

  return (
    <>
      <SectionCard
        title="Update Salfa"
        description="Pull new commits from this checkout’s git remote, reinstall the Python package, rebuild the web UI and restart the backend. The frontend waits for the server to come back and reloads itself."
        actions={<Button size="sm" variant="secondary" icon={RefreshCw} loading={checking} onClick={check} data-testid="update-check">Check for updates</Button>}
      >
        {checkError && <InlineError>{checkError}</InlineError>}
        {!status && !checkError && <div className="muted" style={{ fontSize: 12.5 }}><Loader2 size={13} className="spin" /> Reading checkout…</div>}
        {status && (
          <>
            {!status.available ? (
              <div className="inline-warn">
                {status.error || 'Salfa is not running from a git checkout — self-update is unavailable. Set the checkout path below if it lives elsewhere.'}
              </div>
            ) : (
              <>
                <div className="update-status" data-testid="update-status" data-reason={reason}>
                  <div className="update-status__main">
                    <Badge tone={reason === 'up_to_date' ? 'green' : reason === 'update_available' ? 'accent' : reason === 'fetch_failed' || reason === 'no_remote' || reason === 'no_repo' || reason === 'no_branch' ? 'red' : 'amber'}>
                      {UPDATE_REASON[reason] || reason || 'unknown'}
                    </Badge>
                    <span className="badge badge--mono"><GitCommitHorizontal size={11} />{status.sha || '—'}</span>
                    <Badge><GitBranch size={11} />{status.branch || status.current_branch || '—'}</Badge>
                    {status.behind > 0 && <Badge tone="accent">{status.behind} behind</Badge>}
                    {ahead > 0 && <Badge tone="amber">{ahead} ahead</Badge>}
                    {status.dirty && <Badge tone="amber">{status.dirty_count} changed file{status.dirty_count === 1 ? '' : 's'}</Badge>}
                  </div>
                  <div className="update-status__repo mono" title={status.repo}>{status.repo || '—'}{status.upstream ? `  →  ${status.upstream}` : ''}</div>
                  {status.error && reason !== 'up_to_date' && reason !== 'update_available' && <div style={{ marginTop: 8 }}><InlineError>{status.error}</InlineError></div>}
                  {status.dirty_files.length > 0 && (
                    <div className="update-status__dirty mono">
                      {status.dirty_files.slice(0, 6).map((f) => <span key={f}>{f}</span>)}
                      {status.dirty_count > 6 && <span>+{status.dirty_count - 6} more</span>}
                    </div>
                  )}
                  <div className="muted" style={{ fontSize: 11.5, marginTop: 6 }}>
                    {status.last_update_at ? `Last update: ${dateTime(status.last_update_at)} · ` : ''}
                    {status.checked_at ? `Checked ${relativeTime(status.checked_at)}` : 'Not checked against the remote yet — press “Check for updates”.'}
                  </div>
                </div>

                {status.commits.length > 0 && (
                  <div className="update-commits" data-testid="update-commits">
                    <div className="update-commits__label">New commits on {status.upstream}</div>
                    {status.commits.slice(0, 12).map((c) => (
                      <div key={c.sha} className="update-commit">
                        <span className="mono update-commit__sha">{c.short}</span>
                        <span className="truncate grow">{c.subject}</span>
                        <span className="muted update-commit__meta">{c.author} · {relativeTime(Date.parse(c.date) / 1000)}</span>
                      </div>
                    ))}
                    {status.commits.length > 12 && <div className="muted" style={{ fontSize: 11.5 }}>+{status.commits.length - 12} more</div>}
                  </div>
                )}

                <div className="row" style={{ marginTop: 12, gap: 8, flexWrap: 'wrap' }}>
                  <Button
                    variant="primary" icon={RefreshCw} disabled={!canUpdate} loading={applying}
                    onClick={() => setConfirming(true)} data-testid="update-apply"
                    title={!enabled ? 'Self-update is disabled below' : !status.can_update ? UPDATE_REASON[reason] || 'No update to apply' : ''}
                  >
                    {applying ? 'Updating…' : status.auto_restart === false ? 'Update now' : 'Update & restart'}
                  </Button>
                  {reason === 'up_to_date' && <span className="muted" style={{ fontSize: 12 }}>Already on the newest commit.</span>}
                  {reason === 'dirty' && <span className="muted" style={{ fontSize: 12 }}>Commit or stash the listed files, then check again.</span>}
                  {reason === 'diverged' && <span className="muted" style={{ fontSize: 12 }}>The local branch has commits the remote doesn’t; update manually with git.</span>}
                  {!status.last_update_at && reason === 'up_to_date' && status.checked_at !== undefined && <span className="muted" style={{ fontSize: 12 }} />}
                </div>
              </>
            )}
          </>
        )}

        {restartMsg && <div className="inline-ok" style={{ marginTop: 10 }} data-testid="update-restart-msg"><Loader2 size={13} className="spin" /><span>{restartMsg}</span></div>}

        {applyRes && (
          <div className="update-result" data-testid="update-result">
            {applyRes.ok ? (
              <div className="inline-ok"><CheckCircle2 size={14} /><span>Updated {applyRes.before || '—'} → {applyRes.after || '—'}{applyRes.restarting ? ' · restarting the backend' : ''}.</span></div>
            ) : (
              <div className="inline-error"><XCircle size={14} /><span>{applyRes.error || 'Update failed.'}{applyRes.after && applyRes.after !== applyRes.before ? ` (code is at ${applyRes.after}; finish the steps manually if needed)` : ''}</span></div>
            )}
            {applyRes.steps.length > 0 && (
              <div className="update-steps">
                {applyRes.steps.map((s, i) => (
                  <details key={i} className={cls('update-step', s.ok ? 'is-ok' : 'is-fail')} open={!s.ok}>
                    <summary>
                      {s.ok ? <CheckCircle2 size={13} /> : <XCircle size={13} />}
                      <span className="grow">{s.name}</span>
                      <span className="muted">{s.ok ? 'ok' : 'failed'}</span>
                    </summary>
                    {s.output && <pre className="update-step__out">{s.output}</pre>}
                  </details>
                ))}
              </div>
            )}
          </div>
        )}
      </SectionCard>

      <SectionCard title="Update settings" description="Defaults work for the standard layout (backend/ + frontend/ + a git checkout, remote origin). Override the commands if your setup differs.">
        <div className="grid-2">
          <Field label="Git remote"><Input className="mono" value={remote} onChange={(e) => setRemote(e.target.value)} data-testid="update-remote" /></Field>
          <Field label="Branch" hint="Empty = the currently checked-out branch."><Input className="mono" value={branch} onChange={(e) => setBranch(e.target.value)} placeholder="(current branch)" data-testid="update-branch" /></Field>
        </div>
        <div className="grid-2" style={{ marginTop: 10 }}>
          <div className="row" style={{ gap: 10 }}>
            <Switch checked={enabled} onChange={setEnabled} label="Self-update enabled" />
            <span style={{ fontSize: 12.5 }}>Self-update enabled</span>
          </div>
          <div className="row" style={{ gap: 10 }}>
            <Switch checked={autoRestart} onChange={setAutoRestart} label="Restart after update" />
            <span style={{ fontSize: 12.5 }}>Restart the backend after a successful update</span>
          </div>
        </div>
        <details className="advanced" style={{ marginTop: 12 }}>
          <summary><ChevronDown size={14} /> Advanced: custom commands</summary>
          <div className="grid-2" style={{ marginTop: 10 }}>
            <Field label="Install command" hint="Runs in the checkout root after git pull. Empty = auto (pip/uv editable install of backend/)."><Input className="mono" value={installCmd} onChange={(e) => setInstallCmd(e.target.value)} placeholder="(auto: pip install -e backend)" data-testid="update-install-cmd" /></Field>
            <Field label="UI build command" hint="Runs in frontend/. Empty = auto (npm install && npm run build)."><Input className="mono" value={buildCmd} onChange={(e) => setBuildCmd(e.target.value)} placeholder="(auto: npm install && npm run build)" data-testid="update-build-cmd" /></Field>
          </div>
        </details>
        <div className="row" style={{ marginTop: 12 }}>
          <Button variant="primary" icon={Save} loading={saving} onClick={save} data-testid="save-update-settings">Save update settings</Button>
          <span className="muted" style={{ fontSize: 12 }}>Stored in {(settings.home || '~/.salfa')}/config.yaml (section “update”).</span>
        </div>
      </SectionCard>

      <Modal
        open={confirming} onClose={() => setConfirming(false)} width={520}
        title="Update Salfa & restart?"
        subtitle={status ? `${status.upstream || status.branch}: ${status.behind} new commit${status.behind === 1 ? '' : 's'} (${status.sha} → ${status.remote_sha || '…'})` : ''}
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirming(false)}>Cancel</Button>
            <Button variant="primary" icon={RefreshCw} onClick={apply} data-testid="update-confirm">Update now</Button>
          </>
        }
      >
        <div className="update-confirm">
          <div><b>1.</b> <span className="mono">git merge --ff-only</span> to the remote branch (no merge commits; refuses a dirty tree).</div>
          <div><b>2.</b> Reinstall the Python package ({up.install_command ? <span className="mono">{up.install_command}</span> : 'pip/uv editable install of backend/'}).</div>
          <div><b>3.</b> Rebuild the web UI ({up.build_command ? <span className="mono">{up.build_command}</span> : 'npm install && npm run build in frontend/'}).</div>
          <div><b>4.</b> {up.restart ? 'Restart the backend automatically — this page reloads when it is back.' : 'No automatic restart — restart `salfa serve` yourself afterwards.'}</div>
          <div className="muted" style={{ fontSize: 12 }}>Tasks that are running right now will be interrupted and can be continued from their chat after the reload.</div>
        </div>
      </Modal>
    </>
  );
}

/* --------------------------------------------------------------------- about */

function AboutSection() {
  const meta = useStore((s) => s.meta);
  const settings = useStore((s) => s.settings);
  return (
    <>
      <SectionCard title={`Salfa ${meta?.version || ''}`} description="A fast, cache-first agent framework: a tiny fixed tool schema, append-only prompts frozen per epoch, and a backend that keeps streaming in parallel tasks while you move around the GUI.">
        <div className="kv-grid">
          <div className="kv"><span>Salfa home</span><b className="mono">{meta?.home}</b></div>
          <div className="kv"><span>Backend platform</span><b>{meta?.platform}</b></div>
          <div className="kv"><span>Built-in tools</span><b>{meta?.builtin_tools?.length || 0}</b></div>
          <div className="kv"><span>Providers configured</span><b>{Object.keys(settings?.providers || {}).length}</b></div>
        </div>
      </SectionCard>
      <SectionCard title="What makes it fast" description="Design choices you can see in every task">
        <ul className="about-list">
          <li><b>Frozen prompt epochs.</b> System prompt + tool schemas are built once and reused byte-for-byte. Memory, skills and AGENTS.md enter as a snapshot, so a 99% cache hit rate is the steady state.</li>
          <li><b>Append-only history.</b> Steering messages and tool results are appended at the tail. Compaction is late and explicit — it starts a new epoch only when needed.</li>
          <li><b>Reasoning-aware DeepSeek support.</b> Thinking mode, <span className="mono">reasoning_content</span> echo on tool turns, cache hit/miss usage fields, effort control.</li>
          <li><b>Token-cheap tools.</b> Seven small function schemas; MCP servers and custom tools are reached through the <span className="mono">salfa</span> CLI bridge instead of bloating the prompt.</li>
          <li><b>Parallel tasks.</b> Each task runs its own worker in the backend; close the GUI and the work continues.</li>
        </ul>
      </SectionCard>
    </>
  );
}

/* ------------------------------------------------------------------ wrapper */

export function SettingsPage({ section }: { section?: string }) {
  const [sec, setSec] = useState(section && SECTIONS.some((s) => s.id === section) ? section : 'general');
  useEffect(() => {
    if (section && SECTIONS.some((s) => s.id === section)) setSec(section);
  }, [section]);
  const current = useMemo(() => SECTIONS.find((s) => s.id === sec) || SECTIONS[0], [sec]);
  return (
    <div className="settings" data-testid="settings-page">
      <PageHeader icon={current.icon} title="Settings" subtitle="Everything about Salfa lives here — providers and models, the agent loop, compaction, approvals, context standards, learning and appearance." />
      <div className="settings__layout">
        <nav className="settings__nav">
          {SECTIONS.map((s) => (
            <button key={s.id} className={cls('settings__navitem', sec === s.id && 'is-active')} onClick={() => setSec(s.id)} data-testid={`settings-nav-${s.id}`}>
              <s.icon size={15} />
              <span><b>{s.label}</b><small>{s.desc}</small></span>
            </button>
          ))}
        </nav>
        <div className="settings__content scroll-y" data-testid={`settings-section-${sec}`}>
          {sec === 'general' && <GeneralSection />}
          {sec === 'providers' && <ProvidersSettings />}
          {sec === 'models' && <ModelsSection />}
          {sec === 'agent' && <><AgentSection /><WebSection /><DebugSection /></>}
          {sec === 'approvals' && <ApprovalsSection />}
          {sec === 'context' && <ContextSection />}
          {sec === 'appearance' && <AppearanceSection />}
          {sec === 'backend' && <BackendSection />}
          {sec === 'update' && <UpdateSection />}
          {sec === 'about' && <AboutSection />}
        </div>
      </div>
    </div>
  );
}

export default SettingsPage;
