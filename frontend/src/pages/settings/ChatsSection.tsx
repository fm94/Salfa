/* Settings → Chats: pick the tools available to complex chats (quick chats stay web-only). */

import { useEffect, useMemo, useState } from 'react';
import { Check, MessagesSquare, Save } from 'lucide-react';
import { applySettingsPatch } from '../../lib/settings';
import { useStore } from '../../lib/store';
import { Button, SectionCard } from '../../components/ui';
import { cls } from '../../lib/format';

const TASK_ONLY_TOOLS = new Set(['workflow_plan', 'workflow_update']);

export function ChatsSection() {
  const settings = useStore((s) => s.settings)!;
  const meta = useStore((s) => s.meta);
  const toast = useStore((s) => s.toast);
  const tools = useMemo(
    () => (meta?.builtin_tools || []).filter((t) => !TASK_ONLY_TOOLS.has(t.name) && !t.name.startsWith('mcp.')),
    [meta],
  );
  const allNames = useMemo(() => tools.map((t) => t.name), [tools]);
  const saved = settings.chat?.tools || allNames;
  const [selected, setSelected] = useState<string[]>(saved);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setSelected(settings.chat?.tools || allNames);
  }, [settings.chat?.tools, allNames]);

  const toggle = (name: string) => {
    setSelected((cur) => (cur.includes(name) ? cur.filter((n) => n !== name) : [...cur, name]));
  };
  const dirty = [...selected].sort().join(',') !== [...saved].sort().join(',');
  const save = async () => {
    setSaving(true);
    try {
      await applySettingsPatch({ chat: { tools: selected } });
      toast('success', 'Complex chat tools saved', `${selected.length} tool${selected.length === 1 ? '' : 's'} available to new complex chats.`);
    } catch { /* toast handled */ } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <SectionCard
        title="Tools for complex chats"
        description="Complex chats are quick-chat-like conversations with no workspace and no tabs: they get the tools you select here (read/write files, shell, web, memory…). Quick chats always use only web_search and web_extract. Regular tasks keep their agent's tool selection plus workflow planning. MCP servers and custom tools are callable through the shell bridge (`salfa tool list` / `salfa tool schema` / `salfa tool call`) when shell is selected. Changes apply to new complex chats."
      >
        <div className="toolcfg__toolbar">
          <span className="toolcfg__count" data-testid="chat-tools-count">
            <MessagesSquare size={13} /> {selected.length} of {allNames.length} tools selected
          </span>
          <div className="row" style={{ gap: 6 }}>
            <Button variant="secondary" size="sm" onClick={() => setSelected(allNames)} data-testid="chat-tools-all">Select all</Button>
            <Button variant="ghost" size="sm" onClick={() => setSelected([])} data-testid="chat-tools-none">Clear</Button>
          </div>
        </div>
        <div className="toolcfg" data-testid="chat-tools-list">
          {tools.map((t) => {
            const on = selected.includes(t.name);
            const desc = String(t.description || '').split('\n')[0];
            return (
              <label
                key={t.name}
                className={cls('toolcfg__row', on && 'is-on')}
                data-testid={`chat-tool-row-${t.name}`}
              >
                <input
                  type="checkbox"
                  className="toolcfg__check"
                  checked={on}
                  onChange={() => toggle(t.name)}
                  data-testid={`chat-tool-${t.name}`}
                />
                <span className="toolcfg__box" aria-hidden="true">{on && <Check size={12} />}</span>
                <span className="toolcfg__body">
                  <span className="toolcfg__name mono">{t.name}</span>
                  <span className="toolcfg__desc">{desc}</span>
                </span>
              </label>
            );
          })}
        </div>
        {selected.length === 0 && (
          <div className="toolcfg__warn" data-testid="chat-tools-empty-note">
            No tools selected — complex chats will only be able to answer from the conversation text (no files, shell or web).
          </div>
        )}
        <div className="row" style={{ justifyContent: 'flex-end', marginTop: 12 }}>
          <Button variant="primary" icon={Save} loading={saving} disabled={!dirty} onClick={save} data-testid="save-chat-tools">
            Save chat tools
          </Button>
        </div>
      </SectionCard>

      <SectionCard title="How the three modes differ" description="Pick the lightest mode that can do the job.">
        <div className="chatmodes" data-testid="chat-modes-summary">
          <div className="chatmodes__row">
            <b>Quick chat</b>
            <span>No workspace, no project context. Always web_search + web_extract (plus images/files you attach).</span>
          </div>
          <div className="chatmodes__row">
            <b>Complex chat</b>
            <span>Like a quick chat — no workspace folders, no task tabs or plan. Uses the tools chosen above; file tools accept absolute paths or paths under your home folder, and MCP/custom tools go through the shell bridge.</span>
          </div>
          <div className="chatmodes__row">
            <b>Task</b>
            <span>Full execution mode: agent tools + workflow planning, change tracking/review, PR links and lifecycle states.</span>
          </div>
        </div>
      </SectionCard>
    </>
  );
}

export default ChatsSection;
