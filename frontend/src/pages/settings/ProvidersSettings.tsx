/* Providers settings: provider cards + preset picker + full provider editor with test. */

import { useState } from 'react';
import {
  CheckCircle2, ChevronDown, FlaskConical, KeyRound, Pencil, Plus, Save, Trash2, XCircle,
} from 'lucide-react';
import { api } from '../../lib/api';
import { cls } from '../../lib/format';
import { applySettingsPatch } from '../../lib/settings';
import { useStore } from '../../lib/store';
import type { ProviderSettings } from '../../lib/types';
import { Badge, Button, Field, InlineError, Input, Modal, SectionCard, Select, Switch, Textarea } from '../../components/ui';

interface ModelDraft { id: string; context_window: number; max_tokens: number; reasoning: 'auto' | 'deepseek' | 'openai' | 'none' }
interface Draft {
  id: string;
  isNew: boolean;
  name: string;
  type: 'openai_chat' | 'anthropic' | 'mock';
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
  const [fetchingModels, setFetchingModels] = useState(false);

  const providers = settings?.providers || {};

  const openFromSettings = (pid: string, p: ProviderSettings) => {
    setDraft({
      id: pid, isNew: false, name: p.name || pid, type: p.type, base_url: p.base_url || '', api_key: '',
      api_key_set: !!p.api_key_set, api_key_hint: p.api_key_hint || '', models: (p.models || []).map((m) => ({ id: m.id, context_window: m.context_window, max_tokens: m.max_tokens, reasoning: m.reasoning })),
      extra_headers: JSON.stringify(p.extra_headers || {}, null, 2), extra_body: JSON.stringify(p.extra_body || {}, null, 2),
      timeout_s: p.timeout_s || 600, max_tokens_param: p.max_tokens_param || 'max_tokens', enabled: p.enabled !== false,
    });
    setError('');
  };

  const openFromPreset = (presetId: string) => {
    const preset = (meta?.presets || []).find((p) => p.id === presetId);
    if (!preset || !settings) return;
    const id = presetId === 'custom' ? uniqueId('my-provider', providers) : uniqueId(preset.id, providers);
    setDraft({
      id, isNew: true, name: preset.name, type: (preset.type as Draft['type']) || 'openai_chat', base_url: preset.base_url || '',
      api_key: '', api_key_set: false, api_key_hint: '', models: (preset.models || []).map((m) => ({ id: m.id, context_window: m.context_window, max_tokens: m.max_tokens, reasoning: m.reasoning })),
      extra_headers: '{}', extra_body: '{}', timeout_s: 600, max_tokens_param: preset.max_tokens_param || 'max_tokens', enabled: true,
    });
    setPresetsOpen(false);
    setError('');
  };

  const saveDraft = async (closeAfter: boolean, thenTest = false): Promise<string | null> => {
    if (!draft || !settings) return null;
    setError('');
    const id = draft.id.trim().toLowerCase();
    if (!/^[a-z0-9][a-z0-9_-]{0,39}$/.test(id)) {
      setError('Provider id must be lowercase letters, digits, "-" or "_" (max 40 characters).');
      return null;
    }
    if (draft.isNew && providers[id]) {
      setError(`A provider with id "${id}" already exists.`);
      return null;
    }
    if (draft.type !== 'mock' && !draft.base_url.trim()) {
      setError('Base URL is required (e.g. https://api.deepseek.com).');
      return null;
    }
    const models = draft.models.filter((m) => m.id.trim()).map((m) => ({ ...m, id: m.id.trim() }));
    if (draft.type !== 'mock' && models.length === 0) {
      setError('Add at least one model id.');
      return null;
    }
    let extra_headers: Record<string, unknown> = {};
    let extra_body: Record<string, unknown> = {};
    try {
      extra_headers = JSON.parse(draft.extra_headers || '{}');
      extra_body = JSON.parse(draft.extra_body || '{}');
    } catch (err) {
      setError(`Extra headers / body must be valid JSON: ${(err as Error).message}`);
      return null;
    }
    const body: Record<string, unknown> = {
      name: draft.name.trim() || id, type: draft.type, base_url: draft.base_url.trim(), models,
      extra_headers, extra_body, timeout_s: Number(draft.timeout_s) || 600, max_tokens_param: draft.max_tokens_param.trim() || 'max_tokens', enabled: draft.enabled,
    };
    if (draft.api_key.trim()) body.api_key = draft.api_key.trim();
    const nextProviders: Record<string, unknown> = { ...providers };
    nextProviders[id] = { ...(providers[id] || {}), ...body };
    setSaving(true);
    try {
      await applySettingsPatch({ providers: nextProviders });
      toast('success', 'Provider saved', id);
      if (thenTest) {
        setDraft((d) => (d ? { ...d, id, isNew: false, api_key: '', api_key_set: true } : d));
        const res = await api.testProvider(id, models[0]?.id);
        setTests((t) => ({ ...t, [id]: { ok: res.ok, message: `${res.message}${res.latency_ms ? ` (${res.latency_ms} ms)` : ''}` } }));
        toast(res.ok ? 'success' : 'error', res.ok ? 'Connection works' : 'Connection test failed', res.message);
      }
      if (closeAfter) setDraft(null);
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

  const fetchModels = async () => {
    if (!draft || draft.isNew) return;
    setFetchingModels(true);
    try {
      const res = await api.fetchModels(draft.id);
      const have = new Set(draft.models.map((m) => m.id));
      const added = res.models.filter((m) => !have.has(m)).map((m) => ({ id: m, context_window: 128000, max_tokens: 32000, reasoning: 'auto' as const }));
      setDraft({ ...draft, models: [...draft.models, ...added] });
      toast('success', `Fetched ${res.models.length} model${res.models.length === 1 ? '' : 's'}`, added.length ? `${added.length} added to the list.` : 'All were already listed.');
    } catch (err) {
      toast('error', 'Could not fetch models', (err as Error).message);
    } finally {
      setFetchingModels(false);
    }
  };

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
                    <Badge tone={p.type === 'anthropic' ? 'violet' : p.type === 'mock' ? 'neutral' : 'blue'}>{p.type === 'openai_chat' ? 'openai-compatible' : p.type}</Badge>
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
            <Button variant="ghost" onClick={() => setDraft(null)}>Cancel</Button>
            <Button variant="primary" icon={Save} loading={saving} onClick={() => saveDraft(true)} data-testid="save-provider">Save provider</Button>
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
                <Select value={draft.type} onChange={(e) => setDraft({ ...draft, type: e.target.value as Draft['type'] })} data-testid="provider-type">
                  <option value="openai_chat">OpenAI-compatible (chat completions)</option>
                  <option value="anthropic">Anthropic Messages</option>
                  <option value="mock">Mock (offline tests)</option>
                </Select>
              </Field>
            </div>
            <div className="grid-2">
              <Field label="Base URL"><Input className="mono" value={draft.base_url} onChange={(e) => setDraft({ ...draft, base_url: e.target.value })} placeholder="https://api.deepseek.com" data-testid="provider-base-url" /></Field>
              <Field label="API key" hint={draft.api_key_set ? 'A key is saved — leave blank to keep it. A new value replaces it.' : 'Stored in ~/.salfa/.env as SALFA_<ID>_API_KEY.'}>
                <Input className="mono" type="password" value={draft.api_key} onChange={(e) => setDraft({ ...draft, api_key: e.target.value })} placeholder={draft.api_key_set ? `•••• saved${draft.api_key_hint ? ` (…${draft.api_key_hint})` : ''}` : 'sk-…'} autoComplete="new-password" data-testid="provider-api-key" />
              </Field>
            </div>

            <div>
              <div className="row" style={{ marginBottom: 6 }}>
                <span className="field__label grow">Models</span>
                {!draft.isNew && (
                  <Button size="xs" variant="ghost" loading={fetchingModels} onClick={fetchModels} data-testid="fetch-models">Fetch from provider</Button>
                )}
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
                DeepSeek preset uses <span className="mono">deepseek-flash</span> (V4.1-Flash): 1M context, automatic prefix cache. CommandCode uses <span className="mono">deepseek/deepseek-v4.1-flash</span>.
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

      <Modal open={!!confirmDelete} onClose={() => setConfirmDelete(null)} title="Remove this provider?" width={440}
        footer={<><Button variant="ghost" onClick={() => setConfirmDelete(null)}>Cancel</Button><Button variant="danger" onClick={() => confirmDelete && removeProvider(confirmDelete)}>Remove provider</Button></>}
      >
        <div className="muted" style={{ fontSize: 12.5 }}>Tasks pointing at <span className="mono">{confirmDelete}</span> will need another model. Existing conversations are kept.</div>
      </Modal>
    </>
  );
}

export default ProvidersSettings;
