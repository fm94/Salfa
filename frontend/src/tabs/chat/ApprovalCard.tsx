/* Inline approval card: allow / always allow / deny with a reason. */

import { useState } from 'react';
import { Ban, Check, CheckCheck, ChevronDown, ChevronRight, ShieldAlert } from 'lucide-react';
import { useStore } from '../../lib/store';
import type { Approval } from '../../lib/types';
import { DiffView } from '../../components/DiffView';

function toolTitle(tool: string): { title: string; sub: string } {
  if (tool === 'shell') return { title: 'Run a shell command', sub: 'shell' };
  if (tool === 'write_file') return { title: 'Write a file', sub: 'write_file' };
  if (tool === 'edit_file') return { title: 'Edit a file', sub: 'edit_file' };
  if (tool === 'memory') return { title: 'Update memory', sub: 'memory' };
  if (tool.startsWith('mcp.')) return { title: `Call MCP tool ${tool.slice(4)}`, sub: tool };
  return { title: `Run tool ${tool}`, sub: tool };
}

export function ApprovalCard({ approval }: { approval: Approval }) {
  const resolveApproval = useStore((s) => s.resolveApproval);
  const [open, setOpen] = useState(true);
  const [denying, setDenying] = useState(false);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const { title } = toolTitle(approval.tool);
  const p = approval.preview;

  const act = async (decision: 'allow' | 'deny', remember = false) => {
    setBusy(remember ? 'always' : decision);
    await resolveApproval(approval, decision, decision === 'deny' ? reason : undefined, remember);
    setBusy(null);
  };

  return (
    <div className="approval" data-testid="approval-card" data-tool={approval.tool}>
      <div className="approval__head">
        <span className="approval__badge"><ShieldAlert size={15} /></span>
        <div className="approval__titles">
          <div className="approval__title">{title}</div>
          <div className="approval__sub">The agent is paused until you decide. <span className="mono">{approval.tool}</span></div>
        </div>
        <button className="iconbtn" onClick={() => setOpen((o) => !o)} aria-label="Toggle preview">
          {open ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
        </button>
      </div>

      {open && (
        <div className="approval__preview">
          {p?.kind === 'command' && (
            <pre className="approval__cmd"><span className="approval__prompt">$</span> {p.command || <em className="muted">(empty command)</em>}</pre>
          )}
          {p?.kind === 'diff' && (
            p.files && p.files.length > 0 ? (
              <div className="approval__diff">
                <div className="approval__difflabel">{p.created ? 'New file' : 'Changes to'} <span className="mono">{p.path}</span></div>
                <DiffView files={p.files} />
              </div>
            ) : (
              <div className="approval__note">No textual change detected for <span className="mono">{p.path}</span>.</div>
            )
          )}
          {p?.kind === 'replace' && (
            <div className="approval__replace">
              <div className="approval__column"><div className="approval__collabel">Find</div><pre>{p.old_string || '(empty)'}</pre></div>
              <div className="approval__column"><div className="approval__collabel">Replace with</div><pre>{p.new_string || '(empty)'}</pre></div>
              {p.note && <div className="approval__note">{p.note}</div>}
            </div>
          )}
          {p?.kind === 'memory' && (
            <div className="approval__ops">
              {(p.operations || []).map((op: any, i: number) => (
                <div key={i} className="approval__op">
                  <span className="badge badge--violet">{op.action}</span>
                  <span className="badge">{op.target || 'memory'}</span>
                  <span className="mono truncate">{op.content || op.old_text || ''}</span>
                </div>
              ))}
            </div>
          )}
          {p?.kind === 'summary' && <div className="approval__note">{p.note}</div>}
          {(p?.kind === 'tool' || p?.kind === 'args' || !p) && (
            <pre className="approval__args">{JSON.stringify(p?.kind === 'tool' || p?.kind === 'args' ? p.args : approval.args, null, 2)}</pre>
          )}
          {p && 'note' in p && p.kind !== 'replace' && p.kind !== 'summary' && p.note && <div className="approval__note">{p.note}</div>}
        </div>
      )}

      {!denying ? (
        <div className="approval__actions">
          <button className="btn btn--primary btn--sm" disabled={!!busy} onClick={() => act('allow')} data-testid="approval-allow">
            {busy === 'allow' ? 'Allowing…' : (<><Check size={14} /> Allow</>)}
          </button>
          <button className="btn btn--secondary btn--sm" disabled={!!busy} onClick={() => act('allow', true)} data-testid="approval-always" title="Allow this tool (or shell command) from now on without asking">
            {busy === 'always' ? 'Saving…' : (<><CheckCheck size={14} /> Always allow</>)}
          </button>
          <button className="btn btn--outline btn--sm btn--danger" disabled={!!busy} onClick={() => setDenying(true)} data-testid="approval-deny">
            <Ban size={14} /> Deny…
          </button>
          <span className="grow" />
          <span className="approval__hint">Denying returns your reason to the model.</span>
        </div>
      ) : (
        <div className="approval__deny">
          <textarea
            className="textarea" rows={2} placeholder="Optional: tell the agent why (it will see this reason)…"
            value={reason} onChange={(e) => setReason(e.target.value)} data-testid="approval-reason"
          />
          <div className="row">
            <button className="btn btn--danger btn--sm" disabled={!!busy} onClick={() => act('deny')} data-testid="approval-deny-confirm">
              <Ban size={14} /> Deny action
            </button>
            <button className="btn btn--ghost btn--sm" onClick={() => setDenying(false)}>Cancel</button>
          </div>
        </div>
      )}
    </div>
  );
}
