/* Tools page: built-in tools, custom tools (YAML editor + test), MCP summary. */

import { useCallback, useEffect, useState } from 'react';
import { Blocks, FlaskConical, Pencil, Plus, Save, SquareTerminal, Trash2, Wrench } from 'lucide-react';
import { api } from '../lib/api';
import { cls, parseErrorText } from '../lib/format';
import { useStore } from '../lib/store';
import type { BuiltinTool, CustomTool } from '../lib/types';
import { Badge, Button, Field, InlineError, Input, Modal, PageHeader, SectionCard, Textarea } from '../components/ui';

export function ToolsPage() {
  const meta = useStore((s) => s.meta);
  const mcpVersion = useStore((s) => s.mcpVersion);
  const openPage = useStore((s) => s.openPage);
  const toast = useStore((s) => s.toast);
  const [builtin, setBuiltin] = useState<BuiltinTool[]>([]);
  const [custom, setCustom] = useState<CustomTool[]>([]);
  const [mcpServers, setMcpServers] = useState<{ id: string; status: { ok: boolean; tools: number } }[]>([]);
  const [editing, setEditing] = useState<CustomTool | null>(null);
  const [isNew, setIsNew] = useState(false);
  const [name, setName] = useState('');
  const [yaml, setYaml] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [testArgs, setTestArgs] = useState('{}');
  const [testOut, setTestOut] = useState<{ ok: boolean; content: string } | null>(null);
  const [testing, setTesting] = useState(false);

  const load = useCallback(async () => {
    try {
      const res = await api.tools();
      setBuiltin(res.builtin.filter((t) => t.source === 'builtin'));
      setCustom(res.custom);
      setMcpServers(res.mcp_servers.map((s) => ({ id: s.id, status: { ok: s.status.ok, tools: Array.isArray(s.status.tools) ? s.status.tools.length : Number(s.status.tools || 0) } })));
    } catch (err) {
      toast('error', 'Could not load tools', parseErrorText(err));
    }
  }, [toast]);

  useEffect(() => {
    void load();
  }, [load, mcpVersion]);

  const openNew = () => {
    setEditing(null);
    setIsNew(true);
    setName('');
    setYaml(meta?.custom_tool_template || 'name: my_tool\ndescription: What it does\nargv: ["echo", "{{text}}"]\nparams:\n  type: object\n  properties:\n    text: {type: string}\n  required: [text]\n');
    setError('');
    setTestOut(null);
  };
  const openEdit = (t: CustomTool) => {
    setEditing(t);
    setIsNew(false);
    setName(t.name);
    setYaml(t.yaml || '');
    setError('');
    setTestOut(null);
  };
  const close = () => {
    setEditing(null);
    setIsNew(false);
  };

  const save = async () => {
    setError('');
    if (!name.trim()) {
      setError('Give the tool a name (lowercase letters, digits, underscores).');
      return;
    }
    setSaving(true);
    try {
      await api.saveCustomTool(name.trim(), yaml);
      toast('success', 'Custom tool saved', name.trim());
      close();
      await load();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const runTest = async () => {
    if (!editing && isNew) {
      setError('Save the tool first, then test it.');
      return;
    }
    setError('');
    let args: Record<string, unknown> = {};
    try {
      args = JSON.parse(testArgs || '{}');
    } catch (err) {
      setError(`Test arguments must be valid JSON: ${(err as Error).message}`);
      return;
    }
    setTesting(true);
    setTestOut(null);
    try {
      const res = await api.testTool(name.trim(), args);
      setTestOut({ ok: res.ok, content: res.content });
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setTesting(false);
    }
  };

  const remove = async (t: CustomTool) => {
    try {
      await api.deleteCustomTool(t.name);
      toast('info', 'Custom tool deleted', t.name);
      await load();
    } catch (err) {
      toast('error', 'Could not delete the tool', (err as Error).message);
    }
  };

  return (
    <>
      <div className="page-scroll">
        <PageHeader
          icon={Wrench} title="Tools"
          subtitle="Built-in function tools are exposed to the model as a tiny fixed schema. Custom tools and MCP servers are callable through the `salfa` CLI bridge — token-cheap and cache-stable."
        />
        <div className="page-body">
          <SectionCard
            title={<span className="row"><SquareTerminal size={14} /> Built-in tools <Badge>{builtin.length}</Badge></span>}
            description="Always available to the model as function calls (filtered per agent; web_search and web_extract follow Settings → Web access)."
          >
            <div className="tool-grid">
              {builtin.map((t) => (
                <div key={t.name} className="tool-tile" data-testid="builtin-tool" data-tool={t.name}>
                  <div className="tool-tile__head">
                    <span className="mono tool-tile__name">{t.name}</span>
                    {t.read_only && <Badge tone="green">read-only</Badge>}
                    {t.safe && <Badge tone="blue">never gated</Badge>}
                  </div>
                  <div className="tool-tile__desc">{t.description}</div>
                </div>
              ))}
            </div>
          </SectionCard>

          <SectionCard
            title={<span className="row"><Blocks size={14} /> Custom tools <Badge>{custom.length}</Badge></span>}
            description="Declarative YAML files in ~/.salfa/tools/. Any language — argv (no shell) or a shell command template with {{placeholders}}."
            actions={<Button variant="primary" icon={Plus} onClick={openNew} data-testid="new-custom-tool">New tool</Button>}
          >
            {custom.length === 0 ? (
              <div className="muted" style={{ fontSize: 12.5, padding: '6px 0' }}>
                No custom tools yet. Create one, or read the template in the editor.
              </div>
            ) : (
              <div className="tool-rows">
                {custom.map((t) => (
                  <div key={t.name} className="tool-row" data-testid="custom-tool-row" data-tool={t.name}>
                    <div className="grow min0">
                      <div className="row" style={{ gap: 6 }}>
                        <span className="mono" style={{ fontWeight: 600 }}>{t.name}</span>
                        {t.read_only && <Badge tone="green">read-only</Badge>}
                      </div>
                      <div className="muted truncate" style={{ fontSize: 12 }}>{t.description}</div>
                    </div>
                    <button className="iconbtn" title="Edit YAML" onClick={() => openEdit(t)} data-testid="edit-custom-tool"><Pencil size={14} /></button>
                    <button className="iconbtn iconbtn--danger" title="Delete tool" onClick={() => remove(t)}><Trash2 size={14} /></button>
                  </div>
                ))}
              </div>
            )}
          </SectionCard>

          <SectionCard
            title={`MCP servers (${mcpServers.length})`}
            description="Tools from connected MCP servers appear in `salfa tool list` and the CLI bridge."
            actions={<Button variant="secondary" size="sm" onClick={() => openPage('mcp')}>Manage MCP servers</Button>}
          >
            {mcpServers.length === 0 ? (
              <div className="muted" style={{ fontSize: 12.5 }}>No MCP servers configured.</div>
            ) : (
              <div className="row row--wrap">
                {mcpServers.map((s) => (
                  <span key={s.id} className={cls('badge', s.status.ok ? 'badge--green' : 'badge--neutral')}>{s.id}{s.status.ok ? ` · ${s.status.tools} tools` : ' · offline'}</span>
                ))}
              </div>
            )}
          </SectionCard>
        </div>
      </div>

      <Modal
        open={isNew || !!editing} onClose={close} width={780}
        title={isNew ? 'New custom tool' : `Edit tool — ${editing?.name}`}
        subtitle="YAML definition. params is a JSON Schema object; placeholders like {{name}} are substituted into argv (unquoted) or command (shell-quoted)."
        footer={<><Button variant="ghost" onClick={close}>Cancel</Button><Button variant="primary" icon={Save} loading={saving} onClick={save} data-testid="save-custom-tool">Save tool</Button></>}
      >
        {error && <InlineError>{error}</InlineError>}
        <Field label="Name"><Input className="mono" value={name} disabled={!isNew} onChange={(e) => setName(e.target.value)} placeholder="word_count" data-testid="custom-tool-name" /></Field>
        <Field label="Definition (YAML)">
          <Textarea className="textarea--mono" rows={15} value={yaml} onChange={(e) => setYaml(e.target.value)} spellCheck={false} data-testid="custom-tool-yaml" />
        </Field>
        <div className="tool-test">
          <div className="row" style={{ marginBottom: 8 }}>
            <FlaskConical size={14} className="muted" />
            <span style={{ fontWeight: 600, fontSize: 12.5 }}>Test run</span>
            <span className="muted" style={{ fontSize: 12 }}>runs in your home directory</span>
          </div>
          <div className="row" style={{ alignItems: 'flex-start' }}>
            <Textarea className="textarea--mono grow" rows={2} value={testArgs} onChange={(e) => setTestArgs(e.target.value)} placeholder='{"path": "README.md"}' data-testid="custom-tool-test-args" />
            <Button variant="secondary" icon={FlaskConical} loading={testing} onClick={runTest} data-testid="custom-tool-test-run">Run</Button>
          </div>
          {testOut && (
            <pre className={cls('tool-test__out', !testOut.ok && 'is-error')} data-testid="custom-tool-test-output">{testOut.content}</pre>
          )}
        </div>
      </Modal>
    </>
  );
}

export default ToolsPage;
