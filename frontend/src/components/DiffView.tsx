/* Diff rendering: file headers, hunks with old/new line numbers, optional accept/reject actions. */

import { useState } from 'react';
import { Check, ChevronDown, ChevronRight, Undo2 } from 'lucide-react';
import { cls } from '../lib/format';
import type { DiffFile, Hunk } from '../lib/types';

export interface DiffActions {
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

export function HunkLines({ hunk }: { hunk: Hunk }) {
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

export function HunkBlock({ file, hunk, actions }: { file: DiffFile; hunk: Hunk; actions?: DiffActions }) {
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
              <Check size={13} /><span>Accept</span>
            </button>
            <button
              type="button" className="hunkbtn hunkbtn--reject" disabled={actions.busy === busyKey}
              onClick={() => actions.onHunk!(file, hunk, 'reject')} data-testid="hunk-reject" title="Reject this hunk (reverts it in the file)"
            >
              <Undo2 size={13} /><span>Reject</span>
            </button>
          </span>
        )}
      </div>
      <HunkLines hunk={hunk} />
    </div>
  );
}

export function FileDiffBlock({ file, actions, defaultOpen = true }: { file: DiffFile; actions?: DiffActions; defaultOpen?: boolean }) {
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
