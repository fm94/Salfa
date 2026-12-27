/* New task dialog: agent + working directory + provider + model + approval mode. */

import { useEffect, useMemo, useState } from 'react';
import { Bot, FolderOpen, FolderPlus, Play, X } from 'lucide-react';
import { api } from '../lib/api';
import { shortModel, shortenPath } from '../lib/format';
import { useStore } from '../lib/store';
import type { Agent, ApprovalMode } from '../lib/types';
import { Button, Field, InlineError, Input, Modal, Segmented, Select } from './ui';
import { DirBrowser } from './DirBrowser';

export function NewTaskDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const settings = useStore((s) => s.settings);
  const agents = useStore((s) => s.agents);
  const meta = useStore((s) => s.meta);
  const createTask = useStore((s) => s.createTask);
  const openPage = useStore((s) => s.openPage);

  const [agentId, setAgentId] = useState('default');
  const [workdir, setWorkdir] = useState('');
  const [extraDirs, setExtraDirs] = useState<string[]>([]);
  const [extraInput, setExtraInput] = useState('');
  const [browseTarget, setBrowseTarget] = useState<'primary' | 'extra'>('primary');
  const [providerId, setProviderId] = useState('');
  const [model, setModel] = useState('');
  const [effort, setEffort] = useState('');
  const [approval, setApproval] = useState<ApprovalMode>('auto');
  const [title, setTitle] = useState('');
  const [browsing, setBrowsing] = useState(false);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState('');
  const [recent, setRecent] = useState<string[]>([]);

  const providers = useMemo(() => Object.entries(settings?.providers || {}).filter(([, p]) => p.enabled), [settings]);

  const resetForAgent = (agent: Agent | undefined, provs = providers) => {
    let pid = settings?.model.provider || provs[0]?.[0] || '';
    let mid = settings?.model.model || '';
    if (agent?.model && agent.model.includes('/')) {
      const [ap, am] = [agent.model.slice(0, agent.model.indexOf('/')), agent.model.slice(agent.model.indexOf('/') + 1)];
      const p = provs.find(([id]) => id === ap);
      if (p && p[1].models.some((m) => m.id === am)) {
        pid = ap;
        mid = am;
      }
    }
    if (pid && provs.length) {
      const p = provs.find(([id]) => id === pid);
      if (p && !p[1].models.some((m) => m.id === mid)) mid = p[1].models[0]?.id || '';
    }
    setProviderId(pid);
    setModel(mid);
  };

  useEffect(() => {
    if (!open) return;
    setError('');
    const agent = agents.find((a) => a.id === agentId) || agents[0];
    if (agent) {
      setAgentId(agent.id);
      resetForAgent(agent);
      setApproval((agent.approval as ApprovalMode) || settings?.agent.approval_mode || 'auto');
    } else {
      setApproval(settings?.agent.approval_mode || 'auto');
      resetForAgent(undefined);
    }
    setWorkdir((w) => w || '');
    api.recentDirs().then((r) => setRecent(r.recent)).catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const addExtraDir = (raw: string) => {
    const path = raw.trim();
    if (!path) return;
    const norm = path.replace(/\/+$/, '');
    if (norm === workdir.trim().replace(/\/+$/, '')) {
      setError('That folder is already the primary working directory.');
      return;
    }
    if (extraDirs.includes(norm)) return;
    setExtraDirs((cur) => [...cur, norm]);
    setExtraInput('');
    setError('');
  };
  const removeExtraDir = (path: string) => setExtraDirs((cur) => cur.filter((p) => p !== path));

  const currentProvider = settings?.providers[providerId];
  const models = currentProvider?.models || [];
  const canCreate = !!workdir.trim() && !!providerId && !!model && !creating;

  const submit = async () => {
    setError('');
    if (!workdir.trim()) {
      setError('Pick a working directory.');
      return;
    }
    setCreating(true);
    const task = await createTask({
      agent_id: agentId,
      workdir: workdir.trim(),
      ...(extraDirs.length ? { extra_dirs: extraDirs } : {}),
      provider_id: providerId,
      model,
      reasoning_effort: effort || null,
      approval_mode: approval,
      ...(title.trim() ? { title: title.trim() } : {}),
    });
    setCreating(false);
    if (task) {
      setTitle('');
      setWorkdir('');
      setExtraDirs([]);
      setExtraInput('');
      onClose();
    }
  };

  const onAgentChange = (id: string) => {
    setAgentId(id);
    const agent = agents.find((a) => a.id === id);
    resetForAgent(agent);
    if (agent?.approval) setApproval(agent.approval as ApprovalMode);
  };

  return (
    <>
      <Modal
        open={open} onClose={onClose} title="New task" subtitle="Start a fresh agent session in a project folder." width={560}
        footer={
          <>
            <Button variant="ghost" onClick={onClose}>Cancel</Button>
            <Button variant="primary" icon={Play} loading={creating} disabled={!canCreate} onClick={submit} data-testid="create-task">
              Start task
            </Button>
          </>
        }
      >
        {error && <InlineError>{error}</InlineError>}
        {providers.length === 0 && (
          <div className="inline-warn" style={{ flexDirection: 'column', alignItems: 'flex-start', gap: 8 }}>
            <div>No provider is configured yet. Add one (e.g. the CommandCode preset) to pick a model.</div>
            <Button variant="primary" size="sm" onClick={() => { onClose(); openPage('settings', 'providers'); }}>Open Providers settings</Button>
          </div>
        )}

        <div className="grid-2">
          <Field label="Agent">
            <Select value={agentId} onChange={(e) => onAgentChange(e.target.value)} data-testid="new-task-agent">
              {agents.length === 0 && <option value="default">Default</option>}
              {agents.map((a) => (
                <option key={a.id} value={a.id}>{a.name}{a.description ? ` — ${a.description}` : ''}</option>
              ))}
            </Select>
          </Field>
          <Field label="Approval mode" hint={approval === 'ask' ? 'Every side-effect action asks first.' : approval === 'auto' ? 'Reads run freely; edits & commands ask.' : 'Everything is auto-approved.'}>
            <Segmented<ApprovalMode>
              size="md"
              value={approval}
              onChange={setApproval}
              options={[{ value: 'ask', label: 'Manual' }, { value: 'auto', label: 'Auto' }, { value: 'yolo', label: 'YOLO' }]}
            />
          </Field>
        </div>

        <Field label="Working directory" hint="The agent works inside this folder. Git repos get per-hunk change review against the start state.">
          <div className="row">
            <Input
              className="grow mono" placeholder="/home/you/projects/my-app" value={workdir}
              onChange={(e) => setWorkdir(e.target.value)} data-testid="new-task-workdir"
            />
            <Button variant="secondary" icon={FolderOpen} onClick={() => { setBrowseTarget('primary'); setBrowsing(true); }}>Browse…</Button>
          </div>
        </Field>
        {recent.length > 0 && (
          <div className="row row--wrap" style={{ gap: 6, marginTop: -6 }}>
            {recent.slice(0, 5).map((r) => (
              <button key={r} type="button" className="btn btn--ghost btn--xs" onClick={() => setWorkdir(r)} title={r}>
                <FolderOpen size={12} />{shortenPath(r, 28)}
              </button>
            ))}
          </div>
        )}

        <Field label="Workspace folders (optional)" hint="Add other projects like a VS Code multi-root workspace — they are listed in the agent's context and browsable in the Files tab.">
          {extraDirs.length > 0 && (
            <div className="wsextra" data-testid="extra-dirs">
              {extraDirs.map((d) => (
                <span key={d} className="wsextra__chip" title={d} data-testid="extra-dir-chip">
                  <FolderPlus size={12} />
                  <span className="mono truncate">{d}</span>
                  <button type="button" className="iconbtn" title="Remove folder" onClick={() => removeExtraDir(d)} data-testid="remove-extra-dir"><X size={11} /></button>
                </span>
              ))}
            </div>
          )}
          <div className="row">
            <Input
              className="grow mono" placeholder="/path/to/another/project" value={extraInput}
              onChange={(e) => setExtraInput(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addExtraDir(extraInput); } }}
              data-testid="new-task-extra-input"
            />
            <Button variant="secondary" icon={FolderPlus} onClick={() => addExtraDir(extraInput)} data-testid="add-extra-dir">Add</Button>
            <Button variant="secondary" icon={FolderOpen} onClick={() => { setBrowseTarget('extra'); setBrowsing(true); }} data-testid="browse-extra-dir">Browse…</Button>
          </div>
        </Field>

        <div className="grid-2">
          <Field label="Provider">
            <Select
              value={providerId}
              onChange={(e) => {
                const pid = e.target.value;
                setProviderId(pid);
                const p = settings?.providers[pid];
                setModel(p?.models[0]?.id || '');
              }}
              data-testid="new-task-provider"
            >
              {providers.map(([id, p]) => <option key={id} value={id}>{p.name || id}</option>)}
            </Select>
          </Field>
          <Field label="Model">
            <Select value={model} onChange={(e) => setModel(e.target.value)} data-testid="new-task-model">
              {models.length === 0 && <option value="">No models configured</option>}
              {models.map((m) => <option key={m.id} value={m.id}>{m.id}</option>)}
            </Select>
          </Field>
        </div>

        <div className="grid-2">
          <Field label="Reasoning effort" hint="Reasoning models only; “Model default” leaves it to the provider.">
            <Select value={effort} onChange={(e) => setEffort(e.target.value)}>
              <option value="">Model default</option>
              <option value="off">Off</option>
              <option value="low">Low</option>
              <option value="high">High</option>
              <option value="max">Max</option>
            </Select>
          </Field>
          <Field label="Title (optional)" hint="Leave empty and Salfa names the task from your first message.">
            <Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Auto" maxLength={120} />
          </Field>
        </div>

        <div className="newtask__summary">
          <Bot size={14} />
          <span>
            {agents.find((a) => a.id === agentId)?.description || 'General-purpose agent'}
            {model ? <> · <b>{shortModel(model)}</b></> : null}
          </span>
        </div>
      </Modal>

      <DirBrowser
        open={browsing} onClose={() => setBrowsing(false)}
        onSelect={(p) => {
          if (browseTarget === 'extra') addExtraDir(p);
          else setWorkdir(p);
          setBrowsing(false);
        }}
        initialPath={meta?.home ? undefined : undefined} title={browseTarget === 'extra' ? 'Add a workspace folder' : 'Choose the working directory'}
      />
    </>
  );
}
