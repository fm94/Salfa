/* Composer: text input, send / stop, queue-vs-steer toggle, queued message chips,
   and GitHub-Copilot-style @ mentions: @path (file) and @path#symbol (function/class). */

import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowUp, AtSign, Braces, CornerDownRight, FileCode2, ListPlus, Play, Square, X } from 'lucide-react';
import { api } from '../../lib/api';
import { cls, parseErrorText } from '../../lib/format';
import { useStore, type DetailState } from '../../lib/store';
import type { SendMode, SymbolInfo, Task } from '../../lib/types';
import { Segmented } from '../../components/ui';

interface MentionState {
  mode: 'file' | 'symbol';
  start: number;
  end: number;
  path: string;
  query: string; // file query or symbol query
  sel: number;
  loading: boolean;
  error: string;
  files: { path: string; name: string; dir: string }[];
  symbols: SymbolInfo[];
}

function rankFiles(files: string[], q: string) {
  const query = q.toLowerCase();
  const out: { path: string; name: string; dir: string; score: number }[] = [];
  for (const path of files) {
    const slash = path.lastIndexOf('/');
    const dir = slash >= 0 ? path.slice(0, slash + 1) : '';
    const name = slash >= 0 ? path.slice(slash + 1) : path;
    const low = path.toLowerCase();
    const base = name.toLowerCase();
    let score = -1;
    if (!query) score = dir.length === 0 ? 40 : 20;
    else if (base.startsWith(query)) score = 100;
    else if (base.includes(query)) score = 80;
    else if (low.includes(query)) score = 60;
    else {
      // subsequence on the basename
      let qi = 0;
      for (let i = 0; i < base.length && qi < query.length; i++) if (base[i] === query[qi]) qi++;
      if (qi === query.length) score = 30;
    }
    if (score >= 0) out.push({ path, name, dir, score: score - path.length / 200 });
  }
  out.sort((a, b) => b.score - a.score || a.path.localeCompare(b.path));
  return out.slice(0, 8);
}

export function Composer({ task, detail }: { task: Task; detail: DetailState }) {
  const [text, setText] = useState('');
  const [mode, setMode] = useState<SendMode>(task.send_mode);
  const [sending, setSending] = useState(false);
  const [mention, setMention] = useState<MentionState | null>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);
  const indexRef = useRef<{ taskId: string; files: string[] } | null>(null);
  const symSeqRef = useRef(0);
  const mentionRef = useRef<MentionState | null>(null);
  mentionRef.current = mention;
  const sendMessage = useStore((s) => s.sendMessage);
  const toast = useStore((s) => s.toast);
  const quick = task.kind === 'quick';
  const running = task.status === 'running' || task.status === 'awaiting_approval' || task.status === 'awaiting_input';

  useEffect(() => {
    setMode(task.send_mode);
  }, [task.send_mode]);

  useEffect(() => {
    setText('');
    setMention(null);
    indexRef.current = null;
  }, [task.id]);

  useEffect(() => {
    const el = taRef.current;
    if (!el) return;
    el.style.height = '0px';
    el.style.height = Math.min(220, Math.max(24, el.scrollHeight)) + 'px';
  }, [text]);

  const setSendMode = (m: SendMode) => {
    setMode(m);
    api.patchTask(task.id, { send_mode: m }).catch(() => undefined);
  };

  const submit = async () => {
    const value = text.trim();
    if (!value || sending) return;
    setSending(true);
    setMention(null);
    await sendMessage(task.id, value, running ? mode : undefined);
    setSending(false);
    setText('');
    requestAnimationFrame(() => taRef.current?.focus());
  };

  const stop = async () => {
    try {
      await api.stopTask(task.id);
    } catch (err) {
      toast('error', 'Stop failed', (err as Error).message);
    }
  };

  /* ---------------------------------------------------------------- mentions */
  const loadIndex = async (): Promise<string[]> => {
    if (indexRef.current && indexRef.current.taskId === task.id) return indexRef.current.files;
    const res = await api.fileIndex(task.id);
    indexRef.current = { taskId: task.id, files: res.files };
    return res.files;
  };

  const loadSymbols = async (path: string, query: string) => {
    const seq = ++symSeqRef.current;
    setMention((m) => (m ? { ...m, loading: true, error: '' } : m));
    try {
      const res = await api.symbols(task.id, query, path, 10);
      if (seq !== symSeqRef.current) return;
      setMention((m) => (m ? { ...m, loading: false, symbols: res.symbols } : m));
    } catch (err) {
      if (seq !== symSeqRef.current) return;
      setMention((m) => (m ? { ...m, loading: false, symbols: [], error: parseErrorText(err) } : m));
    }
  };

  const updateMention = (value: string, caret: number) => {
    if (quick) {
      if (mentionRef.current) setMention(null);
      return;
    }
    const before = value.slice(0, caret);
    const m = /(?:^|\s)@([^\s@]*)$/.exec(before);
    if (!m) {
      if (mentionRef.current) setMention(null);
      return;
    }
    const token = m[1];
    const start = caret - token.length - 1;
    const hash = token.indexOf('#');
    if (hash >= 0) {
      // symbol mode: @path#query
      const path = token.slice(0, hash);
      const query = token.slice(hash + 1);
      if (!path) {
        setMention(null);
        return;
      }
      const prev = mentionRef.current;
      setMention({ mode: 'symbol', start, end: caret, path, query, sel: 0, loading: true, error: '', files: [], symbols: prev?.mode === 'symbol' && prev.path === path && prev.query === query ? prev.symbols : [] });
      void loadSymbols(path, query);
      return;
    }
    // file mode: @query
    const prev = mentionRef.current;
    const same = prev?.mode === 'file' && prev.query === token;
    const cached = indexRef.current && indexRef.current.taskId === task.id ? indexRef.current.files : null;
    if (cached) {
      const items = rankFiles(cached, token);
      setMention({ mode: 'file', start, end: caret, path: '', query: token, sel: same ? Math.min(prev!.sel, Math.max(0, items.length - 1)) : 0, loading: false, error: '', files: items, symbols: [] });
    } else {
      setMention({ mode: 'file', start, end: caret, path: '', query: token, sel: 0, loading: true, error: '', files: [], symbols: [] });
      void loadIndex().then((files) => {
        setMention((cur) => {
          if (!cur || cur.mode !== 'file' || cur.query !== token) return cur;
          return { ...cur, loading: false, files: rankFiles(files, token) };
        });
      }).catch((err) => {
        setMention((cur) => (cur && cur.mode === 'file' ? { ...cur, loading: false, error: parseErrorText(err) } : cur));
      });
    }
  };

  const acceptMention = (item?: { path: string; symbol?: string }) => {
    const cur = mentionRef.current;
    if (!cur) return;
    let token: string;
    if (item?.symbol) token = `@${item.path}#${item.symbol}`;
    else if (item?.path) token = `@${item.path}`;
    else if (cur.mode === 'symbol' && cur.symbols[cur.sel]) token = `@${cur.path}#${cur.symbols[cur.sel].name}`;
    else if (cur.mode === 'file' && cur.files[cur.sel]) token = `@${cur.files[cur.sel].path}`;
    else {
      setMention(null);
      return;
    }
    const before = text.slice(0, cur.start);
    const after = text.slice(cur.end);
    // No trailing space when the token ends the text or is followed by '#' / whitespace so the
    // user can keep typing `#symbol` right after a picked file (like VS Code Copilot).
    const needsSpace = after.length > 0 && !/^[\s#]/.test(after);
    const insert = token + (needsSpace ? ' ' : '');
    const next = before + insert + after;
    setText(next);
    setMention(null);
    const caret = (before + token).length;
    requestAnimationFrame(() => {
      const el = taRef.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(caret, caret);
    });
  };

  const mentionItems = useMemo(() => {
    if (!mention) return [];
    if (mention.mode === 'file') return mention.files;
    return mention.symbols;
  }, [mention]);

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    const cur = mentionRef.current;
    if (cur && somethingOpen(cur)) {
      const count = cur.mode === 'file' ? cur.files.length : cur.symbols.length;
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setMention({ ...cur, sel: count ? (cur.sel + 1) % count : 0 });
        return;
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault();
        setMention({ ...cur, sel: count ? (cur.sel - 1 + count) % count : 0 });
        return;
      }
      if ((e.key === 'Enter' || e.key === 'Tab') && count > 0) {
        e.preventDefault();
        acceptMention();
        return;
      }
      if (e.key === 'Escape') {
        e.preventDefault();
        setMention(null);
        return;
      }
    }
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void submit();
    }
  };

  const pending = detail.messages.filter((m) => !m.active && (m.meta?.queued || (m.meta?.steer && m.meta?.pending)));
  const queuedCount = pending.filter((m) => m.meta?.queued).length;

  const promote = async (seq: number) => {
    try {
      const res = await api.promoteQueued(task.id, seq);
      if (!res.ok) toast('error', 'Could not send', 'Wait for the current run or stop it first.');
    } catch (err) {
      toast('error', 'Could not send', (err as Error).message);
    }
  };
  const removePending = async (seq: number) => {
    try {
      await api.deleteQueued(task.id, seq);
    } catch (err) {
      toast('error', 'Could not remove', (err as Error).message);
    }
  };

  const showMention = !!mention && somethingOpen(mention);

  return (
    <div className="composer-wrap">
      <div className="composer">
        {pending.length > 0 && (
          <div className="composer__pending" data-testid="pending-messages">
            {pending.map((m) => (
              <div key={m.seq} className={cls('pending-chip', m.meta?.queued ? 'is-queued' : 'is-steer')}>
                <span className="pending-chip__tag">{m.meta?.queued ? 'Queued' : 'Steering'}</span>
                <span className="pending-chip__text truncate">{m.content}</span>
                {!running && (
                  <button className="iconbtn" title="Send now" onClick={() => promote(m.seq)} data-testid="pending-promote">
                    <Play size={12} />
                  </button>
                )}
                <button className="iconbtn" title="Remove" onClick={() => removePending(m.seq)} data-testid="pending-remove">
                  <X size={12} />
                </button>
              </div>
            ))}
            {!running && queuedCount > 0 && (
              <button className="btn btn--subtle btn--xs" onClick={() => { const q = pending.find((m) => m.meta?.queued); if (q) void promote(q.seq); }}>
                <Play size={12} /> Send queued message
              </button>
            )}
          </div>
        )}

        {showMention && mention && (
          <div className="mentions" data-testid="composer-mentions" role="listbox">
            <div className="mentions__head">
              {mention.mode === 'file' ? (
                <><AtSign size={12} /><span>Reference a file{mention.path ? '' : ''} — type <span className="kbd">#</span> after it for a symbol</span></>
              ) : (
                <><Braces size={12} /><span>Symbol in <span className="mono">{mention.path}</span></span></>
              )}
            </div>
            {mention.loading && mentionItems.length === 0 && <div className="mentions__msg">Searching…</div>}
            {mention.error && <div className="mentions__msg is-err">{mention.error}</div>}
            {!mention.loading && !mention.error && mentionItems.length === 0 && (
              <div className="mentions__msg">{mention.mode === 'file' ? 'No matching files' : 'No matching symbols'}</div>
            )}
            {mention.mode === 'file'
              ? mention.files.map((f, i) => (
                <button
                  key={f.path} type="button" role="option" aria-selected={i === mention.sel}
                  className={cls('mentions__row', i === mention.sel && 'is-sel')}
                  onMouseEnter={() => setMention({ ...mention, sel: i })}
                  onMouseDown={(e) => { e.preventDefault(); acceptMention({ path: f.path }); }}
                  data-testid="mention-item" data-kind="file" data-path={f.path}
                >
                  <FileCode2 size={13} />
                  <span className="mentions__name truncate">{f.name}</span>
                  <span className="mentions__dir mono truncate">{f.dir}</span>
                </button>
              ))
              : mention.symbols.map((s, i) => (
                <button
                  key={`${s.path}:${s.name}:${s.line}`} type="button" role="option" aria-selected={i === mention.sel}
                  className={cls('mentions__row', i === mention.sel && 'is-sel')}
                  onMouseEnter={() => setMention({ ...mention, sel: i })}
                  onMouseDown={(e) => { e.preventDefault(); acceptMention({ path: mention.path, symbol: s.name }); }}
                  data-testid="mention-item" data-kind="symbol" data-symbol={s.name}
                >
                  <Braces size={13} />
                  <span className="mentions__name mono truncate">{s.name}</span>
                  <span className="mentions__kind">{s.kind}</span>
                  <span className="mentions__dir mono">:{s.line}</span>
                </button>
              ))}
          </div>
        )}

        <textarea
          ref={taRef}
          className="composer__input"
          rows={1}
          placeholder={quick
            ? 'Ask anything — quick chat has no project context…'
            : running ? (mode === 'steer' ? 'Steer the agent — your message is injected at the next step…' : 'Queue a follow-up for after this turn…') : 'Message Salfa — type @ to reference a file or function…'}
          value={text}
          onChange={(e) => {
            const v = e.target.value;
            setText(v);
            updateMention(v, e.target.selectionStart ?? v.length);
          }}
          onClick={(e) => updateMention(text, e.currentTarget.selectionStart ?? text.length)}
          onKeyDown={onKeyDown}
          onBlur={() => window.setTimeout(() => setMention(null), 120)}
          data-testid="composer-input"
        />

        <div className="composer__bar">
          <div className="composer__left">
            <Segmented<SendMode>
              size="xs"
              value={mode}
              onChange={setSendMode}
              options={[
                { value: 'queue', label: 'Queue', icon: ListPlus, title: 'While working: deliver after the current turn' },
                { value: 'steer', label: 'Steer', icon: CornerDownRight, title: 'While working: inject at the next step of the current run' },
              ]}
            />
            <span className="composer__hint">
              {running ? (mode === 'queue' ? 'Will run after this turn finishes' : 'Injected into the running turn') : (quick ? 'No context · just the quick-chat prompt' : 'Enter to send · @ references · Shift+Enter for a new line')}
            </span>
          </div>
          <div className="composer__right">
            {running && (
              <button className="composer__stop" onClick={stop} title="Stop the current run" data-testid="composer-stop">
                <Square size={13} fill="currentColor" />
              </button>
            )}
            <button
              className={cls('composer__send', running && 'is-running')}
              onClick={submit}
              disabled={!text.trim() || sending}
              title={running ? (mode === 'steer' ? 'Send steering message' : 'Queue message') : 'Send (Enter)'}
              data-testid="composer-send"
            >
              <ArrowUp size={16} strokeWidth={2.4} />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

function somethingOpen(m: MentionState): boolean {
  return m.loading || m.error !== '' || m.files.length > 0 || m.symbols.length > 0 || m.mode === 'symbol';
}
