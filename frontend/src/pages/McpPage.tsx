/* MCP page: manage MCP servers (stdio / streamable HTTP), test connections, inspect tools. */

import { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, Pencil, Plug, Plus, Trash2, XCircle, Zap } from 'lucide-react';
import { api } from '../lib/api';
import { cls, parseErrorText, relativeTime } from '../lib/format';
import { useStore } from '../lib/store';
import type { McpServerView, McpTool } from '../lib/types';
import { Badge, Button, Field, InlineError, Input, Modal, PageHeader, Select, Switch, Textarea } from '../components/ui';

interface Draft {
  id: string;
  isNew: boolean;
  name: string; enabled: boolean; transport: 'stdio' | 'http'; command: string; args: string;
  env: string; url: string; headers: string; timeout_s: number;
}

const emptyDraft = (): Draft => ({ id: '', isNew: true, name: '', enabled: true, transport: 'stdio', command: '', args: '', env: '', url: '', headers: '', timeout_s: 60 });

function toDraft(s: McpServerView): Draft {
  const c = s.config;
  return {
    id: s.id, isNew: false, name: c.name || s.id, enabled: c.enabled, transport: c.transport, command: c.command,
    args: (c.args || []).join('\n'), env: Object.entries(c.env || {}).map(([k, v]) => `${k}=${v}`).join('\n'),
    url: c.url || '', headers: Object.entries(c.headers || {}).map(([k, v]) => `${k}: ${v}`).join('\n'), timeout_s: c.timeout_s || 60,
  };
}

function parseEnv(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of text.split('\n')) {
    const t = line.trim();
    if (!t || t.startsWith('#') || !t.includes('=')) continue;
    const i = t.indexOf('=');
    out[t.slice(0, i).trim()] = t.slice(i + 1).trim();
  }
  return out;
}
function parseHeaders(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of text.split('\n')) {
    const t = line.trim();
    if (!t || t.startsWith('#') || !t.includes(':')) continue;
    const i = t.indexOf(':');
    out[t.slice(0, i).trim()] = t.slice(i + 1).trim();
  }
  return out;
}

export function McpPage() {
  const mcpVersion = useStore((s) => s.mcpVersion);
  const toast = useStore((s) => s.toast);
  const [servers, setServers] = useState<McpServerView[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await api.mcp();
      setServers(res.servers);
      setLoaded(true);
    } catch (err) {
      toast('error', 'Could not load MCP servers', parseErrorText(err));
    }
  }, [toast]);

  useEffect(() => {
    void load();
  }, [load, mcpVersion]);

  const openNew = () => {
    setDraft(emptyDraft());
    setError('');
  };
  const openEdit = (s: McpServerView) => {
    setDraft(toDraft(s));
    setError('');
  };

  const save = async () => {
    if (!draft) return;
    setError('');
    const id = draft.id.trim().toLowerCase();
    if (!/^[a-z0-9][a-z0-9_-]{0,39}$/.test(id)) {
      setError('Server id must be lowercase letters, digits, "-" or "_" (max 40 chars).');
      return;
    }
    if (draft.transport === 'stdio' && !draft.command.trim()) {
      setError('stdio servers need a command (e.g. npx, uvx, python).');
      return;
    }
    if (draft.transport === 'http' && !draft.url.trim()) {
      setError('HTTP servers need a URL.');
      return;
    }
    setSaving(true);
    try {
      const cfg: Record<string, unknown> = {
        name: draft.name.trim() || id, enabled: draft.enabled, transport: draft.transport,
        command: draft.transport === 'stdio' ? draft.command.trim() : '',
        args: draft.transport === 'stdio' ? draft.args.split('\n').map((s) => s.trim()).filter(Boolean) : [],
        env: parseEnv(draft.env),
        url: draft.transport === 'http' ? draft.url.trim() : '',
        headers: draft.transport === 'http' ? parseHeaders(draft.headers) : {},
        timeout_s: Number(draft.timeout_s) || 60,
      };
      await api.saveMcp(id, cfg);
      toast('success', 'MCP server saved', id);
      setDraft(null);
      await load();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const test = async (id: string) => {
    setTestingId(id);
    try {
      const res = await api.testMcp(id);
      if (res.ok) toast('success', `${id}: ${res.message}`, `${res.latency_ms} ms`);
      else toast('error', `${id} failed to connect`, res.message);
      await load();
    } catch (err) {
      toast('error', 'Test failed', (err as Error).message);
    } finally {
      setTestingId(null);
    }
  };

  const remove = async (id: string) => {
    try {
      await api.deleteMcp(id);
      toast('info', 'MCP server removed', id);
      setConfirmDelete(null);
      await load();
    } catch (err) {
      toast('error', 'Could not remove the server', (err as Error).message);
    }
  };

  return (
    <>
      <div className="page-scroll">
        <PageHeader
          icon={Plug} title="MCP servers"
          subtitle="Connect Model Context Protocol servers (stdio or streamable HTTP). Their tools become available to agents through `salfa tool list` / `salfa tool call` — and each call respects your approval mode."
          actions={<Button variant="primary" icon={Plus} onClick={openNew} data-testid="new-mcp-server">Add server</Button>}
        />
        <div className="page-body">
          {!loaded && <div className="muted">Loading…</div>}
          {loaded && servers.length === 0 && (
            <div className="card" style={{ padding: 26, textAlign: 'center' }}>
              <Plug size={26} className="muted" style={{ marginBottom: 8 }} />
              <div style={{ fontWeight: 600 }}>No MCP servers yet</div>
              <div className="muted" style={{ fontSize: 12.5, marginTop: 4 }}>Add one, test the connection, then agents can call its tools from their shell.</div>
            </div>
          )}
          {servers.map((s) => {
            const tools: McpTool[] = Array.isArray(s.status.tools) ? s.status.tools : [];
            return (
              <div key={s.id} className="mcp-card" data-testid="mcp-card" data-server={s.id}>
                <div className="mcp-card__head">
                  <span className={cls('mcp-card__dot', s.status.ok ? 'is-on' : s.status.error ? 'is-err' : '')} />
                  <div className="grow min0">
                    <div className="row" style={{ gap: 8 }}>
                      <span className="mcp-card__name">{s.config.name || s.id}</span>
                      <span className="mono muted" style={{ fontSize: 11.5 }}>{s.id}</span>
                      <Badge tone={s.config.transport === 'http' ? 'blue' : 'violet'}>{s.config.transport}</Badge>
                      {!s.config.enabled && <Badge>disabled</Badge>}
                    </div>
                    <div className="mcp-card__cmd mono truncate">{s.config.transport === 'http' ? s.config.url : `${s.config.command} ${(s.config.args || []).join(' ')}`}</div>
                  </div>
                  <div className="row" style={{ gap: 4 }}>
                    <Button size="sm" variant="secondary" icon={Zap} loading={testingId === s.id} onClick={() => test(s.id)} data-testid="mcp-test">Test</Button>
                    <button className="iconbtn" title="Edit" onClick={() => openEdit(s)} data-testid="mcp-edit"><Pencil size={14} /></button>
                    <button className="iconbtn iconbtn--danger" title="Remove" onClick={() => setConfirmDelete(s.id)}><Trash2 size={14} /></button>
                  </div>
                </div>
                {s.status.error && s.status.error !== null && !s.status.ok && (
                  <div className="mcp-card__err"><InlineError>{s.status.error}</InlineError></div>
                )}
                {s.status.ok && (
                  <div className="mcp-card__tools">
                    <div className="mcp-card__toolshead">
                      {s.status.checked_at ? <span className="muted" style={{ fontSize: 11.5 }}>Last checked {relativeTime(s.status.checked_at)} · </span> : null}
                      {tools.length} tool{tools.length === 1 ? '' : 's'} available
                    </div>
                    <div className="mcp-tools">
                      {tools.map((t) => (
                        <span key={t.name} className="mcp-tool" title={t.description || t.name}>
                          {t.read_only ? <CheckCircle2 size={12} className="muted" /> : <XCircle size={12} className="muted" />}
                          <span className="mono">{t.name}</span>
                          <span className="muted truncate">{t.description}</span>
                        </span>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            );
          })}
          <div className="muted" style={{ fontSize: 12, lineHeight: 1.55 }}>
            Tips: stdio examples — <span className="mono">npx -y @modelcontextprotocol/server-filesystem /path</span>. MCP tools always ask for approval in Auto mode — a server's readOnlyHint annotation is not trusted. Restarting a server is automatic per call; tool lists are cached for two minutes.
          </div>
        </div>
      </div>

      <Modal
        open={!!draft} onClose={() => setDraft(null)} width={640}
        title={draft?.isNew ? 'Add MCP server' : `Edit MCP server — ${draft?.id}`}
        subtitle="Stored in ~/.salfa/config.yaml under mcp_servers."
        footer={<><Button variant="ghost" onClick={() => setDraft(null)}>Cancel</Button><Button variant="primary" loading={saving} onClick={save} data-testid="save-mcp-server">Save server</Button></>}
      >
        {error && <InlineError>{error}</InlineError>}
        {draft && (
          <>
            <div className="grid-2">
              <Field label="Server id" hint="Used in tool names: mcp.<id>.<tool>."><Input className="mono" value={draft.id} disabled={!draft.isNew} onChange={(e) => setDraft({ ...draft, id: e.target.value })} placeholder="github" data-testid="mcp-id" /></Field>
              <Field label="Display name"><Input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} placeholder="GitHub MCP" /></Field>
            </div>
            <div className="grid-3">
              <Field label="Transport">
                <Select value={draft.transport} onChange={(e) => setDraft({ ...draft, transport: e.target.value as 'stdio' | 'http' })} data-testid="mcp-transport">
                  <option value="stdio">stdio (local process)</option>
                  <option value="http">Streamable HTTP</option>
                </Select>
              </Field>
              <Field label="Timeout (seconds)"><Input type="number" min={5} value={draft.timeout_s} onChange={(e) => setDraft({ ...draft, timeout_s: Number(e.target.value) })} /></Field>
              <Field label="Enabled"><div style={{ paddingTop: 6 }}><Switch checked={draft.enabled} onChange={(v) => setDraft({ ...draft, enabled: v })} label="Enabled" /></div></Field>
            </div>
            {draft.transport === 'stdio' ? (
              <>
                <Field label="Command" hint="Executable on the backend host — e.g. npx, uvx, python, node."><Input className="mono" value={draft.command} onChange={(e) => setDraft({ ...draft, command: e.target.value })} placeholder="npx" data-testid="mcp-command" /></Field>
                <Field label="Arguments (one per line)"><Textarea className="textarea--mono" rows={3} value={draft.args} onChange={(e) => setDraft({ ...draft, args: e.target.value })} placeholder={'-y\n@modelcontextprotocol/server-filesystem\n/home/you/project'} data-testid="mcp-args" /></Field>
                <Field label="Environment (KEY=value per line, optional)"><Textarea className="textarea--mono" rows={2} value={draft.env} onChange={(e) => setDraft({ ...draft, env: e.target.value })} placeholder="GITHUB_TOKEN=..." /></Field>
              </>
            ) : (
              <>
                <Field label="URL"><Input className="mono" value={draft.url} onChange={(e) => setDraft({ ...draft, url: e.target.value })} placeholder="https://example.com/mcp" data-testid="mcp-url" /></Field>
                <Field label="Headers (Name: value per line, optional)"><Textarea className="textarea--mono" rows={2} value={draft.headers} onChange={(e) => setDraft({ ...draft, headers: e.target.value })} placeholder="Authorization: Bearer ..." /></Field>
              </>
            )}
          </>
        )}
      </Modal>

      <Modal open={!!confirmDelete} onClose={() => setConfirmDelete(null)} title="Remove this MCP server?" width={420}
        footer={<><Button variant="ghost" onClick={() => setConfirmDelete(null)}>Cancel</Button><Button variant="danger" onClick={() => confirmDelete && remove(confirmDelete)}>Remove server</Button></>}
      >
        <div className="muted" style={{ fontSize: 12.5 }}>Agents will lose access to <span className="mono">mcp.{confirmDelete}.…</span> tools. You can add the server again later.</div>
      </Modal>
    </>
  );
}

export default McpPage;
