/* Agents page: list of agent profiles + full editor (soul, model, tools, MCP, skills, approval). */

import { useEffect, useState } from 'react';
import { Bot, Brain, Plus, Save, Trash2 } from 'lucide-react';
import { api } from '../lib/api';
import { useStore } from '../lib/store';
import type { Agent, SkillInfo } from '../lib/types';
import { ChipSelect } from '../components/ChipSelect';
import { Badge, Button, EmptyState, Field, InlineError, Input, Modal, PageHeader, Select, Switch, Textarea } from '../components/ui';

function newAgentDraft(): Agent {
  return {
    id: '', name: '', description: '', soul: '', model: null, approval: null, reasoning_effort: null,
    tools: 'all', mcp_servers: 'all', custom_tools: 'all', skills: 'all', memory: true,
  };
}

export function AgentsPage({ param }: { param?: string }) {
  const agents = useStore((s) => s.agents);
  const settings = useStore((s) => s.settings);
  const meta = useStore((s) => s.meta);
  const refreshAgents = useStore((s) => s.refreshAgents);
  const toast = useStore((s) => s.toast);
  const [editing, setEditing] = useState<Agent | null>(null);
  const [isNew, setIsNew] = useState(false);
  const [draft, setDraft] = useState<Agent>(newAgentDraft());
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [skills, setSkills] = useState<SkillInfo[]>([]);
  const [customTools, setCustomTools] = useState<{ name: string; description: string }[]>([]);

  useEffect(() => {
    void refreshAgents();
    api.skills().then((r) => setSkills(r.skills)).catch(() => undefined);
    api.tools().then((r) => setCustomTools(r.custom.map((t) => ({ name: t.name, description: t.description })))).catch(() => undefined);
  }, [refreshAgents]);

  useEffect(() => {
    if (param && agents.length) {
      const a = agents.find((x) => x.id === param);
      if (a) openEdit(a);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [param, agents.length]);

  const openEdit = (a: Agent) => {
    setDraft({ ...a });
    setEditing(a);
    setIsNew(false);
    setError('');
    setConfirmDelete(false);
  };
  const openNew = () => {
    setDraft(newAgentDraft());
    setEditing(null);
    setIsNew(true);
    setError('');
  };

  const providers = Object.entries(settings?.providers || {}).filter(([, p]) => p.enabled);
  const mcpServers = Object.keys(settings?.mcp_servers || {});
  const builtinTools = meta?.builtin_tools || [];
  const modelValue = draft.model || '';
  const [mProv, ...mRest] = modelValue.includes('/') ? [modelValue.slice(0, modelValue.indexOf('/')), modelValue.slice(modelValue.indexOf('/') + 1)] : ['', ''];
  const mModel = mRest.join('/');

  const save = async () => {
    setError('');
    if (!draft.name.trim()) {
      setError('Give the agent a name.');
      return;
    }
    if (!draft.soul.trim()) {
      setError('The soul (instructions) cannot be empty — it is the agent’s persona and rules.');
      return;
    }
    setSaving(true);
    try {
      const body: any = {
        name: draft.name.trim(), description: draft.description, soul: draft.soul, model: draft.model || null,
        approval: draft.approval || null, reasoning_effort: draft.reasoning_effort || null, tools: draft.tools,
        mcp_servers: draft.mcp_servers, custom_tools: draft.custom_tools, skills: draft.skills, memory: draft.memory,
      };
      if (isNew) await api.createAgent(body);
      else await api.updateAgent(editing!.id, body);
      await refreshAgents();
      toast('success', isNew ? 'Agent created' : 'Agent saved', draft.name);
      setEditing(null);
      setIsNew(false);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const remove = async () => {
    if (!editing) return;
    try {
      await api.deleteAgent(editing.id);
      await refreshAgents();
      toast('info', 'Agent deleted', editing.name);
      setEditing(null);
      setConfirmDelete(false);
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const open = editing !== null || isNew;

  return (
    <>
      <div className="page-scroll">
        <PageHeader
          icon={Bot} title="Agents" subtitle="An agent is a name, a soul (instructions) and a small config: tools, MCP servers, skills, model and approval policy. New tasks pick one."
          actions={<Button variant="primary" icon={Plus} onClick={openNew} data-testid="new-agent">New agent</Button>}
        />
        <div className="page-body">
          {agents.length === 0 ? (
            <EmptyState icon={Bot} title="No agents yet" hint="Create your first agent profile." action={<Button variant="primary" icon={Plus} onClick={openNew}>New agent</Button>} />
          ) : (
            <div className="agent-grid">
              {agents.map((a) => (
                <button key={a.id} className="agent-card" onClick={() => openEdit(a)} data-testid="agent-card" data-agent-id={a.id}>
                  <div className="agent-card__top">
                    <span className="agent-card__avatar"><Bot size={17} /></span>
                    <div className="grow min0">
                      <div className="agent-card__name truncate">{a.name}</div>
                      <div className="agent-card__id mono truncate">{a.id}</div>
                    </div>
                    {a.id === 'default' && <Badge tone="accent">default</Badge>}
                  </div>
                  <div className="agent-card__desc">{a.description || 'No description'}</div>
                  <div className="agent-card__tags">
                    <Badge>{a.model ? a.model.split('/').pop() : 'task model'}</Badge>
                    <Badge tone={a.approval === 'yolo' ? 'red' : a.approval === 'ask' ? 'amber' : 'neutral'}>{a.approval ? `${a.approval}` : 'auto'}</Badge>
                    <Badge>{a.tools === 'all' ? 'all tools' : `${a.tools.length} tools`}</Badge>
                    {a.memory && <Badge tone="violet"><Brain size={10} /> memory</Badge>}
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>
      </div>

      <Modal
        open={open} onClose={() => { setEditing(null); setIsNew(false); }} width={780}
        title={isNew ? 'New agent' : `Edit agent — ${editing?.name}`}
        subtitle={isNew ? 'Agents are stored as Markdown files in ~/.salfa/agents/. Edits apply to new tasks and to tasks after “Reload context”.' : undefined}
        footer={
          <>
            {!isNew && editing?.id !== 'default' && (
              <Button variant="ghost" icon={Trash2} className="btn--danger" onClick={() => setConfirmDelete(true)}>Delete</Button>
            )}
            <span className="grow" />
            <Button variant="ghost" onClick={() => { setEditing(null); setIsNew(false); }}>Cancel</Button>
            <Button variant="primary" icon={Save} loading={saving} onClick={save} data-testid="save-agent">Save agent</Button>
          </>
        }
      >
        {error && <InlineError>{error}</InlineError>}
        {confirmDelete && (
          <div className="inline-error" style={{ flexDirection: 'column', alignItems: 'flex-start', gap: 8 }}>
            <div>Delete agent “{editing?.name}”? Tasks that used it will fall back to the default agent.</div>
            <div className="row">
              <Button variant="danger" size="sm" onClick={remove}>Yes, delete</Button>
              <Button variant="ghost" size="sm" onClick={() => setConfirmDelete(false)}>Cancel</Button>
            </div>
          </div>
        )}
        <div className="grid-2">
          <Field label="Name"><Input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} placeholder="e.g. Code Reviewer" data-testid="agent-name" /></Field>
          <Field label="Description" hint="One line shown in pickers."><Input value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.target.value })} placeholder="What is this agent for?" /></Field>
        </div>

        <Field label="Soul — persona & instructions" hint="Markdown. This is injected into the system prompt as the agent profile, frozen per task epoch.">
          <Textarea className="textarea--mono" rows={9} value={draft.soul} onChange={(e) => setDraft({ ...draft, soul: e.target.value })} placeholder="You are a careful code reviewer…" data-testid="agent-soul" />
        </Field>

        <div className="grid-3">
          <Field label="Default model" hint="Optional — otherwise the task model applies.">
            <div className="row" style={{ gap: 6 }}>
              <Select value={mProv} onChange={(e) => {
                const p = e.target.value;
                const first = p ? settings?.providers[p]?.models[0]?.id : '';
                setDraft({ ...draft, model: p ? `${p}/${first || ''}` : null });
              }} data-testid="agent-model-provider">
                <option value="">Task default</option>
                {providers.map(([pid]) => <option key={pid} value={pid}>{settings?.providers[pid]?.name || pid}</option>)}
              </Select>
              <Select value={mModel} disabled={!mProv} onChange={(e) => setDraft({ ...draft, model: mProv ? `${mProv}/${e.target.value}` : null })} data-testid="agent-model-id">
                {!mProv && <option value="">—</option>}
                {(settings?.providers[mProv]?.models || []).map((m) => <option key={m.id} value={m.id}>{m.id}</option>)}
              </Select>
            </div>
          </Field>
          <Field label="Approval default">
            <Select value={draft.approval || ''} onChange={(e) => setDraft({ ...draft, approval: e.target.value || null })}>
              <option value="">Inherit settings ({settings?.agent.approval_mode || 'auto'})</option>
              <option value="ask">Manual (ask everything)</option>
              <option value="auto">Auto (reads free, writes ask)</option>
              <option value="yolo">YOLO (approve all)</option>
            </Select>
          </Field>
          <Field label="Reasoning effort default">
            <Select value={draft.reasoning_effort || ''} onChange={(e) => setDraft({ ...draft, reasoning_effort: e.target.value || null })}>
              <option value="">Provider default</option>
              <option value="off">Off</option>
              <option value="low">Low</option>
              <option value="high">High</option>
              <option value="max">Max</option>
            </Select>
          </Field>
        </div>

        <Field label="Built-in tools" hint="shell, read_file, write_file, edit_file, ask_user, memory, skill_view.">
          <ChipSelect options={builtinTools.map((t) => ({ value: t.name, label: t.name }))} value={draft.tools} onChange={(v) => setDraft({ ...draft, tools: v })} />
        </Field>
        <Field label="MCP servers" hint={mcpServers.length ? 'MCP servers this agent may use via the salfa CLI bridge.' : 'No MCP servers configured yet (MCP page).'}>
          <ChipSelect options={mcpServers.map((m) => ({ value: m, label: m }))} value={draft.mcp_servers} onChange={(v) => setDraft({ ...draft, mcp_servers: v })} />
        </Field>
        <div className="grid-2">
          <Field label="Custom tools">
            <ChipSelect options={customTools.map((t) => ({ value: t.name, label: t.name }))} value={draft.custom_tools} onChange={(v) => setDraft({ ...draft, custom_tools: v })} />
          </Field>
          <Field label="Skills">
            <ChipSelect options={skills.map((s) => ({ value: s.name, label: s.name }))} value={draft.skills} onChange={(v) => setDraft({ ...draft, skills: v })} />
          </Field>
        </div>
        <div className="row" style={{ justifyContent: 'space-between', padding: '10px 12px', background: 'var(--panel-2)', borderRadius: 'var(--r-sm)', border: '1px solid var(--border)' }}>
          <div>
            <div style={{ fontSize: 13, fontWeight: 550 }}>Use persistent memory</div>
            <div className="muted" style={{ fontSize: 12 }}>When on, MEMORY.md + USER.md snapshots are added to this agent’s prompt.</div>
          </div>
          <Switch checked={draft.memory} onChange={(v) => setDraft({ ...draft, memory: v })} label="Use persistent memory" />
        </div>
      </Modal>
    </>
  );
}

export default AgentsPage;
