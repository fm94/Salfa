/* Settings page: sectioned sub-navigation with focused forms for every part of Salfa. */

import { useEffect, useMemo, useState } from 'react';
import {
  BarChart3, Bot, Brain, Check, Cpu, Download, Eye, GitFork, Info, KeyRound, Mic, Palette, Pencil, Plus, RefreshCw, Save, Server, ShieldCheck, SlidersHorizontal, Trash2,
} from 'lucide-react';
import { api } from '../lib/api';
import { cls } from '../lib/format';
import { applySettingsPatch } from '../lib/settings';
import { useStore } from '../lib/store';
import { serverUrl, type ServerProfile } from '../lib/servers';
import { STATUS_ITEMS } from '../components/StatusBar';
import { Badge, Button, Field, InlineError, Input, Modal, PageHeader, SectionCard, Segmented, Select, Switch, Textarea } from '../components/ui';
import { ProvidersSettings } from './settings/ProvidersSettings';
import { StatsSection } from './settings/StatsSection';
import { UpdateSection } from './settings/UpdateSection';
import type { ApprovalMode, AuxTask, SendMode, STTStatus, WebSettings } from '../lib/types';

const SECTIONS: { id: string; label: string; icon: typeof Info; desc: string }[] = [
  { id: 'general', label: 'General', icon: SlidersHorizontal, desc: 'Defaults for new tasks' },
  { id: 'stats', label: 'Statistics', icon: BarChart3, desc: 'Tokens, cost, cache, tasks' },
  { id: 'providers', label: 'Providers', icon: KeyRound, desc: 'Endpoints, keys, models' },
  { id: 'models', label: 'Models & auxiliary', icon: Cpu, desc: 'Default model + per-purpose routing' },
  { id: 'agent', label: 'Agent & compaction', icon: Bot, desc: 'Loop, shell, compaction, web access' },
  { id: 'dictation', label: 'Dictation', icon: Mic, desc: 'Local speech-to-text model and composer microphone' },
  { id: 'subagents', label: 'Subagents', icon: GitFork, desc: 'Delegation and parallel limits' },
  { id: 'approvals', label: 'Approvals', icon: ShieldCheck, desc: 'Modes and allow rules' },
  { id: 'context', label: 'Context & learning', icon: Brain, desc: 'Standards, memory, skills, reflection' },
  { id: 'appearance', label: 'Appearance', icon: Palette, desc: 'Theme, accent, status bar' },
  { id: 'backend', label: 'Backend', icon: Server, desc: 'Backends and connections' },
  { id: 'update', label: 'Update', icon: RefreshCw, desc: 'Check and install the latest version' },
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

const AUX_ROWS: { purpose: 'title' | 'compaction' | 'reflection' | 'vision'; label: string; icon: typeof Info; desc: string }[] = [
  { purpose: 'title', label: 'Title generation', icon: Info, desc: 'Names a new task from its first message. Runs once per task.' },
  { purpose: 'compaction', label: 'Context compaction', icon: Info, desc: 'Summarizes earlier messages into a handoff note when the context fills.' },
  { purpose: 'reflection', label: 'Reflection (learning)', icon: Brain, desc: 'Reviews a finished turn and proposes memory updates and new skills.' },
  { purpose: 'vision', label: 'Vision (image analysis)', icon: Eye, desc: 'Analyzes screenshots and images passed to the vision_analyze tool.' },
];

function AuxRow({ purpose, label, desc, icon: Icon }: { purpose: 'title' | 'compaction' | 'reflection' | 'vision'; label: string; desc: string; icon: typeof Info }) {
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
    <SectionCard
      title="Auxiliary model routing"
      description="Like Hermes: each background job can use its own provider and model, or follow the task’s model. Leave on “Same as the task’s model” to keep one key and one billing line."
    >
      <div className="aux-list">
        {AUX_ROWS.map((r) => <AuxRow key={r.purpose} {...r} />)}
      </div>
    </SectionCard>
  );
}

/* ----------------------------------------------------------- subagents */

function SubagentsSection() {
  const settings = useStore((s) => s.settings)!;
  const toast = useStore((s) => s.toast);
  const [enabled, setEnabled] = useState(settings.subagents.enabled);
  const [maxParallel, setMaxParallel] = useState(String(settings.subagents.max_parallel));
  const [saving, setSaving] = useState(false);

  const save = async () => {
    const n = Math.max(1, Math.min(10, Math.round(Number(maxParallel) || 3)));
    setMaxParallel(String(n));
    setSaving(true);
    try {
      await applySettingsPatch({ subagents: { enabled, max_parallel: n } });
      toast('success', 'Subagent settings saved');
    } catch { /* toast handled */ } finally {
      setSaving(false);
    }
  };

  return (
    <SectionCard
      title="Subagents"
      description="The main agent can delegate a self-contained side task to a subagent. Each subagent starts with a fresh conversation (no parent chat history), works with the same agent profile, workspace and approval rules, and returns only its final result — cheaper than re-injecting the whole context, and several can run in parallel. Tasks can still turn subagents off individually when you create them."
    >
      <div className="row" style={{ justifyContent: 'space-between', padding: '2px 0 12px' }}>
        <div>
          <div style={{ fontWeight: 550, fontSize: 13 }}>Enable subagents</div>
          <div className="muted" style={{ fontSize: 12 }}>Offer the <code>subagent</code> tool to new and existing tasks (unless a task was created with subagents unchecked).</div>
        </div>
        <Switch checked={enabled} onChange={setEnabled} label="Enable subagents" testId="subagents-enabled" />
      </div>
      <div className="grid-2">
        <Field label="Max parallel subagents" hint="How many subagents a task can run in the same step. Allowed range 1–10; default 3. Extra calls over the limit return an error.">
          <Input
            type="number" min={1} max={10} value={maxParallel}
            onChange={(e) => setMaxParallel(e.target.value)}
            data-testid="subagents-max"
          />
        </Field>
      </div>
      <div className="row" style={{ marginTop: 14 }}>
        <Button variant="primary" icon={Save} loading={saving} onClick={save} data-testid="save-subagents">Save subagent settings</Button>
      </div>
    </SectionCard>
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

function webDraft(w: WebSettings) {
  return {
    enabled: w.enabled,
    search_backend: w.search_backend,
    searxng_url: w.searxng_url,
    max_results: w.max_results,
    timeout_s: w.timeout_s,
    extract_max_chars: w.extract_max_chars,
    allow_private_urls: w.allow_private_urls,
  };
}

function WebSection() {
  const settings = useStore((s) => s.settings)!;
  const toast = useStore((s) => s.toast);
  const w = settings.web;
  const [d, setD] = useState(() => webDraft(w));
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setD(webDraft(w));
  }, [w]);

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
      description="Free, keyless web tools for the agent: web_search (DuckDuckGo metasearch through the ddgs package — or your own SearXNG instance) and web_extract (clean page content as markdown). Both are read-only and never ask for approval. Turning this off removes them from new tasks and the prompt rule; existing tasks keep their frozen tool list until their prompt epoch is rebuilt (a call made anyway is refused)."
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

/* ---------------------------------------------------------------- dictation */

function DictationSection() {
  const settings = useStore((s) => s.settings)!;
  const toast = useStore((s) => s.toast);
  // Older remote backends / not-yet-restarted servers do not send `stt`; never dereference it
  // blindly (the Settings page must still open and explain how to enable dictation).
  const supported = settings.stt != null;
  const enabled = settings.stt?.enabled === true;
  const [status, setStatus] = useState<STTStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [starting, setStarting] = useState(false);

  useEffect(() => {
    if (!supported) {
      setStatus(null);
      return;
    }
    let alive = true;
    const load = async () => {
      try {
        const next = await api.sttStatus();
        if (alive) setStatus(next);
      } catch { /* keep the last status while the backend is unreachable */ }
    };
    void load();
    const id = window.setInterval(load, status?.downloading ? 500 : 1500);
    return () => { alive = false; window.clearInterval(id); };
  }, [supported, enabled, status?.downloading]);

  const toggle = async (value: boolean) => {
    if (!supported) return;
    setBusy(true);
    try {
      await applySettingsPatch({ stt: { enabled: value } });
      toast(
        'success',
        value ? 'Dictation enabled' : 'Dictation disabled',
        value ? 'The mic button is back next to Send; click it to start and stop dictation.'
          : 'The mic button is hidden and the local speech worker/model memory is released.',
      );
      try { setStatus(await api.sttStatus()); } catch { /* ignore */ }
    } catch {
      toast('error', 'Could not update dictation');
    } finally {
      setBusy(false);
    }
  };

  const install = async () => {
    if (!supported || !enabled) return;
    setStarting(true);
    try {
      const next = await api.sttInstall();
      setStatus(next);
      toast('success', 'Downloading speech model', 'TinyASR English (~37 MB) downloads in the background and is verified by SHA-256.');
    } catch (err) {
      toast('error', 'Could not start the download', (err as Error).message);
    } finally {
      setStarting(false);
    }
  };

  const pct = status && status.total > 0 ? Math.min(100, Math.round((100 * status.bytes) / status.total)) : 0;
  let statusText: string;
  if (!supported) statusText = 'Dictation settings are not available from the connected backend yet. Restart Salfa (the backend server) to load local dictation, then come back to this section.';
  else if (!enabled) statusText = 'Dictation is off — the mic button is hidden and no speech model is loaded.';
  else if (status?.downloading) statusText = `Downloading ${status.model}… ${pct}% (${(status.bytes / 1e6).toFixed(1)} / ${(status.total / 1e6).toFixed(1)} MB)`;
  else if (status?.error) statusText = `Download failed: ${status.error}`;
  else if (status?.installed) statusText = 'English model installed — ready when you click the mic next to Send (the worker loads it on first use and keeps it in memory until dictation is turned off).';
  else if (status) statusText = `English model not downloaded yet (~${status.download_mb} MB). It downloads automatically the first time you click the mic, or use the button.`;
  else statusText = 'Checking local speech model…';

  return (
    <SectionCard
      title="Dictation — local speech to text"
      description="TinyASR runs fully offline inside this browser/Electron window (WebAssembly, English only). Click the mic next to Send in the composer to start recording (nothing is inserted while you speak), click it again to transcribe and place the text in the draft for editing; clicking it again appends another utterance. Audio never leaves your device — only the ~34 MiB English model is downloaded once to your Salfa home. The model uses roughly 120 MB of RAM while its worker is loaded, so turn dictation off to hide the mic and release that memory."
    >
      <div className="row" style={{ justifyContent: 'space-between', padding: '2px 0 12px' }}>
        <div>
          <div style={{ fontWeight: 550, fontSize: 13 }}>Enable dictation</div>
          <div className="muted" style={{ fontSize: 12 }}>Shows the small microphone button in every task and quick-chat composer, next to Send. Turn off to save memory.</div>
        </div>
        <Switch testId="stt-enabled" checked={enabled} onChange={(v) => { void toggle(v); }} disabled={busy || !supported} label="Enable dictation" />
      </div>
      <div className="muted" style={{ fontSize: 12, lineHeight: 1.5 }} data-testid="stt-status">
        {statusText}
        {supported && enabled && status && !status.installed && !status.downloading && (
          <div className="row" style={{ marginTop: 10 }}>
            <Button icon={Download} loading={starting} onClick={() => void install()} data-testid="stt-install">
              Download English model ({status.download_mb} MB)
            </Button>
          </div>
        )}
        {supported && enabled && status?.error && !status.downloading && (
          <div className="row" style={{ marginTop: 10 }}>
            <Button icon={RefreshCw} loading={starting} onClick={() => void install()} data-testid="stt-install">
              Retry download
            </Button>
          </div>
        )}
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

  const saveRules = async (next: { tool: string; prefix: string | null; exact?: boolean }[], message = 'Approval rules saved') => {
    try {
      await applySettingsPatch({ approvals: { rules: next } });
      toast('success', message);
    } catch { /* handled */ }
  };

  const add = async () => {
    const t = tool.trim();
    if (!t) return;
    const rule = { tool: t, prefix: prefix.trim() || null, exact: false };
    if (rules.some((r) => r.tool === rule.tool && (r.prefix || null) === rule.prefix)) {
      toast('info', 'That rule already exists');
      return;
    }
    await saveRules([
      ...rules.map((r) => ({ tool: r.tool, prefix: r.prefix || null, exact: !!r.exact })),
      rule,
    ], 'Rule added — those calls will be auto-approved');
    setTool(''); setPrefix('');
  };

  return (
    <>
      <SectionCard title="How approval modes work" description="Set per task from the task header; this page manages the “always allow” rules shared by all tasks.">
        <div className="approval-modes">
          <div className="approval-mode"><Badge tone="amber">Manual</Badge><span>Every shell command, file write and mutating tool asks first. Read-only tools (read_file, skill_view) run freely.</span></div>
          <div className="approval-mode"><Badge tone="accent">Auto</Badge><span>Read-only built-in actions run freely; shell commands, file writes, MCP tools and custom tools that aren't marked read-only ask.</span></div>
          <div className="approval-mode"><Badge tone="red">YOLO</Badge><span>Everything is auto-approved. Questions from ask_user still wait for you.</span></div>
        </div>
      </SectionCard>

      <SectionCard title={`Allow rules (${rules.length})`} description="A rule with only a tool name auto-approves that tool. A shell rule with a prefix auto-approves commands that start with it; hand-written prefixes never match appended shell operators, and “Always allow” stores the exact command.">
        {rules.length === 0 && <div className="muted" style={{ fontSize: 12.5, padding: '2px 0 10px' }}>No rules yet — every mutating action asks in Manual/Auto mode.</div>}
        <div className="rule-list">
          {rules.map((r, i) => (
            <div key={`${r.tool}:${r.prefix || ''}`} className="rule-row" data-testid="rule-row">
              <span className="mono rule-row__tool">{r.tool}</span>
              {r.prefix ? <span className="mono muted truncate grow" title={r.prefix}>$ {r.prefix}</span> : <span className="muted grow" style={{ fontSize: 12 }}>any call</span>}
              {r.exact && <Badge tone="blue">exact</Badge>}
              <button className="iconbtn iconbtn--danger" title="Remove rule" onClick={() => saveRules(rules.filter((_, idx) => idx !== i).map((x) => ({ tool: x.tool, prefix: x.prefix || null, exact: !!x.exact })), 'Rule removed')}>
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
          Changes apply to new tasks (and to existing tasks when their prompt epoch is rebuilt).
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

      <SectionCard title="Learning (reflection)" description="Reflection is manual only: Salfa never asks the model to review a chat on its own. Use the ✨ Learn button in a task header (or `salfa learn`) whenever you want proposals. Auto applies them; Suggest keeps them pending for your review; Off disables reflection completely.">
        <div className="grid-2">
          <Field label="What the Learn button does">
            <Segmented<typeof settings.learning.mode> size="md" value={settings.learning.mode} onChange={(v) => patch('learn-mode', { learning: { mode: v } }, `Learning mode: ${v}`)} options={[{ value: 'auto', label: 'Apply' }, { value: 'suggest', label: 'Suggest' }, { value: 'off', label: 'Off' }]} />
          </Field>
          <Field label="Max writes per manual run" hint="Further proposals wait as pending suggestions.">
            <div className="row"><Input type="number" min={0} max={50} value={maxWrites} onChange={(e) => setMaxWrites(e.target.value)} /><Button variant="secondary" icon={Save} onClick={() => patch('learn-max', { learning: { max_writes_per_task: Number(maxWrites) || 8 } }, 'Learning cap saved')}>Save</Button></div>
          </Field>
        </div>
        <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>Reflection model: configure it under Models &amp; auxiliary → Reflection. Nothing runs in the background — learning happens only when you click the ✨ Learn button in a task header, accept a suggestion, or run <span className="mono">salfa learn</span>.</div>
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
  const servers = useStore((s) => s.servers);
  const activeServerId = useStore((s) => s.activeServerId);
  const active = servers.find((s) => s.id === activeServerId);
  const addServer = useStore((s) => s.addServer);
  const updateServer = useStore((s) => s.updateServer);
  const removeServer = useStore((s) => s.removeServer);
  const switchServer = useStore((s) => s.switchServer);
  const refreshServerStatuses = useStore((s) => s.refreshServerStatuses);
  const restartServer = useStore((s) => s.restartServer);
  const toast = useStore((s) => s.toast);
  const [modal, setModal] = useState<{ mode: 'add' | 'edit'; id?: string } | null>(null);
  const [name, setName] = useState('');
  const [url, setUrl] = useState('');
  const [token, setToken] = useState('');
  const [formBusy, setFormBusy] = useState(false);
  const [formError, setFormError] = useState('');
  const [switchingId, setSwitchingId] = useState<string | null>(null);
  const [restartingId, setRestartingId] = useState<string | null>(null);

  const closeModal = () => {
    setModal(null);
    setFormError('');
    setName('');
    setUrl('');
    setToken('');
    setFormBusy(false);
  };

  const openAdd = () => {
    setFormError('');
    setName('');
    setUrl('');
    setToken('');
    setModal({ mode: 'add' });
  };

  const openEdit = (s: { id: string; name: string; baseUrl: string; token: string }) => {
    setFormError('');
    setName(s.name);
    setUrl(s.baseUrl);
    setToken(s.token);
    setModal({ mode: 'edit', id: s.id });
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!modal) return;
    const mode = modal.mode;
    const editId = modal.id;
    setFormError('');
    setFormBusy(true);
    const input = { name, baseUrl: url, token };
    const res = mode === 'add' ? await addServer(input) : await updateServer(editId || '', input);
    setFormBusy(false);
    if (!res.ok) {
      setFormError(res.error || 'Could not connect to that server.');
      return;
    }
    toast('success', mode === 'add' ? 'Server added' : 'Server updated',
      `${name.trim() || url.trim() || 'Server'} is saved${mode === 'edit' && editId === activeServerId ? ' and reconnected' : ''}.`);
    closeModal();
  };

  const useServer = async (id: string) => {
    setSwitchingId(id);
    await switchServer(id);
    setSwitchingId(null);
  };

  const remove = async (id: string) => {
    await removeServer(id);
    toast('info', 'Server removed');
  };

  const restart = async (s: ServerProfile) => {
    setRestartingId(s.id);
    try {
      await restartServer(s.id);
    } finally {
      setRestartingId(null);
    }
  };

  return (
    <>
      <SectionCard
        title="Servers"
        description="Salfa talks to one default backend at a time and remembers the others you add. The local server (the one serving this page) is always in the list; add remote servers with their URL and access token. The list is stored in ~/.salfa/servers.json on the default server so updates and desktop restarts keep it. Switch the default here or from the status-bar server chip; new tasks let you pick any server (directories, agents and models load from it); quick chats are created on the currently active server."
        actions={
          <Button variant="primary" size="sm" icon={Plus} onClick={openAdd} data-testid="server-add-button">Add backend</Button>
        }
      >
        <div className="servers" data-testid="servers-list">
          {servers.map((s) => {
            const isActive = s.id === activeServerId;
            return (
              <div key={s.id} className={cls('serverrow', isActive && 'is-active')} data-testid="server-row" data-server-id={s.id} data-server-name={s.name} data-active={isActive ? '1' : '0'}>
                <span className={cls('srv-dot srv-dot--row', `is-${s.status}`)} title={s.error || s.status} />
                <div className="serverrow__main">
                  <div className="serverrow__title">
                    <b>{s.name}</b>
                    {s.isLocal && <Badge tone="neutral">local</Badge>}
                    {isActive && <Badge tone="accent">default</Badge>}
                    {s.version && <span className="muted mono" style={{ fontSize: 11 }}>v{s.version}</span>}
                  </div>
                  <div className="serverrow__url mono truncate" title={s.isLocal ? window.location.origin : serverUrl(s)}>
                    {s.isLocal ? `this device · ${window.location.origin}` : serverUrl(s)}
                  </div>
                  {!isActive && s.status === 'offline' && s.error && <div className="serverrow__err">{s.error}</div>}
                </div>
                <div className="serverrow__actions">
                  <Button
                    size="sm" variant="ghost" icon={RefreshCw} loading={restartingId === s.id}
                    onClick={() => void restart(s)} data-testid="server-restart"
                    title={`Restart ${s.name}`}
                  >
                    Restart
                  </Button>
                  {!isActive && (
                    <Button size="sm" variant="secondary" loading={switchingId === s.id} onClick={() => useServer(s.id)} data-testid="server-use">Use as default</Button>
                  )}
                  {!s.isLocal && (
                    <Button size="sm" variant="secondary" icon={Pencil} onClick={() => openEdit(s)} data-testid="server-edit" title="Modify this server">Modify</Button>
                  )}
                  {!s.isLocal && (
                    <Button size="sm" variant="ghost" icon={Trash2} onClick={() => remove(s.id)} data-testid="server-remove" title="Remove this server" aria-label="Remove this server" />
                  )}
                </div>
              </div>
            );
          })}
        </div>
        <div className="row" style={{ marginTop: 10 }}>
          <Button variant="ghost" size="sm" icon={RefreshCw} onClick={() => void refreshServerStatuses()} data-testid="server-ping">Check connections</Button>
          {active && <span className="muted" style={{ fontSize: 12 }}>Default: {active.name}{active.isLocal ? ' (local)' : ''}</span>}
        </div>
      </SectionCard>

      <Modal
        open={!!modal}
        onClose={closeModal}
        width={520}
        title={modal?.mode === 'edit' ? 'Modify backend' : 'Add backend'}
        subtitle={modal?.mode === 'edit' ? 'Update the name, URL or access token and reconnect.' : 'Connect to another Salfa backend.'}
      >
        <form className="serveradd serveradd--modal" onSubmit={(e) => void submit(e)} data-testid="server-add-form">
          {formError && <InlineError>{formError}</InlineError>}
          <Field label="Name (optional)">
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Build box" data-testid="server-add-name" />
          </Field>
          <Field label="Backend URL">
            <Input className="mono" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="http://192.168.1.20:8788" data-testid="server-add-url" />
          </Field>
          <Field label="Access token" hint="Stored in ~/.salfa/servers.json on the default server (0600; survives updates and restarts). Find it in ~/.salfa/token on the server host (or the `salfa serve` banner). Remote servers need --host 0.0.0.0.">
            <Input className="mono" type="password" value={token} onChange={(e) => setToken(e.target.value)} placeholder="paste token…" data-testid="server-add-token" />
          </Field>
          <div className="row" style={{ justifyContent: 'flex-end' }}>
            <Button type="button" variant="ghost" onClick={closeModal} data-testid="server-add-cancel">Cancel</Button>
            <Button type="submit" variant="primary" icon={modal?.mode === 'edit' ? Check : Plus} loading={formBusy} disabled={!url.trim() || !token.trim()} data-testid="server-add-submit">
              {modal?.mode === 'edit' ? 'Save changes' : 'Add & connect'}
            </Button>
          </div>
        </form>
      </Modal>
    </>
  );
}

/* --------------------------------------------------------------------- about */

function AboutSection() {
  const meta = useStore((s) => s.meta);
  const settings = useStore((s) => s.settings);
  return (
    <SectionCard title={`Salfa ${meta?.version || ''}`}>
      <div className="kv-grid">
        <div className="kv"><span>Salfa home</span><b className="mono">{meta?.home}</b></div>
        <div className="kv"><span>Backend platform</span><b>{meta?.platform}</b></div>
        <div className="kv"><span>Built-in tools</span><b>{meta?.builtin_tools?.length || 0}</b></div>
        <div className="kv"><span>Providers configured</span><b>{Object.keys(settings?.providers || {}).length}</b></div>
      </div>
    </SectionCard>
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
      <PageHeader icon={current.icon} title="Settings" subtitle="Everything about Salfa lives here — statistics, providers and models, the agent loop, compaction, approvals, context standards, learning and appearance." />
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
          {sec === 'stats' && <StatsSection />}
          {sec === 'providers' && <ProvidersSettings />}
          {sec === 'models' && <ModelsSection />}
          {sec === 'agent' && <><AgentSection /><WebSection /><DebugSection /></>}
          {sec === 'dictation' && <DictationSection />}
          {sec === 'subagents' && <SubagentsSection />}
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
