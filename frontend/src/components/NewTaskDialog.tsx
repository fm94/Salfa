/* New task dialog: server + agent + workspace folders + provider/model + approval mode.
 * The dialog loads settings, agents, directories and recent folders from the selected server;
 * creating a task on another server switches the default server to it and opens the task. */

import { useEffect, useMemo, useState } from 'react';
import { Bot, FolderOpen, FolderPlus, Play, X } from 'lucide-react';
import { api, apiFor, type ApiTarget } from '../lib/api';
import { shortModel, shortenPath } from '../lib/format';
import { useStore } from '../lib/store';
import { serverHost } from '../lib/servers';
import type { Agent, ApprovalMode, SettingsData } from '../lib/types';
import { Button, Field, InlineError, Input, Modal, Segmented, Select } from './ui';
import { DirBrowser } from './DirBrowser';

interface ServerCtx {
  serverId: string;
  settings: SettingsData | null;
  agents: Agent[];
  recent: string[];
  loading: boolean;
  error: string;
}

export function NewTaskDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const storeSettings = useStore((s) => s.settings);
  const storeAgents = useStore((s) => s.agents);
  const servers = useStore((s) => s.servers);
  const activeServerId = useStore((s) => s.activeServerId);
  const createTaskOnServer = useStore((s) => s.createTaskOnServer);
  const openPage = useStore((s) => s.openPage);

  const [serverId, setServerId] = useState(activeServerId);
  const [ctx, setCtx] = useState<ServerCtx>({ serverId: '', settings: null, agents: [], recent: [], loading: false, error: '' });
  const [agentId, setAgentId] = useState('default');
  // Workspace = the folders the task works across (no parent folder). The first folder is the
  // main one for relative paths/change tracking; the rest are extra roots.
  const [folders, setFolders] = useState<string[]>([]);
  const [folderInput, setFolderInput] = useState('');
  const [providerId, setProviderId] = useState('');
  const [model, setModel] = useState('');
  const [effort, setEffort] = useState('');
  const [approval, setApproval] = useState<ApprovalMode>('auto');
  const [subagents, setSubagents] = useState(true);
  const [title, setTitle] = useState('');
  const [browsing, setBrowsing] = useState(false);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState('');

  const selectedProfile = servers.find((s) => s.id === serverId);
  const target: ApiTarget | undefined = serverId !== activeServerId && selectedProfile
    ? { baseUrl: selectedProfile.baseUrl, token: selectedProfile.token }
    : undefined;

  const providers = useMemo(() => Object.entries(ctx.settings?.providers || {}).filter(([, p]) => p.enabled), [ctx.settings]);

  const resetForAgent = (agent: Agent | undefined, settings: SettingsData | null) => {
    const provs = Object.entries(settings?.providers || {}).filter(([, p]) => p.enabled);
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

  const applyDefaults = (agents: Agent[], settings: SettingsData | null) => {
    const agent = agents[0];
    setAgentId(agent?.id || 'default');
    resetForAgent(agent, settings);
    setApproval((agent?.approval as ApprovalMode) || settings?.agent.approval_mode || 'auto');
    setSubagents(settings?.subagents?.enabled !== false);
  };

  useEffect(() => {
    if (!open) return;
    setError('');
    setTitle('');
    setFolders([]);
    setFolderInput('');
    setBrowsing(false);
    setServerId(activeServerId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // Load the selected server's settings + agents + recent folders (the active server reuses
  // the store's loaded copies so the dialog opens instantly).
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setError('');
    setFolders([]);
    setFolderInput('');
    if (serverId === activeServerId) {
      setCtx({ serverId, settings: storeSettings, agents: storeAgents, recent: [], loading: false, error: '' });
      applyDefaults(storeAgents, storeSettings);
      api.recentDirs()
        .then((r) => { if (!cancelled) setCtx((c) => (c.serverId === serverId ? { ...c, recent: r.recent || [] } : c)); })
        .catch(() => undefined);
    } else {
      const profile = servers.find((s) => s.id === serverId);
      if (!profile || !profile.token) {
        setCtx({ serverId, settings: null, agents: [], recent: [], loading: false, error: 'This server has no access token — add it in Settings → Backend.' });
        return;
      }
      setCtx({ serverId, settings: null, agents: [], recent: [], loading: true, error: '' });
      const client = apiFor(profile);
      Promise.all([client.getSettings(), client.agents(), client.recentDirs()])
        .then(([settings, agentsRes, recentRes]) => {
          if (cancelled) return;
          setCtx({ serverId, settings, agents: agentsRes.agents, recent: recentRes.recent || [], loading: false, error: '' });
          applyDefaults(agentsRes.agents, settings);
        })
        .catch((err) => {
          if (cancelled) return;
          setCtx({ serverId, settings: null, agents: [], recent: [], loading: false, error: (err as Error).message });
        });
    }
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, serverId, activeServerId]);

  const normPath = (raw: string) => raw.trim().replace(/\/+$/, '');
  const addFolder = (raw: string) => {
    const path = normPath(raw);
    if (!path) return;
    if (folders.some((f) => normPath(f) === path)) {
      setFolderInput('');
      return;
    }
    setFolders((cur) => [...cur, path]);
    setFolderInput('');
    setError('');
  };
  const removeFolder = (path: string) => setFolders((cur) => cur.filter((p) => p !== path));
  // The text currently in the input counts as a folder too, so "paste path → Start task" works.
  const allFolders = (): string[] => {
    const list = [...folders];
    const typed = normPath(folderInput);
    if (typed && !list.some((f) => normPath(f) === typed)) list.push(typed);
    return list;
  };

  const currentProvider = ctx.settings?.providers[providerId];
  const models = currentProvider?.models || [];
  const canCreate = allFolders().length > 0 && !!providerId && !!model && !creating && !ctx.loading && !ctx.error;

  const submit = async () => {
    setError('');
    const all = allFolders();
    if (all.length === 0) {
      setError('Add at least one workspace folder.');
      return;
    }
    setCreating(true);
    const task = await createTaskOnServer(serverId, {
      agent_id: agentId,
      workdir: all[0],
      ...(all.length > 1 ? { extra_dirs: all.slice(1) } : {}),
      provider_id: providerId,
      model,
      reasoning_effort: effort || null,
      approval_mode: approval,
      subagents_enabled: subagents,
      ...(title.trim() ? { title: title.trim() } : {}),
    });
    setCreating(false);
    if (task) {
      setTitle('');
      setFolders([]);
      setFolderInput('');
      onClose();
    }
  };

  const onAgentChange = (id: string) => {
    setAgentId(id);
    const agent = ctx.agents.find((a) => a.id === id);
    resetForAgent(agent, ctx.settings);
    if (agent?.approval) setApproval(agent.approval as ApprovalMode);
  };

  return (
    <>
      <Modal
        open={open} onClose={onClose} title="New task" subtitle="Start a fresh agent session in one or more project folders." width={560}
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

        <Field
          label="Server"
          hint={
            serverId === activeServerId
              ? `The task runs on the default server (${selectedProfile?.name || 'local'}).`
              : `The task will be created on ${selectedProfile?.name} (${selectedProfile ? serverHost(selectedProfile) : 'remote'}) and Salfa will switch to that server to open it.`
          }
        >
          <Select value={serverId} onChange={(e) => setServerId(e.target.value)} data-testid="new-task-server">
            {servers.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}{s.isLocal ? ' (local)' : ` — ${serverHost(s)}`}{s.status === 'offline' ? ' · offline' : ''}
              </option>
            ))}
          </Select>
        </Field>

        {ctx.loading && (
          <div className="muted" style={{ fontSize: 12 }} data-testid="new-task-server-loading">
            Loading folders, agents and providers from {selectedProfile?.name || 'server'}…
          </div>
        )}
        {ctx.error && <InlineError>{ctx.error}</InlineError>}
        {!ctx.loading && ctx.settings && providers.length === 0 && (
          <div className="inline-warn" style={{ flexDirection: 'column', alignItems: 'flex-start', gap: 8 }}>
            <div>No provider is configured yet{serverId !== activeServerId ? ` on ${selectedProfile?.name}` : ''}. Add one (e.g. the CommandCode preset) to pick a model.</div>
            {serverId === activeServerId && (
              <Button variant="primary" size="sm" onClick={() => { onClose(); openPage('settings', 'providers'); }}>Open Providers settings</Button>
            )}
          </div>
        )}

        <div className="grid-2">
          <Field label="Agent">
            <Select value={agentId} onChange={(e) => onAgentChange(e.target.value)} data-testid="new-task-agent" disabled={ctx.loading || !!ctx.error}>
              {ctx.agents.length === 0 && <option value="default">Default</option>}
              {ctx.agents.map((a) => (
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

        <Field
          label="Workspace folders"
          hint={`The project folders this task works across on ${selectedProfile?.name || 'the server'} — add one folder per repo. There is no parent folder: every folder you add is a workspace root. The first folder is the main one for relative paths, standards and change tracking; all folders are listed in the agent's context, searchable and browsable in the Files tab.`}
        >
          {folders.length > 0 && (
            <div className="wsextra" data-testid="workspace-folders">
              {folders.map((d, i) => (
                <span key={d} className="wsextra__chip" title={i === 0 ? `${d}\n(main folder)` : d} data-testid="workspace-folder-chip">
                  <FolderPlus size={12} />
                  <span className="mono truncate">{d}</span>
                  {i === 0 && <span className="wsextra__tag" title="Main folder: relative paths, change tracking, project standards">main</span>}
                  <button type="button" className="iconbtn" title="Remove folder" onClick={() => removeFolder(d)} data-testid="remove-workspace-folder"><X size={11} /></button>
                </span>
              ))}
            </div>
          )}
          <div className="row">
            <Input
              className="grow mono" placeholder="/path/to/project" value={folderInput}
              onChange={(e) => setFolderInput(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addFolder(folderInput); } }}
              data-testid="new-task-workdir"
            />
            <Button variant="secondary" icon={FolderPlus} onClick={() => addFolder(folderInput)} data-testid="add-workspace-folder">Add folder</Button>
            <Button variant="secondary" icon={FolderOpen} onClick={() => setBrowsing(true)} disabled={ctx.loading || !!ctx.error} data-testid="browse-workspace-folder">Browse…</Button>
          </div>
        </Field>
        {ctx.recent.length > 0 && (
          <div className="row row--wrap" style={{ gap: 6, marginTop: -6 }}>
            {ctx.recent.slice(0, 5).map((r) => (
              <button key={r} type="button" className="btn btn--ghost btn--xs" onClick={() => addFolder(r)} title={`Add ${r} to the workspace`} data-testid="recent-dir-chip">
                <FolderOpen size={12} />{shortenPath(r, 28)}
              </button>
            ))}
          </div>
        )}

        <div className="grid-2">
          <Field label="Provider">
            <Select
              value={providerId}
              onChange={(e) => {
                const pid = e.target.value;
                setProviderId(pid);
                const p = ctx.settings?.providers[pid];
                setModel(p?.models[0]?.id || '');
              }}
              data-testid="new-task-provider"
              disabled={ctx.loading || !!ctx.error}
            >
              {providers.map(([id, p]) => <option key={id} value={id}>{p.name || id}</option>)}
            </Select>
          </Field>
          <Field label="Model">
            <Select value={model} onChange={(e) => setModel(e.target.value)} data-testid="new-task-model" disabled={ctx.loading || !!ctx.error}>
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

        <div className="field">
          <span className="field__label">Subagents</span>
          <label className="newtask__check">
            <input
              type="checkbox"
              checked={subagents}
              disabled={ctx.loading || !!ctx.error || ctx.settings?.subagents?.enabled === false}
              onChange={(e) => setSubagents(e.target.checked)}
              data-testid="new-task-subagents"
            />
            <span>
              <b>Enable subagents</b>
              <span>
                Let the main agent delegate self-contained work to fresh parallel subagents that report back a concise result.
                {' '}Up to {ctx.settings?.subagents?.max_parallel ?? 3} run at once{ctx.settings?.subagents?.enabled === false ? ' (disabled in Settings → Subagents).' : ' (adjust in Settings → Subagents).'}
              </span>
            </span>
          </label>
        </div>

        <div className="newtask__summary">
          <Bot size={14} />
          <span>
            {ctx.agents.find((a) => a.id === agentId)?.description || 'General-purpose agent'}
            {model ? <> · <b>{shortModel(model)}</b></> : null}
            {selectedProfile ? <> · <b>{selectedProfile.name}</b></> : null}
          </span>
        </div>
      </Modal>

      <DirBrowser
        open={browsing} onClose={() => setBrowsing(false)}
        onSelect={(p) => {
          addFolder(p);
          setBrowsing(false);
        }}
        target={target}
        title={target && selectedProfile ? `Add a workspace folder on ${selectedProfile.name}` : 'Add a workspace folder'}
      />
    </>
  );
}
