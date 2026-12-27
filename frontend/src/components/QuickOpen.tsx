/* Quick-open file palette (Ctrl+Shift+P): fuzzy search by file name across the project. */

import { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { FileCode2, Loader2, Search } from 'lucide-react';
import { api } from '../lib/api';
import { cls, parseErrorText } from '../lib/format';
import { Kbd } from './ui';

interface Hit { path: string; name: string; dir: string; nameIdx: number[]; dirIdx: number[]; score: number }

function fuzzyMatch(query: string, text: string): { score: number; idx: number[] } | null {
  const q = query.toLowerCase();
  const t = text.toLowerCase();
  if (!q) return { score: 0, idx: [] };
  let qi = 0;
  let prev = -2;
  let score = 0;
  const idx: number[] = [];
  for (let i = 0; i < t.length && qi < q.length; i++) {
    if (t[i] !== q[qi]) continue;
    idx.push(i);
    score += 1;
    if (i === prev + 1) score += 6;
    if (i === 0 || /[\/_\-. ]/.test(t[i - 1])) score += 8;
    prev = i;
    qi++;
  }
  if (qi < q.length) return null;
  return { score: score - Math.min(40, Math.floor(t.length / 8)), idx };
}

function rankFiles(files: string[], query: string): Hit[] {
  const q = query.trim();
  const out: Hit[] = [];
  for (const path of files) {
    const slash = path.lastIndexOf('/');
    const dir = slash >= 0 ? path.slice(0, slash + 1) : '';
    const name = slash >= 0 ? path.slice(slash + 1) : path;
    if (!q) {
      out.push({ path, name, dir, nameIdx: [], dirIdx: [], score: name.length < 24 ? 1 : 0 });
      continue;
    }
    const nm = fuzzyMatch(q, name);
    const dm = fuzzyMatch(q, dir);
    let best: { score: number; nameIdx: number[]; dirIdx: number[] } | null = null;
    if (nm) best = { score: nm.score + 120, nameIdx: nm.idx, dirIdx: [] };
    if (dm) {
      const s = dm.score + 20;
      if (!best || s > best.score) best = { score: s, nameIdx: [], dirIdx: dm.idx };
    }
    if (best) out.push({ path, name, dir, score: best.score, nameIdx: best.nameIdx, dirIdx: best.dirIdx });
  }
  out.sort((a, b) => b.score - a.score || a.path.length - b.path.length || a.path.localeCompare(b.path));
  return out.slice(0, 60);
}

/** Render text with the matched character positions highlighted. */
function Matched({ text, idx }: { text: string; idx: number[] }) {
  if (!idx.length) return <>{text}</>;
  const set = new Set(idx);
  const parts: { t: string; hl: boolean }[] = [];
  for (let i = 0; i < text.length; i++) {
    const hl = set.has(i);
    if (parts.length && parts[parts.length - 1].hl === hl) parts[parts.length - 1].t += text[i];
    else parts.push({ t: text[i], hl });
  }
  return <>{parts.map((p, i) => (p.hl ? <mark key={i} className="qo__hl">{p.t}</mark> : <span key={i}>{p.t}</span>))}</>;
}

export function QuickOpen({ taskId, open, onClose, onPick }: { taskId: string; open: boolean; onClose: () => void; onPick: (path: string) => void }) {
  const [q, setQ] = useState('');
  const [files, setFiles] = useState<string[] | null>(null);
  const [truncated, setTruncated] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [sel, setSel] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    setQ('');
    setSel(0);
    setError('');
    setFiles(null);
    setLoading(true);
    let cancelled = false;
    api.fileIndex(taskId)
      .then((res) => { if (!cancelled) { setFiles(res.files); setTruncated(res.truncated); } })
      .catch((err) => { if (!cancelled) setError(parseErrorText(err)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [open, taskId]);

  // focus after the palette has mounted (effects run post-commit; rAF is throttled in background tabs)
  useEffect(() => {
    if (open) inputRef.current?.focus();
  }, [open]);

  const results = useMemo(() => (files ? rankFiles(files, q) : []), [files, q]);

  useEffect(() => { setSel(0); }, [q]);

  useEffect(() => {
    const el = listRef.current?.querySelector('.qo__row.is-sel');
    el?.scrollIntoView({ block: 'nearest' });
  }, [sel, results]);

  if (!open) return null;

  const pick = (path: string) => onPick(path);

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      onClose();
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      setSel((s) => Math.min(results.length - 1, s + 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setSel((s) => Math.max(0, s - 1));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const hit = results[sel];
      if (hit) pick(hit.path);
    }
  };

  return createPortal(
    <div className="qo-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="qo" role="dialog" aria-modal="true" data-testid="quick-open">
        <div className="qo__head">
          <Search size={15} />
          <input
            ref={inputRef} className="qo__input" placeholder="Search files by name (Ctrl+Shift+P)" value={q}
            onChange={(e) => setQ(e.target.value)} onKeyDown={onKeyDown} data-testid="quick-open-input"
            spellCheck={false} autoComplete="off"
          />
        </div>
        <div className="qo__list" ref={listRef}>
          {loading && <div className="qo__msg"><Loader2 size={15} className="spin" /> Indexing project files…</div>}
          {error && <div className="qo__msg is-err">{error}</div>}
          {!loading && !error && results.length === 0 && <div className="qo__msg">{files ? `No files match “${q}”.` : ''}</div>}
          {results.map((r, i) => (
            <button
              key={r.path} type="button" className={cls('qo__row', i === sel && 'is-sel')}
              onMouseEnter={() => setSel(i)} onClick={() => pick(r.path)}
              data-testid="quick-open-row" data-path={r.path}
            >
              <FileCode2 size={14} className="qo__icon" />
              <span className="qo__name truncate"><Matched text={r.name} idx={r.nameIdx} /></span>
              <span className="qo__dir mono truncate"><Matched text={r.dir} idx={r.dirIdx} /></span>
            </button>
          ))}
        </div>
        <div className="qo__foot">
          <span><Kbd>↑</Kbd> <Kbd>↓</Kbd> navigate</span>
          <span><Kbd>Enter</Kbd> open</span>
          <span><Kbd>Esc</Kbd> close</span>
          <span className="grow" />
          {files && <span>{files.length} file{files.length === 1 ? '' : 's'} indexed{truncated ? ' (first 20k)' : ''}</span>}
        </div>
      </div>
    </div>,
    document.body,
  );
}

export default QuickOpen;
