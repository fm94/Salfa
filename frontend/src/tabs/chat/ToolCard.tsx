/* Tool call card: status, args summary, expandable args + output. */

import { useState } from 'react';
import {
  Bot, CheckCircle2, ChevronDown, ChevronRight, CircleSlash, FilePen, FileText, Files, HelpCircle, ListTree, Search, SquareTerminal, XCircle,
  type LucideIcon,
} from 'lucide-react';
import { cls } from '../../lib/format';
import type { Attachment, Message, ToolCall } from '../../lib/types';
import { GeneratedImages } from '../../components/AttachmentView';

const TOOL_ICONS: Record<string, LucideIcon> = {
  shell: SquareTerminal,
  process_manage: ListTree,
  read_file: FileText,
  grep: Search,
  glob: Files,
  write_file: FilePen,
  edit_file: FilePen,
  ask_user: HelpCircle,
  memory: ListTree,
  skill_view: FileText,
  subagent: Bot,
};

function toolIcon(name: string): LucideIcon {
  if (name.startsWith('mcp.')) return ListTree;
  return TOOL_ICONS[name] || SquareTerminal;
}

function toolSummary(name: string, args: Record<string, any>): string {
  if (name === 'shell') return String(args.command || '').replace(/\s+/g, ' ').slice(0, 180);
  if (name === 'process_manage') return [String(args.action || ''), args.process_id ? String(args.process_id) : ''].filter(Boolean).join(' ').slice(0, 160);
  if (name === 'write_file' || name === 'edit_file' || name === 'read_file') return String(args.path || '');
  if (name === 'grep') return [String(args.pattern || ''), args.include ? `in ${args.include}` : '', args.path ? `@ ${args.path}` : ''].filter(Boolean).join(' ').slice(0, 180);
  if (name === 'glob') return [String(args.pattern || ''), args.path ? `@ ${args.path}` : ''].filter(Boolean).join(' ').slice(0, 180);
  if (name === 'ask_user') return String(args.question || '').slice(0, 140);
  if (name === 'subagent') return String(args.description || args.prompt || '').replace(/\s+/g, ' ').slice(0, 180);
  if (name === 'skill_view') return String(args.name || '') + (args.file ? ` · ${args.file}` : '');
  if (name === 'memory') {
    const ops = (args.operations || [{ action: args.action, target: args.target, content: args.content, old_text: args.old_text }]).filter(Boolean);
    return ops.map((o: any) => `${o.action} ${o.target || 'memory'}: ${(o.content || o.old_text || '').slice(0, 60)}`).join(' · ');
  }
  try {
    return JSON.stringify(args).slice(0, 140);
  } catch {
    return '';
  }
}

function parseToolArgs(raw: string): Record<string, any> {
  try {
    const v = JSON.parse(raw || '{}');
    return v && typeof v === 'object' ? v : {};
  } catch {
    return { _raw: raw };
  }
}

export function ToolCard({ call, result, defaultOpen, waitingApproval }: { call: ToolCall; result?: Message; defaultOpen?: boolean; waitingApproval?: boolean }) {
  const [open, setOpen] = useState(!!defaultOpen);
  const args = parseToolArgs(call.arguments);
  const Icon = toolIcon(call.name);
  const meta = (result?.meta || {}) as Record<string, any>;
  const images: Attachment[] = Array.isArray(meta.images) ? meta.images : [];
  const ok = result ? meta.ok !== false : undefined;
  const pending = !result;
  const summary = toolSummary(call.name, args);
  const output = result?.content || '';
  const exitCode = typeof meta.exit_code === 'number' ? meta.exit_code : null;
  const success = ok && (exitCode === null || exitCode === 0);
  const longOutput = output.length > 420 || output.split('\n').length > 7;

  return (
    <div className={cls('toolcard', pending && 'is-pending', result && (success ? 'is-ok' : 'is-fail'))} data-testid="tool-card" data-tool={call.name}>
      <button type="button" className="toolcard__head" onClick={() => setOpen((o) => !o)}>
        <span className="toolcard__status">
          {pending ? (waitingApproval ? <span className="tg tg--awaiting" /> : <span className="tg tg--running" />) : success ? <CheckCircle2 size={15} /> : exitCode ? <XCircle size={15} /> : <CircleSlash size={15} />}
        </span>
        <Icon size={14} className="toolcard__icon" />
        <span className="toolcard__name">{call.name}</span>
        <span className="toolcard__summary truncate">{summary}</span>
        {exitCode !== null && <span className={cls('toolcard__exit', exitCode === 0 ? 'ok' : 'bad')}>exit {exitCode}</span>}
        {typeof meta.duration_ms === 'number' && <span className="toolcard__dur">{meta.duration_ms < 1000 ? `${meta.duration_ms}ms` : `${(meta.duration_ms / 1000).toFixed(1)}s`}</span>}
        {pending && !meta.denied ? <span className={cls('toolcard__pending', waitingApproval && 'is-approval')}>{waitingApproval ? 'awaiting approval' : 'running…'}</span> : null}
        <span className="toolcard__chev">{open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}</span>
      </button>
      {images.length > 0 && <GeneratedImages images={images} testId="tool-generated-image" />}
      {open && (
        <div className="toolcard__body">
          {call.name === 'shell' && args.command ? (
            <pre className="toolcard__cmd"><span className="toolcard__prompt">$</span> {String(args.command)}</pre>
          ) : (
            <pre className="toolcard__args">{JSON.stringify(args, null, 2)}</pre>
          )}
          {result && (
            <div className="toolcard__result">
              <div className="toolcard__result-label">
                {meta.denied ? 'Denied' : meta.cancelled ? 'Cancelled' : meta.timeout ? 'Timed out' : 'Output'}
                {meta.truncated ? ' · truncated' : ''}
              </div>
              <pre className={cls('toolcard__out', !success && 'is-error')}>{output || '(no output)'}</pre>
            </div>
          )}
          {!result && <div className="toolcard__waiting">Waiting for {call.name} to finish…</div>}
        </div>
      )}
      {!open && longOutput && !pending && <div className="toolcard__preview">{output.slice(0, 160).replace(/\s+/g, ' ')}{output.length > 160 ? '…' : ''}</div>}
    </div>
  );
}
