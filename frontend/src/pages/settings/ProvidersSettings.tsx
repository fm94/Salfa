/* Providers settings: provider cards + preset picker + full provider editor with test. */

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  CheckCircle2, ChevronDown, ExternalLink, FlaskConical, Github, KeyRound, Loader2, LogOut, Pencil, Plus, Save, Sparkles, Trash2, XCircle,
} from 'lucide-react';
import { api } from '../../lib/api';
import { cls } from '../../lib/format';
import { applySettingsPatch } from '../../lib/settings';
import { useStore } from '../../lib/store';
import type { CopilotDevice, DiscoveredModel, ProviderSettings } from '../../lib/types';
import { Badge, Button, Field, InlineError, Input, Modal, SectionCard, Select, Switch, Textarea } from '../../components/ui';

interface ModelDraft { id: string; context_window: number; max_tokens: number; reasoning: 'auto' | 'deepseek' | 'openai' | 'none'; api?: string }
interface Draft {
  id: string;
  isNew: boolean;
  name: string;
  type: 'openai_chat' | 'anthropic' | 'mock' | 'copilot';
  base_url: string;
  api_key: string;
  api_key_set: boolean;
  api_key_hint: string;
  models: ModelDraft[];
  extra_headers: string;
  extra_body: string;
  timeout_s: number;
  max_tokens_param: string;
  enabled: boolean;
}

function slug(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40) || 'provider';
}

function uniqueId(base: string, existing: Record<string, ProviderSettings>): string {
  let id = slug(base);
  let n = 2;
  while (existing[id]) {
    id = `${slug(base)}-${n++}`;
  }
  return id;
}

export function ProvidersSettings() {
  const settings = useStore((s) => s.settings);
  const meta = useStore((s) => s.meta);
  const toast = useStore((s) => s.toast);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [presetsOpen, setPresetsOpen] = useState(false);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [tests, setTests] = useState<Record<string, { ok: boolean; message: string; loading?: boolean }>>({});
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [discovering, setDiscovering] = useState(false);
  const [found, setFound] = useState<DiscoveredModel[] | null>(null);
  const [picked, setPicked] = useState<Record<string, boolean>>({});
  const [discoverFilter, setDiscoverFilter] = useState('');
  const draftRef = useRef<Draft | null>(null);
  draftRef.current = draft;
  const commitDraft = (next: Draft | null) => {
    draftRef.current = next;
    setDraft(next);
  };
  const withApi = <T extends { id: string; context_window: number; max_tokens: number; reasoning: ModelDraft['reasoning']; api?: string }>(m: T) =>
    ({ id: m.id, context_window: m.context_window, max_tokens: m.max_tokens, reasoning: m.reasoning, ...(m.api ? { api: m.api } : {}) });

  const providers = settings?.providers || {};

  const openFromSettings = (pid: string, p: ProviderSettings) => {
    commitDraft({
      id: pid, isNew: false, name: p.name || pid, type: p.type, base_url: p.base_url || '', api_key: '',
      api_key_set: !!p.api_key_set, api_key_hint: p.api_key_hint || '',
      models: (p.models || []).map((m) => withApi({ id: m.id, context_window: m.context_window, max_tokens: m.max_tokens, reasoning: m.reasoning, api: m.api })),
      extra_headers: JSON.stringify(p.extra_headers || {}, null, 2), extra_body: JSON.stringify(p.extra_body || {}, null, 2),
      timeout_s: p.timeout_s || 600, max_tokens_param: p.max_tokens_param || 'max_tokens', enabled: p.enabled !== false,
    });
    setError('');
  };

  const openFromPreset = (presetId: string) => {
    const preset = (meta?.presets || []).find((p) => p.id === presetId);
    if (!preset || !settings) return;
    const id = presetId === 'custom' ? uniqueId('my-provider', providers) : uniqueId(preset.id, providers);
    commitDraft({
      id, isNew: true, name: preset.name, type: (preset.type as Draft['type']) || 'openai_chat', base_url: preset.base_url || '',
      api_key: '', api_key_set: false, api_key_hint: '',
      models: (preset.models || []).map((m) => withApi({ id: m.id, context_window: m.context_window, max_tokens: m.max_tokens, reasoning: m.reasoning })),
      extra_headers: JSON.stringify(preset.extra_headers || {}, null, 2), extra_body: JSON.stringify(preset.extra_body || {}, null, 2), timeout_s: 600, max_tokens_param: preset.max_tokens_param || 'max_tokens', enabled: true,
    });
    setPresetsOpen(false);
    setError('');
  };

  const saveDraft = async (closeAfter: boolean, thenTest = false, override?: Draft): Promise<string | null> => {
    const d = override || draftRef.current || draft;
    if (!d || !settings) return null;
    setError('');
    const id = d.id.trim().toLowerCase();
    if (!/^[a-z0-9][a-z0-9_-]{0,39}$/.test(id)) {
      setError('Provider id must be lowercase letters, digits, "-" or "_" (max 40 characters).');
      return null;
    }
    if (d.isNew && providers[id]) {
      setError(`A provider with id "${id}" already exists.`);
      return null;
    }
    const base_url = d.base_url.trim() || (d.type === 'copilot' ? 'https://api.githubcopilot.com' : '');
    if (d.type !== 'mock' && !base_url) {
      setError('Base URL is required (e.g. https://api.deepseek.com).');
      return null;
    }
    const models = d.models.filter((m) => m.id.trim()).map((m) => ({ ...withApi(m), id: m.id.trim() }));
    if (d.type !== 'mock' && d.type !== 'copilot' && models.length === 0) {
      setError('Add at least one model id.');
      return null;
    }
    let extra_headers: Record<string, unknown> = {};
    let extra_body: Record<string, unknown> = {};
    try {
      extra_headers = JSON.parse(d.extra_headers || '{}');
      extra_body = JSON.parse(d.extra_body || '{}');
    } catch (err) {
      setError(`Extra headers / body must be valid JSON: ${(err as Error).message}`);
      return null;
    }
    const body: Record<string, unknown> = {
      name: d.name.trim() || id, type: d.type, base_url, models,
      extra_headers, extra_body, timeout_s: Number(d.timeout_s) || 600, max_tokens_param: d.max_tokens_param.trim() || 'max_tokens', enabled: d.enabled,
    };
    if (d.api_key.trim()) body.api_key = d.api_key.trim();
    const nextProviders: Record<string, unknown> = { ...providers };
    nextProviders[id] = { ...(providers[id] || {}), ...body };
    setSaving(true);
    try {
      await applySettingsPatch({ providers: nextProviders });
      toast('success', 'Provider saved', id);
      const saved: Draft = {
        ...d, id, isNew: false, base_url,
        api_key: d.api_key.trim() ? '' : d.api_key,
        api_key_set: d.api_key_set || !!d.api_key.trim(),
      };
      commitDraft(closeAfter ? null : saved);
      if (thenTest && models[0]?.id) {
        const res = await api.testProvider(id, models[0].id);
        setTests((t) => ({ ...t, [id]: { ok: res.ok, message: `${res.message}${res.latency_ms ? ` (${res.latency_ms} ms)` : ''}` } }));
        toast(res.ok ? 'success' : 'error', res.ok ? 'Connection works' : 'Connection test failed', res.message);
      }
      return id;
    } catch (err) {
      setError((err as Error).message);
      return null;
    } finally {
      setSaving(false);
    }
  };

  const testProvider = async (pid: string) => {
    setTests((t) => ({ ...t, [pid]: { ok: true, message: '', loading: true } }));
    try {
      const res = await api.testProvider(pid);
      setTests((t) => ({ ...t, [pid]: { ok: res.ok, message: `${res.message}${res.latency_ms ? ` (${res.latency_ms} ms)` : ''}` } }));
    } catch (err) {
      setTests((t) => ({ ...t, [pid]: { ok: false, message: (err as Error).message } }));
    }
  };

  const removeProvider = async (pid: string) => {
    try {
      const next = { ...providers };
      delete next[pid];
      await applySettingsPatch({ providers: next });
      toast('info', 'Provider removed', pid);
      setConfirmDelete(null);
    } catch (err) {
      toast('error', 'Could not remove the provider', (err as Error).message);
    }
  };

  const runDiscover = async (override?: Draft, opts: { autoAddAll?: boolean } = {}): Promise<void> => {
    const d = override || draftRef.current || draft;
    if (!d) return;
    setDiscovering(true);
    try {
      let extra_headers: Record<string, string> | undefined;
      try {
        const parsed = JSON.parse(d.extra_headers || '{}');
        if (parsed && typeof parsed === 'object') extra_headers = parsed;
      } catch { /* save validates the JSON; discovery just ignores it */ }
      const existing = d.models
        .filter((m) => m.id.trim())
        .map((m) => ({ id: m.id.trim(), context_window: m.context_window, max_tokens: m.max_tokens, reasoning: m.reasoning, ...(m.api ? { api: m.api } : {}) }));
      const res = await api.discoverModels({
        provider_id: d.isNew ? undefined : d.id,
        name: d.name,
        type: d.type,
        base_url: d.base_url.trim() || (d.type === 'copilot' ? 'https://api.githubcopilot.com' : ''),
        ...(d.api_key.trim() ? { api_key: d.api_key.trim() } : {}),
        models: existing,
        ...(extra_headers ? { extra_headers } : {}),
      });
      if (opts.autoAddAll && existing.length === 0 && res.models.length > 0) {
        // First-time Copilot connect: import the whole discovered subscription catalog and save
        // the provider in one step, so no manual "add model + save" is needed.
        const additions = res.models.map((m) => withApi(m));
        const next: Draft = { ...d, isNew: false, models: additions };
        commitDraft(next);
        const savedId = await saveDraft(false, false, next);
        if (savedId) commitDraft(null);
        toast('success', 'Models imported', `${additions.length} Copilot models are ready to use — pick one in the model selector, or remove models you don't need.`);
        return;
      }
      const have = new Set(existing.map((m) => m.id));
      const pre: Record<string, boolean> = {};
      for (const m of res.models) pre[m.id] = existing.length === 0 || !have.has(m.id);
      setPicked(pre);
      setDiscoverFilter('');
      setFound(res.models);
      if (res.models.length === 0) {
        toast('info', 'No models returned', 'The provider did not list any models — add the model id manually.');
      }
    } catch (err) {
      toast('error', 'Model discovery failed', (err as Error).message);
    } finally {
      setDiscovering(false);
    }
  };

  const onCopilotConnected = async (user?: string) => {
    const cur = draftRef.current || draft;
    if (!cur) return;
    const saved: Draft = {
      ...cur, id: cur.id.trim().toLowerCase(), isNew: false, api_key_set: true, api_key: '', api_key_hint: '',
    };
    commitDraft(saved);
    if (saved.models.filter((m) => m.id.trim()).length === 0) {
      toast('success', 'GitHub Copilot connected', user ? `Signed in as ${user} — fetching models…` : 'Fetching models…');
      await runDiscover(saved, { autoAddAll: true });
    } else {
      toast('success', 'GitHub Copilot connected', user ? `Signed in as ${user}.` : '');
    }
  };

  const ensureCopilotSaved = async (): Promise<string | null> => {
    const cur = draftRef.current || draft;
    if (!cur) return null;
    if (!cur.isNew) return cur.id.trim().toLowerCase();
    return await saveDraft(false, false, cur);
  };

  const addDiscovered = () => {
    if (!draft || !found) return;
    const have = new Set(draft.models.map((m) => m.id.trim()));
    const additions = found
      .filter((m) => picked[m.id] && !have.has(m.id))
      .map((m) => withApi(m));
    if (additions.length === 0) {
      toast('info', 'Nothing to add', 'Select models that are not in the list yet.');
      return;
    }
    setDraft({ ...draft, models: [...draft.models, ...additions] });
    toast('success', `Added ${additions.length} model${additions.length === 1 ? '' : 's'}`, additions.map((a) => a.id).slice(0, 3).join(', '));
    setFound(null);
  };

  const pickedCount = found ? found.filter((m) => picked[m.id] && !(draft?.models || []).some((x) => x.id.trim() === m.id)).length : 0;
  const foundIds = new Set((draft?.models || []).map((x) => x.id.trim()));
  const selectableFound = (found || []).filter((m) => !foundIds.has(m.id));
  const allFoundPicked = selectableFound.length > 0 && selectableFound.every((m) => !!picked[m.id]);
  const anyFoundPicked = selectableFound.some((m) => !!picked[m.id]);
  const setAllFoundPicked = (value: boolean) => {
    setPicked((prev) => {
      const next = { ...prev };
      for (const m of selectableFound) next[m.id] = value;
      return next;
    });
  };
  const fmtLim = (n: number) => (n >= 1_000_000 ? `${(n / 1_000_000).toFixed(n % 1_000_000 ? 1 : 0)}M` : n >= 1000 ? `${Math.round(n / 1000)}k` : String(n));

  const updateModel = (i: number, patch: Partial<ModelDraft>) => {
    if (!draft) return;
    setDraft({ ...draft, models: draft.models.map((m, idx) => (idx === i ? { ...m, ...patch } : m)) });
  };

  return (
    <>
      <SectionCard
        title="Providers"
        description="OpenAI-compatible gateways, Anthropic, DeepSeek, local models — or the mock provider for offline tests. API keys go to ~/.salfa/.env, never into config.yaml."
        actions={<Button variant="primary" icon={Plus} onClick={() => setPresetsOpen(true)} data-testid="add-provider">Add provider</Button>}
      >
        {Object.keys(providers).length === 0 && (
          <div className="muted" style={{ fontSize: 12.5, padding: '4px 0 8px' }}>No providers yet. Start with the CommandCode or DeepSeek preset — you only need an API key and a model id.</div>
        )}
        <div className="provider-list">
          {Object.entries(providers).map(([pid, p]) => {
            const t = tests[pid];
            return (
              <div key={pid} className="provider-row" data-testid="provider-row" data-provider={pid}>
                <div className="provider-row__main">
                  <div className="row" style={{ gap: 7 }}>
                    <span className="provider-row__name">{p.name || pid}</span>
                    <span className="mono muted" style={{ fontSize: 11.5 }}>{pid}</span>
                    <Badge tone={p.type === 'anthropic' || p.type === 'copilot' ? 'violet' : p.type === 'mock' ? 'neutral' : 'blue'}>{p.type === 'openai_chat' ? 'openai-compatible' : p.type === 'copilot' ? 'github copilot' : p.type}</Badge>
                    {p.enabled === false && <Badge>disabled</Badge>}
                  </div>
                  <div className="provider-row__url mono truncate">{p.base_url || '—'}</div>
                  <div className="row row--wrap" style={{ gap: 5, marginTop: 6 }}>
                    <Badge>{p.models.length} model{p.models.length === 1 ? '' : 's'}</Badge>
                    {p.api_key_set ? <Badge tone="green"><KeyRound size={10} />key saved{p.api_key_hint ? ` · …${p.api_key_hint}` : ''}</Badge> : (p.type === 'mock' ? <Badge>no key needed</Badge> : <Badge tone="amber"><KeyRound size={10} />no API key</Badge>)}
                    {p.models.slice(0, 3).map((m) => <Badge key={m.id} tone="accent" className="badge--mono">{m.id}</Badge>)}
                    {p.models.length > 3 && <Badge>+{p.models.length - 3}</Badge>}
                  </div>
                  {t && !t.loading && (
                    <div className={cls('provider-test', t.ok ? 'is-ok' : 'is-fail')} data-testid="provider-test-result">
                      {t.ok ? <CheckCircle2 size={13} /> : <XCircle size={13} />}<span>{t.message}</span>
                    </div>
                  )}
                </div>
                <div className="provider-row__actions">
                  <Button size="sm" variant="secondary" icon={FlaskConical} loading={!!t?.loading} onClick={() => testProvider(pid)} data-testid="provider-test">Test</Button>
                  <button className="iconbtn" title="Edit provider" onClick={() => openFromSettings(pid, p)} data-testid="provider-edit"><Pencil size={14} /></button>
                  <button className="iconbtn iconbtn--danger" title="Remove provider" onClick={() => setConfirmDelete(pid)}><Trash2 size={14} /></button>
                </div>
              </div>
            );
          })}
        </div>
      </SectionCard>

      {/* preset picker */}
      <Modal open={presetsOpen} onClose={() => setPresetsOpen(false)} width={720} title="Add a provider" subtitle="Pick a preset — it fills the base URL and known models. You add the API key and can edit everything after.">
        <div className="preset-grid">
          {(meta?.presets || []).map((p) => (
            <button key={p.id} className="preset-card" onClick={() => openFromPreset(p.id)} data-testid="preset-card" data-preset={p.id}>
              <div className="preset-card__name">{p.name}{providers[p.id] && <Badge>already added</Badge>}</div>
              <div className="preset-card__desc">{p.description}</div>
              <div className="preset-card__url mono truncate">{p.base_url || 'your own base URL'}</div>
            </button>
          ))}
        </div>
      </Modal>

      {/* provider editor */}
      <Modal
        open={!!draft} onClose={() => setDraft(null)} width={820}
        title={draft?.isNew ? `Add provider — ${draft.name}` : `Edit provider — ${draft?.id}`}
        subtitle="OpenAI-compatible endpoints work everywhere; DeepSeek adds reasoning controls and cache-aware usage. “Reasoning” picks the dialect for a model."
        footer={
          <>
            {draft && !draft.isNew && <Button variant="ghost" icon={FlaskConical} onClick={() => saveDraft(false, true)} loading={saving} data-testid="provider-save-test">Save &amp; test</Button>}
            <span className="grow" />
            <Button variant="ghost" onClick={() => commitDraft(null)}>Cancel</Button>
            <Button
              variant="primary" icon={Save} loading={saving} onClick={() => saveDraft(true)}
              disabled={!!draft && draft.type === 'copilot' && draft.isNew}
              title={draft && draft.type === 'copilot' && draft.isNew ? 'Use “Connect GitHub account” — it saves the provider and imports the available models automatically.' : undefined}
              data-testid="save-provider"
            >Save provider</Button>
          </>
        }
      >
        {error && <InlineError>{error}</InlineError>}
        {draft && (
          <>
            <div className="grid-3">
              <Field label="Provider id" hint="Used in task settings and model refs."><Input className="mono" value={draft.id} disabled={!draft.isNew} onChange={(e) => setDraft({ ...draft, id: e.target.value })} data-testid="provider-id" /></Field>
              <Field label="Display name"><Input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} data-testid="provider-name" /></Field>
              <Field label="API type">
                <Select
                  value={draft.type} data-testid="provider-type"
                  onChange={(e) => {
                    const t = e.target.value as Draft['type'];
                    setDraft({ ...draft, type: t, ...(t === 'copilot' && !draft.base_url.trim() ? { base_url: 'https://api.githubcopilot.com' } : {}) });
                  }}
                >
                  <option value="openai_chat">OpenAI-compatible (chat completions)</option>
                  <option value="anthropic">Anthropic Messages</option>
                  <option value="copilot">GitHub Copilot (sign in with GitHub)</option>
                  <option value="mock">Mock (offline tests)</option>
                </Select>
              </Field>
            </div>
            <div className="grid-2">
              <Field label="Base URL" hint={draft.type === 'copilot' ? 'Copilot API endpoint (usually https://api.githubcopilot.com — taken from the token response when available).' : undefined}>
                <Input className="mono" value={draft.base_url} onChange={(e) => setDraft({ ...draft, base_url: e.target.value })} placeholder={draft.type === 'copilot' ? 'https://api.githubcopilot.com' : 'https://api.deepseek.com'} data-testid="provider-base-url" />
              </Field>
              {draft.type === 'copilot' ? (
                <Field label="GitHub account" hint="Uses GitHub's device flow — Salfa never sees your password. The token is stored in ~/.salfa/.env.">
                  <CopilotAuth
                    providerId={draft.id.trim().toLowerCase() || 'copilot'}
                    needsSave={draft.isNew}
                    onEnsureSaved={ensureCopilotSaved}
                    onConnected={onCopilotConnected}
                    onDisconnected={() => { commitDraft(draftRef.current ? { ...draftRef.current, api_key_set: false, api_key_hint: '' } : null); }}
                  />
                </Field>
              ) : (
                <Field label="API key" hint={draft.api_key_set ? 'A key is saved — leave blank to keep it. A new value replaces it.' : 'Stored in ~/.salfa/.env as SALFA_<ID>_API_KEY.'}>
                  <Input className="mono" type="password" value={draft.api_key} onChange={(e) => setDraft({ ...draft, api_key: e.target.value })} placeholder={draft.api_key_set ? `•••• saved${draft.api_key_hint ? ` (…${draft.api_key_hint})` : ''}` : 'sk-…'} autoComplete="new-password" data-testid="provider-api-key" />
                </Field>
              )}
            </div>

            <div>
              <div className="row" style={{ marginBottom: 6 }}>
                <span className="field__label grow">Models</span>
                <Button size="xs" variant="secondary" icon={Sparkles} loading={discovering} onClick={() => void runDiscover()} data-testid="discover-models" title="Ask the provider for its model list, pick the ones you want">
                  Discover models
                </Button>
                <Button size="xs" variant="secondary" icon={Plus} onClick={() => setDraft({ ...draft, models: [...draft.models, { id: '', context_window: 128000, max_tokens: 32000, reasoning: 'auto' }] })} data-testid="add-model">Add model</Button>
              </div>
              <div className="model-rows">
                {draft.models.length === 0 && <div className="muted" style={{ fontSize: 12 }}>No models yet — add one, or fetch the list from the provider.</div>}
                {draft.models.map((m, i) => (
                  <div key={i} className="model-row">
                    <Input className="mono grow" value={m.id} placeholder="deepseek/deepseek-v4.1-flash" onChange={(e) => updateModel(i, { id: e.target.value })} data-testid="model-id-input" />
                    <label className="model-row__num" title="Context window in tokens"><span>ctx</span><Input type="number" value={m.context_window} onChange={(e) => updateModel(i, { context_window: Number(e.target.value) })} /></label>
                    <label className="model-row__num" title="Max output tokens sent with each request"><span>out</span><Input type="number" value={m.max_tokens} onChange={(e) => updateModel(i, { max_tokens: Number(e.target.value) })} /></label>
                    <Select className="model-row__sel" value={m.reasoning} onChange={(e) => updateModel(i, { reasoning: e.target.value as ModelDraft['reasoning'] })}>
                      <option value="auto">reasoning: auto</option>
                      <option value="deepseek">reasoning: DeepSeek</option>
                      <option value="openai">reasoning: OpenAI</option>
                      <option value="none">reasoning: none</option>
                    </Select>
                    <button type="button" className="iconbtn iconbtn--danger" title="Remove model" onClick={() => setDraft({ ...draft, models: draft.models.filter((_, idx) => idx !== i) })}><Trash2 size={13} /></button>
                  </div>
                ))}
              </div>
              <div className="field__hint" style={{ marginTop: 6 }}>
                Use <b>Discover models</b> to fetch the provider’s list (each entry shows the reasoning dialect Salfa will use). DeepSeek preset: <span className="mono">deepseek-flash</span> (V4.1-Flash) — 1M context, automatic prefix cache; CommandCode: <span className="mono">deepseek/deepseek-v4.1-flash</span>.
              </div>
            </div>

            <details className="advanced">
              <summary><ChevronDown size={14} /> Advanced request options</summary>
              <div className="grid-2" style={{ marginTop: 10 }}>
                <Field label="Extra headers (JSON)"><Textarea className="textarea--mono" rows={3} value={draft.extra_headers} onChange={(e) => setDraft({ ...draft, extra_headers: e.target.value })} spellCheck={false} /></Field>
                <Field label="Extra body (JSON, merged into each request)"><Textarea className="textarea--mono" rows={3} value={draft.extra_body} onChange={(e) => setDraft({ ...draft, extra_body: e.target.value })} spellCheck={false} /></Field>
                <Field label="Request timeout (seconds)"><Input type="number" min={10} value={draft.timeout_s} onChange={(e) => setDraft({ ...draft, timeout_s: Number(e.target.value) })} /></Field>
                <Field label="Max-tokens parameter name" hint="max_tokens everywhere; max_completion_tokens for newer OpenAI models."><Input className="mono" value={draft.max_tokens_param} onChange={(e) => setDraft({ ...draft, max_tokens_param: e.target.value })} /></Field>
              </div>
              <div className="row" style={{ marginTop: 10 }}>
                <Switch checked={draft.enabled} onChange={(v) => setDraft({ ...draft, enabled: v })} label="Provider enabled" />
                <span style={{ fontSize: 12.5 }}>Enabled (visible in pickers)</span>
              </div>
            </details>
            {tests[draft.id] && !tests[draft.id].loading && (
              <div className={cls('provider-test', tests[draft.id].ok ? 'is-ok' : 'is-fail')}>
                {tests[draft.id].ok ? <CheckCircle2 size={13} /> : <XCircle size={13} />}<span>{tests[draft.id].message}</span>
              </div>
            )}
          </>
        )}
      </Modal>

      <Modal
        open={!!found} onClose={() => setFound(null)} width={660}
        title="Discovered models"
        subtitle="Pick the models to add. The badge shows the reasoning dialect Salfa will use for that model (you can change it in the table afterwards)."
        footer={
          <>
            <span className="grow muted" style={{ fontSize: 12 }}>{found ? `${found.length} listed · ${pickedCount} selected` : ''}</span>
            <Button variant="ghost" onClick={() => setFound(null)}>Cancel</Button>
            <Button variant="primary" icon={Plus} disabled={pickedCount === 0} onClick={addDiscovered} data-testid="discover-add">
              Add selected{pickedCount ? ` (${pickedCount})` : ''}
            </Button>
          </>
        }
      >
        {found && (
          <>
            <div className="row discover-tools" style={{ gap: 8, marginBottom: 8 }}>
              <Input className="grow" placeholder="Filter models…" value={discoverFilter} onChange={(e) => setDiscoverFilter(e.target.value)} data-testid="discover-filter" />
              <Button
                size="sm" variant="secondary" onClick={() => setAllFoundPicked(true)}
                disabled={selectableFound.length === 0 || allFoundPicked}
                data-testid="discover-select-all"
              >
                Select all
              </Button>
              <Button
                size="sm" variant="secondary" onClick={() => setAllFoundPicked(false)}
                disabled={selectableFound.length === 0 || !anyFoundPicked}
                data-testid="discover-deselect-all"
              >
                Deselect all
              </Button>
            </div>
            {found.length === 0 && (
              <div className="muted" style={{ fontSize: 12.5 }}>The provider returned no models. Add a model id manually or check the base URL / key.</div>
            )}
            <div className="discover-list">
              {found
                .filter((m) => !discoverFilter.trim() || m.id.toLowerCase().includes(discoverFilter.trim().toLowerCase()))
                .map((m) => {
                  const have = foundIds.has(m.id);
                  const on = have || !!picked[m.id];
                  return (
                    <label key={m.id} className={cls('discover-row', on && 'is-on', have && 'is-have')}>
                      <input
                        type="checkbox" checked={on} disabled={have}
                        onChange={(e) => setPicked((p) => ({ ...p, [m.id]: e.target.checked }))}
                        data-testid="discover-check"
                      />
                      <span className="mono truncate grow">{m.id}</span>
                      <Badge tone={m.reasoning === 'deepseek' ? 'blue' : m.reasoning === 'openai' ? 'violet' : 'neutral'}>{m.reasoning}</Badge>
                      {m.api && m.api !== 'chat' && <Badge tone="blue">{m.api}</Badge>}
                      <span className="discover-row__lim muted">{fmtLim(m.context_window)} ctx · {fmtLim(m.max_tokens)} out</span>
                      {have && <Badge tone="green">in list</Badge>}
                    </label>
                  );
                })}
            </div>
          </>
        )}
      </Modal>

      <Modal open={!!confirmDelete} onClose={() => setConfirmDelete(null)} title="Remove this provider?" width={440}
        footer={<><Button variant="ghost" onClick={() => setConfirmDelete(null)}>Cancel</Button><Button variant="danger" onClick={() => confirmDelete && removeProvider(confirmDelete)}>Remove provider</Button></>}
      >
        <div className="muted" style={{ fontSize: 12.5 }}>Tasks pointing at <span className="mono">{confirmDelete}</span> will need another model. Existing conversations are kept.</div>
      </Modal>
    </>
  );
}

export default ProvidersSettings;


/* ------------------------------------------------------------- GitHub Copilot auth */

function CopilotAuth({ providerId, needsSave, onEnsureSaved, onConnected, onDisconnected }: {
  providerId: string;
  needsSave: boolean;
  onEnsureSaved: () => Promise<string | null>;
  onConnected: (user?: string) => void | Promise<void>;
  onDisconnected: () => void;
}) {
  const toast = useStore((s) => s.toast);
  const refreshSettings = useStore((s) => s.refreshSettings);
  const [status, setStatus] = useState<{ connected: boolean; user?: string; error?: string } | null>(null);
  const [checking, setChecking] = useState(!needsSave);
  const [flow, setFlow] = useState<CopilotDevice | null>(null);
  const [polling, setPolling] = useState(false);
  const [flowError, setFlowError] = useState('');
  const [busy, setBusy] = useState(false);
  const cancelledRef = useRef(false);
  const pollRunRef = useRef(0);
  const activeIdRef = useRef(providerId);
  const activeFlowRef = useRef(false);
  const statusSeqRef = useRef(0);

  const check = useCallback(async () => {
    if (activeFlowRef.current) return;
    const seq = statusSeqRef.current;
    setChecking(true);
    try {
      const res = await api.copilotStatus(providerId);
      if (seq === statusSeqRef.current && !activeFlowRef.current) setStatus(res);
    } catch (err) {
      if (seq === statusSeqRef.current && !activeFlowRef.current) setStatus({ connected: false, error: (err as Error).message });
    } finally {
      setChecking(false);
    }
  }, [providerId]);

  // A running device flow must survive draft.isNew flipping to false after auto-save, so
  // the cancellation flag is tied to unmount only (the old key-based remount killed polling).
  useEffect(() => {
    cancelledRef.current = false;
    return () => { cancelledRef.current = true; pollRunRef.current += 1; };
  }, []);

  useEffect(() => {
    if (needsSave) {
      setChecking(false);
      setStatus((s) => (s?.connected ? s : null));
      return;
    }
    void check();
  }, [needsSave, check]);

  const start = async () => {
    setFlowError('');
    setBusy(true);
    activeFlowRef.current = true;
    statusSeqRef.current += 1;
    try {
      let pid = providerId;
      if (needsSave) {
        const saved = await onEnsureSaved();
        if (!saved) { activeFlowRef.current = false; return; } // validation error is shown in the editor
        pid = saved;
      }
      activeIdRef.current = pid;
      const dev = await api.copilotDevice();
      setFlow(dev);
      setPolling(true);
      pollRunRef.current += 1;
      void pollLoop(dev, pid, pollRunRef.current);
    } catch (err) {
      activeFlowRef.current = false;
      toast('error', 'Could not start GitHub sign-in', (err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const pollLoop = async (dev: CopilotDevice, pid: string, runId: number) => {
    const deadline = Date.now() + (dev.expires_in || 900) * 1000;
    let interval = Math.max(2, dev.interval || 5) * 1000;
    let transientErrors = 0;
    while (!cancelledRef.current && pollRunRef.current === runId && Date.now() < deadline) {
      await new Promise((r) => window.setTimeout(r, interval));
      if (cancelledRef.current || pollRunRef.current !== runId) return;
      try {
        const res = await api.copilotPoll(pid, dev.device_code);
        transientErrors = 0;
        if (res.status === 'ok') {
          setPolling(false);
          setFlow(null);
          setFlowError('');
          activeFlowRef.current = false;
          statusSeqRef.current += 1;
          // Update the panel immediately — do not wait for a remount/status refetch.
          setStatus({ connected: true, user: res.user });
          try { await refreshSettings(); } catch { /* settings.updated also arrives over WS */ }
          void onConnected(res.user);
          return;
        }
        if (res.status === 'slow_down') { interval += 5000; continue; }
        if (res.status === 'pending') { setFlowError(''); continue; }
        if (res.status === 'expired') { setFlowError('The code expired — start again.'); break; }
        if (res.status === 'denied') { setFlowError('Sign-in was cancelled on GitHub.'); break; }
        if (res.status === 'error') { setFlowError(res.error || 'GitHub returned an error.'); break; }
      } catch (err) {
        // Keep polling through a transient network hiccup instead of failing the sign-in.
        transientErrors += 1;
        setFlowError((err as Error).message);
        if (transientErrors >= 4) break;
      }
    }
    if (!cancelledRef.current && pollRunRef.current === runId) {
      setPolling(false);
      activeFlowRef.current = false;
      setFlowError((prev) => prev || 'The sign-in timed out — start again.');
    }
  };

  const cancel = () => {
    pollRunRef.current += 1;
    activeFlowRef.current = false;
    setPolling(false);
    setFlow(null);
    setFlowError('');
  };

  const disconnect = async () => {
    setBusy(true);
    try {
      await api.copilotDisconnect(providerId);
      toast('success', 'Disconnected from GitHub');
      setStatus({ connected: false, error: '' });
      await refreshSettings();
      onDisconnected();
    } catch (err) {
      toast('error', 'Could not disconnect', (err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (!needsSave && !flow && checking && !status) {
    return <div className="copilot-auth muted"><Loader2 size={13} className="spin" /> Checking GitHub sign-in…</div>;
  }
  if (!needsSave && status?.connected) {
    return (
      <div className="copilot-auth is-on" data-testid="copilot-connected">
        <span className="copilot-auth__user"><Github size={14} />Connected{status.user ? <> as <b>{status.user}</b></> : ''}</span>
        <Button size="xs" variant="ghost" icon={LogOut} loading={busy} onClick={() => void disconnect()} data-testid="copilot-disconnect">Disconnect</Button>
      </div>
    );
  }
  return (
    <div className="copilot-auth" data-testid="copilot-auth">
      {flow ? (
        <div className="copilot-flow" data-testid="copilot-flow">
          <div className="copilot-flow__code" data-testid="copilot-user-code">{flow.user_code}</div>
          <div className="copilot-flow__hint">
            Open{' '}
            <a href={flow.verification_uri_complete || flow.verification_uri} target="_blank" rel="noreferrer noopener" className="link">
              {flow.verification_uri.replace(/^https?:\/\//, '')} <ExternalLink size={11} />
            </a>{' '}
            and enter the code above. Waiting for you to authorize{polling ? '…' : ''}
          </div>
          {flowError && <InlineError>{flowError}</InlineError>}
          <div className="row" style={{ gap: 6 }}>
            <Button size="xs" variant="ghost" onClick={cancel}>Cancel</Button>
            {!polling && <Button size="xs" variant="secondary" onClick={() => {
              setFlowError('');
              setPolling(true);
              activeFlowRef.current = true;
              pollRunRef.current += 1;
              void pollLoop(flow, activeIdRef.current, pollRunRef.current);
            }}>Retry</Button>}
          </div>
        </div>
      ) : (
        <>
          <Button size="sm" variant="secondary" icon={Github} loading={busy} onClick={() => void start()} data-testid="copilot-connect">Connect GitHub account</Button>
          {flowError && <InlineError>{flowError}</InlineError>}
          {status?.error && !flowError && <div className="field__hint" style={{ color: 'var(--amber)' }}>{status.error}</div>}
        </>
      )}
    </div>
  );
}
