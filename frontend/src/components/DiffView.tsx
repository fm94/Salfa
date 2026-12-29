/* Diff rendering: file headers, hunks with old/new line numbers, optional accept/reject actions. */

import { useState, type ReactNode } from 'react';
import { Check, ChevronDown, ChevronRight, Undo2 } from 'lucide-react';
import { cls } from '../lib/format';
import type { DiffFile, Hunk } from '../lib/types';

interface DiffActions {
  onHunk?: (file: DiffFile, hunk: Hunk, action: 'accept' | 'reject') => void;
  onFile?: (file: DiffFile, action: 'accept' | 'reject') => void;
  busy?: string | null;
}

export function statusLetter(status: string): { letter: string; tone: string } {
  switch (status) {
    case 'A': return { letter: 'A', tone: 'green' };
    case 'D': return { letter: 'D', tone: 'red' };
    case 'R': return { letter: 'R', tone: 'blue' };
    case 'C': return { letter: 'C', tone: 'blue' };
    default: return { letter: 'M', tone: 'amber' };
  }
}

function HunkLines({ hunk }: { hunk: Hunk }) {
  let oldNo = hunk.old_start;
  let newNo = hunk.new_start;
  const rows = hunk.lines.map((ln, i) => {
    let o = '', n = '';
    if (ln.t === '+') {
      n = String(newNo++);
    } else if (ln.t === '-') {
      o = String(oldNo++);
    } else {
      o = String(oldNo++);
      n = String(newNo++);
    }
    return { key: i, t: ln.t, text: ln.text, o, n };
  });
  return (
    <div className="dl" role="table">
      {rows.map((r) => (
        <div key={r.key} className={cls('dl__row', r.t === '+' && 'dl__row--add', r.t === '-' && 'dl__row--del')} role="row">
          <span className="dl__no dl__no--old">{r.o}</span>
          <span className="dl__no dl__no--new">{r.n}</span>
          <span className="dl__sign">{r.t === ' ' ? '' : r.t}</span>
          <span className="dl__code">{r.text || ' '}</span>
        </div>
      ))}
    </div>
  );
}

function HunkBlock({ file, hunk, actions }: { file: DiffFile; hunk: Hunk; actions?: DiffActions }) {
  const busyKey = `${file.path}:${hunk.hash}`;
  return (
    <div className="hunk" data-testid="hunk" data-hunk-hash={hunk.hash}>
      <div className="hunk__head">
        <span className="hunk__header mono">{hunk.header}{hunk.section ? ` ${hunk.section}` : ''}</span>
        <span className="hunk__counts">{hunk.adds > 0 && <span className="add">+{hunk.adds}</span>}{hunk.dels > 0 && <span className="del">−{hunk.dels}</span>}</span>
        {actions?.onHunk && (
          <span className="hunk__actions">
            <button
              type="button" className="hunkbtn hunkbtn--accept" disabled={actions.busy === busyKey}
              onClick={() => actions.onHunk!(file, hunk, 'accept')} data-testid="hunk-accept" title="Accept this hunk (keeps the change)"
            >
              <Check size={13} /><span>Accept hunk</span>
            </button>
            <button
              type="button" className="hunkbtn hunkbtn--reject" disabled={actions.busy === busyKey}
              onClick={() => actions.onHunk!(file, hunk, 'reject')} data-testid="hunk-reject" title="Reject this hunk (reverts it in the file)"
            >
              <Undo2 size={13} /><span>Reject hunk</span>
            </button>
          </span>
        )}
      </div>
      <HunkLines hunk={hunk} />
    </div>
  );
}

function FileDiffBlock({ file, actions, defaultOpen = true }: { file: DiffFile; actions?: DiffActions; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  const st = statusLetter(file.status);
  const busyKey = `file:${file.path}`;
  const canFile = !!actions?.onFile;
  return (
    <div className="dfile" data-testid="diff-file" data-path={file.path}>
      <div className="dfile__head">
        <button type="button" className="dfile__title" onClick={() => setOpen((o) => !o)}>
          {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
          <span className={cls('dfile__status', `tone-${st.tone}`)}>{st.letter}</span>
          <span className="dfile__path mono truncate">{file.path}</span>
          {file.old_path && file.old_path !== file.path && <span className="dfile__old mono truncate">← {file.old_path}</span>}
        </button>
        <span className="dfile__stats">
          {file.adds > 0 && <span className="add">+{file.adds}</span>}
          {file.dels > 0 && <span className="del">−{file.dels}</span>}
        </span>
        {canFile && (
          <span className="dfile__actions">
            <button
              type="button" className="btn btn--ghost btn--xs" disabled={actions?.busy === busyKey}
              onClick={() => actions!.onFile!(file, 'accept')} title="Accept every hunk in this file"
            >
              <Check size={12} /> Accept all
            </button>
            <button
              type="button" className="btn btn--ghost btn--xs btn--danger" disabled={actions?.busy === busyKey}
              onClick={() => actions!.onFile!(file, 'reject')} title="Revert this file to its baseline content"
            >
              <Undo2 size={12} /> Reject all
            </button>
          </span>
        )}
      </div>
      {open && (
        <div className="dfile__body">
          {file.binary ? (
            <div className="dfile__binary">Binary file — contents can’t be shown as a text diff.</div>
          ) : file.hunks.length === 0 ? (
            <div className="dfile__binary">No text changes{file.status === 'A' ? ' (empty file)' : ''}.</div>
          ) : (
            file.hunks.map((h) => <HunkBlock key={h.hash} file={file} hunk={h} actions={actions} />)
          )}
        </div>
      )}
    </div>
  );
}

export function DiffView({ files, actions, className }: { files: DiffFile[]; actions?: DiffActions; className?: string }) {
  return (
    <div className={cls('diffview', className)}>
      {files.map((f) => <FileDiffBlock key={f.path} file={f} actions={actions} />)}
    </div>
  );
}

/* ------------------------------------------------------------------ full file + hunks */

export function contentLines(content: string): string[] {
  if (content === '') return [];
  const body = content.endsWith('\n') ? content.slice(0, -1) : content;
  return body.split('\n');
}

function ContextRow({ n, text }: { n: number; text: string }) {
  return (
    <div className="dl__row dl__row--ctx" role="row" data-testid="file-line" data-line={n}>
      <span className="dl__no dl__no--old" />
      <span className="dl__no dl__no--new">{n}</span>
      <span className="dl__sign" />
      <span className="dl__code">{text || ' '}</span>
    </div>
  );
}

/**
 * VS Code–style inline review: the whole current file is rendered with every pending hunk
 * embedded at its position (hunks carry their own Accept/Reject buttons). Lines that belong
 * to already-accepted hunks simply appear as ordinary context lines.
 */
export function FileWithHunks({ file, actions, flashHunk }: { file: DiffFile; actions?: DiffActions; flashHunk?: string | null }) {
  if (file.binary) {
    return <div className="dfile__binary">Binary file — contents can’t be shown as a text diff.</div>;
  }
  if (file.content_error) {
    return <div className="dfile__binary">Could not read the current file: {file.content_error}</div>;
  }
  if (typeof file.content !== 'string') {
    // Fallback while a lightweight payload (without file content) is being refreshed.
    return (
      <div className="dfile__body">
        {file.hunks.length === 0
          ? <div className="dfile__binary">No text changes{file.status === 'A' ? ' (empty file)' : ''}.</div>
          : file.hunks.map((h) => <HunkBlock key={h.hash} file={file} hunk={h} actions={actions} />)}
      </div>
    );
  }
  const lines = contentLines(file.content);
  const hunks = [...file.hunks].sort((a, b) => (a.new_start || 0) - (b.new_start || 0) || (a.old_start || 0) - (b.old_start || 0));
  if (lines.length === 0 && hunks.length === 0) {
    return <div className="dfile__binary">Empty file.</div>;
  }
  const nodes: ReactNode[] = [];
  let pos = 1; // next 1-based line of the current file not rendered yet
  for (const h of hunks) {
    const newCount = h.lines.reduce((acc, ln) => acc + (ln.t === '-' ? 0 : 1), 0);
    const start = newCount > 0 ? Math.max(pos, h.new_start || pos) : pos;
    for (let n = pos; n < start; n++) nodes.push(<ContextRow key={`c-${n}`} n={n} text={lines[n - 1] ?? ''} />);
    nodes.push(
      <div key={`h-${h.hash}`} className={cls('files-hunk', flashHunk === h.hash && 'is-flash')} data-testid="file-hunk" data-hunk-hash={h.hash}>
        <HunkBlock file={file} hunk={h} actions={actions} />
      </div>,
    );
    if (newCount > 0) pos = start + newCount;
  }
  for (let n = pos; n <= lines.length; n++) nodes.push(<ContextRow key={`c-${n}`} n={n} text={lines[n - 1] ?? ''} />);
  return (
    <div className="fullfile" data-testid="full-file" data-path={file.path}>
      <div className="dl fullfile__dl" role="table">{nodes}</div>
      {file.content_truncated && (
        <div className="files__truncated">File is large — showing the first 600 KB. The hunks below still cover the whole diff.</div>
      )}
    </div>
  );
}
