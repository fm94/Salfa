/* Composer: text input, send / stop, model + effort pickers, queue-vs-steer toggle, queued
   message chips, and GitHub-Copilot-style @ mentions: @path (file) and @path#symbol. */

import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowUp, AtSign, Braces, CornerDownRight, FileCode2, FileText, Image as ImageIcon, ListPlus, Loader2, Mic, Paperclip, Play, Square, X } from 'lucide-react';
import { api } from '../../lib/api';
import { prewarmStt, startMicCapture, transcribeStt, unloadStt, type MicCapture } from '../../lib/stt';
import { cls, formatBytes, parseErrorText } from '../../lib/format';
import { useStore, type DetailState } from '../../lib/store';
import type { Attachment, SendMode, SymbolInfo, Task } from '../../lib/types';
import { EffortPicker } from '../../components/EffortPicker';
import { ModelPicker } from '../../components/ModelPicker';
import { Segmented } from '../../components/ui';

interface PendingAttachment {
  lid: string;
  name: string;
  size: number;
  mime: string;
  kind: 'image' | 'file';
  preview?: string;
  uploading: boolean;
  id?: string;
  error?: string;
}

const MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024;
const MAX_PENDING = 8;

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
  const [recording, setRecording] = useState(false);
  const [openingMic, setOpeningMic] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [trustedUrl, setTrustedUrl] = useState('');
  const [trustedEnableUrl, setTrustedEnableUrl] = useState('');
  const micRef = useRef<MicCapture | null>(null);
  const activeTaskRef = useRef(task.id);
  activeTaskRef.current = task.id;
  const [mention, setMention] = useState<MentionState | null>(null);
  const [attachMenuOpen, setAttachMenuOpen] = useState(false);
  const attachRef = useRef<HTMLDivElement>(null);
  const [drafts, setDrafts] = useState<PendingAttachment[]>([]);
  const draftsRef = useRef<PendingAttachment[]>([]);
  draftsRef.current = drafts;
  const fileInputRef = useRef<HTMLInputElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);
  const indexRef = useRef<{ taskId: string; files: string[] } | null>(null);
  const symSeqRef = useRef(0);
  const mentionRef = useRef<MentionState | null>(null);
  mentionRef.current = mention;
  const sendMessage = useStore((s) => s.sendMessage);
  const toast = useStore((s) => s.toast);
  // Missing settings.stt means the connected backend predates dictation; keep the mic hidden
  // instead of crashing or calling endpoints that do not exist yet.
  const sttEnabled = useStore((s) => s.settings?.stt?.enabled === true);
  const micNeedsHttps = typeof window !== 'undefined' && window.isSecureContext === false;

  // On a plain-HTTP page, ask the backend for a trusted HTTPS address (Tailscale Serve) or the
  // one-time tailnet enable link so the error message offers a working next step.
  useEffect(() => {
    if (!micNeedsHttps) return;
    let cancelled = false;
    api.health()
      .then((h) => {
        if (cancelled) return;
        setTrustedUrl(h.trusted_url || '');
        setTrustedEnableUrl(h.trusted_enable_url || '');
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [micNeedsHttps]);
  const quick = task.kind === 'quick';
  const running = task.status === 'running' || task.status === 'awaiting_approval' || task.status === 'awaiting_input';

  useEffect(() => {
    setMode(task.send_mode);
  }, [task.send_mode]);

  const clearDrafts = () => {
    for (const p of draftsRef.current) if (p.preview) URL.revokeObjectURL(p.preview);
    setDrafts([]);
  };

  useEffect(() => {
    micRef.current?.cancel();
    micRef.current = null;
    setRecording(false);
    setOpeningMic(false);
    setTranscribing(false);
    setText('');
    setMention(null);
    setAttachMenuOpen(false);
    indexRef.current = null;
    for (const p of draftsRef.current) if (p.preview) URL.revokeObjectURL(p.preview);
    setDrafts([]);
  }, [task.id]);

  // Leaving the chat (or switching task) must never leave the microphone hot.
  useEffect(() => () => {
    micRef.current?.cancel();
    micRef.current = null;
  }, []);

  // Dictation turned off in Settings (this tab or another client): stop the mic and release
  // the TinyASR worker/model memory so "off" really means no memory held by the speech engine.
  useEffect(() => {
    if (sttEnabled) return;
    micRef.current?.cancel();
    micRef.current = null;
    setRecording(false);
    setOpeningMic(false);
    setTranscribing(false);
    unloadStt();
  }, [sttEnabled]);

  // Attach menu: close when clicking outside or pressing Escape.
  useEffect(() => {
    if (!attachMenuOpen) return;
    const onDown = (e: MouseEvent) => {
      if (!attachRef.current?.contains(e.target as Node)) setAttachMenuOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setAttachMenuOpen(false);
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [attachMenuOpen]);

  useEffect(() => () => {
    for (const p of draftsRef.current) if (p.preview) URL.revokeObjectURL(p.preview);
  }, []);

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

  const uploadOne = async (lid: string, file: File) => {
    try {
      const dataUrl = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ''));
        reader.onerror = () => reject(new Error('Could not read the file'));
        reader.readAsDataURL(file);
      });
      const res = await api.uploadAttachment(task.id, { name: file.name, mime: file.type || undefined, data: dataUrl });
      const att: Attachment = res.attachment;
      setDrafts((cur) => cur.map((p) => (p.lid === lid ? { ...p, uploading: false, id: att.id, kind: att.kind, mime: att.mime } : p)));
    } catch (err) {
      const msg = (err as Error).message || 'Upload failed';
      setDrafts((cur) => cur.map((p) => (p.lid === lid ? { ...p, uploading: false, error: msg } : p)));
      toast('error', 'Attachment not uploaded', `${file.name}: ${msg}`);
    }
  };

  const addFiles = (files: File[]) => {
    const room = MAX_PENDING - draftsRef.current.length;
    if (room <= 0) {
      toast('error', 'Too many attachments', `At most ${MAX_PENDING} attachments per message.`);
      return;
    }
    const next: PendingAttachment[] = [];
    for (const file of files.slice(0, room)) {
      if (file.size > MAX_ATTACHMENT_BYTES) {
        toast('error', 'File too large', `${file.name} is larger than 25 MB.`);
        continue;
      }
      if (!file.size) continue;
      const kind = (file.type || '').startsWith('image/') ? 'image' : 'file';
      const item: PendingAttachment = {
        lid: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
        name: file.name || 'attachment',
        size: file.size,
        mime: file.type || 'application/octet-stream',
        kind,
        preview: kind === 'image' ? URL.createObjectURL(file) : undefined,
        uploading: true,
      };
      next.push(item);
      void uploadOne(item.lid, file);
    }
    if (next.length) setDrafts((cur) => [...cur, ...next]);
  };

  const removeDraft = async (lid: string) => {
    const item = draftsRef.current.find((p) => p.lid === lid);
    if (item?.preview) URL.revokeObjectURL(item.preview);
    setDrafts((cur) => cur.filter((p) => p.lid !== lid));
    if (item?.id) {
      try { await api.deleteAttachment(task.id, item.id); } catch { /* best-effort */ }
    }
  };

  const uploading = drafts.some((p) => p.uploading);
  const hasErrors = drafts.some((p) => !!p.error);
  const readyIds = drafts.filter((p) => p.id && !p.error).map((p) => p.id as string);
  const canSend = (!!text.trim() || readyIds.length > 0) && !sending && !uploading && !hasErrors;

  const submit = async () => {
    const value = text.trim();
    if (!canSend) return;
    setSending(true);
    setMention(null);
    const ok = await sendMessage(task.id, value, running ? mode : undefined, readyIds);
    setSending(false);
    if (!ok) return;
    clearDrafts();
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

  // Dictation: first click starts recording silently (nothing is inserted), second click stops,
  // transcribes locally and appends the text to the current draft so it can be edited before
  // sending; clicking the mic again appends another utterance to the same draft.
  const toggleDictation = async () => {
    const taskId = task.id;
    if (micRef.current) {
      const capture = micRef.current;
      micRef.current = null;
      setRecording(false);
      setTranscribing(true);
      try {
        const pcm = await capture.stop();
        if (pcm.length < 1600) throw new Error('Recording is too short — hold the mic a little longer.');
        const text = (await transcribeStt(pcm)).trim();
        if (activeTaskRef.current !== taskId) return;
        if (!text) {
          toast('info', 'No speech detected', 'Try speaking a little longer or closer to the microphone.');
          return;
        }
        setText((cur) => {
          if (!cur) return text;
          if (cur.endsWith(' ') || cur.endsWith('\n')) return cur + text;
          return cur + ' ' + text;
        });
        requestAnimationFrame(() => {
          const el = taRef.current;
          if (!el) return;
          el.focus();
          const end = el.value.length;
          el.setSelectionRange(end, end);
        });
      } catch (err) {
        if (activeTaskRef.current === taskId) {
          toast('error', 'Dictation failed', (err as Error).message || 'Could not transcribe the recording.');
        }
      } finally {
        if (activeTaskRef.current === taskId) setTranscribing(false);
      }
      return;
    }
    if (!sttEnabled || openingMic || transcribing) return;
    setOpeningMic(true);
    try {
      const capture = await startMicCapture();
      if (activeTaskRef.current !== taskId || useStore.getState().settings?.stt?.enabled !== true) {
        capture.cancel();
        return;
      }
      micRef.current = capture;
      setRecording(true);
      // Warm the worker and model while the user speaks so the stop usually transcribes at once.
      void prewarmStt().catch(() => undefined);
    } catch (err) {
      if (micNeedsHttps) {
        const msg = (err as Error).message || 'Could not start recording.';
        let detail = msg;
        if (trustedUrl && !msg.includes(trustedUrl)) {
          detail = `${msg} Open ${trustedUrl} on this device (trusted Tailscale HTTPS, no certificate setup) or use the Salfa desktop app.`;
        } else if (trustedEnableUrl && !msg.includes(trustedEnableUrl)) {
          detail = `${msg} Enable Tailscale HTTPS once at ${trustedEnableUrl} — Salfa then publishes a trusted https:// address automatically — or use the Salfa desktop app / keyboard microphone.`;
        } else if (!trustedUrl && !trustedEnableUrl && !/desktop app|keyboard/i.test(msg)) {
          detail = `${msg} Open Salfa via its trusted Tailscale https:// address, use the Salfa desktop app, or use your keyboard's microphone.`;
        }
        toast('error', 'Dictation needs HTTPS', detail);
      } else {
        toast('error', 'Microphone unavailable', (err as Error).message || 'Could not start recording.');
      }
    } finally {
      if (activeTaskRef.current === taskId) setOpeningMic(false);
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
    // Only regular tasks have a workspace file index to reference.
    if (task.kind !== 'task') {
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

  const openPicker = (accept: string) => {
    setAttachMenuOpen(false);
    const el = fileInputRef.current;
    if (!el) return;
    el.accept = accept;
    el.click();
  };

  return (
    <div className="composer-wrap">
      <div
        className="composer"
        onDragOver={(e) => { if (e.dataTransfer.types.includes('Files')) e.preventDefault(); }}
        onDrop={(e) => {
          const files = Array.from(e.dataTransfer.files || []);
          if (files.length) {
            e.preventDefault();
            addFiles(files);
          }
        }}
      >
        <input
          ref={fileInputRef}
          type="file"
          multiple
          className="composer__file-input"
          onChange={(e) => {
            const files = Array.from(e.target.files || []);
            if (files.length) addFiles(files);
            e.target.value = '';
          }}
          data-testid="composer-file-input"
        />
        {drafts.length > 0 && (
          <div className="composer__drafts" data-testid="composer-attachments">
            {drafts.map((p) => (
              <div key={p.lid} className={cls('comp-att', p.error && 'is-err')} data-testid="composer-attachment" data-kind={p.kind} data-uploading={p.uploading ? '1' : '0'}>
                {p.preview
                  ? <img src={p.preview} alt={p.name} className="comp-att__thumb" data-testid="composer-attachment-image" />
                  : <span className="comp-att__icon"><FileText size={16} /></span>}
                <span className="comp-att__meta">
                  <span className="comp-att__name truncate" title={p.name}>{p.name}</span>
                  <span className="comp-att__sub">
                    {p.error ? p.error : p.uploading ? 'Uploading…' : formatBytes(p.size)}
                  </span>
                </span>
                {p.uploading && <Loader2 size={13} className="spin comp-att__spin" data-testid="composer-uploading" />}
                <button
                  type="button"
                  className="iconbtn comp-att__remove"
                  title="Remove attachment"
                  onClick={() => { void removeDraft(p.lid); }}
                  disabled={sending}
                  data-testid="composer-attachment-remove"
                >
                  <X size={12} />
                </button>
              </div>
            ))}
          </div>
        )}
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
            ? 'Ask anything — quick chat searches the web and can read attached images…'
            : running ? (mode === 'steer' ? 'Steer the agent — your message is injected at the next step…' : 'Queue a follow-up for after this turn…') : 'Type @ to reference a file or function…'}
          value={text}
          onChange={(e) => {
            const v = e.target.value;
            setText(v);
            updateMention(v, e.target.selectionStart ?? v.length);
          }}
          onPaste={(e) => {
            const files = Array.from(e.clipboardData.files || []);
            if (files.length) {
              e.preventDefault();
              addFiles(files);
            }
          }}
          onClick={(e) => updateMention(text, e.currentTarget.selectionStart ?? text.length)}
          onKeyDown={onKeyDown}
          onBlur={() => window.setTimeout(() => setMention(null), 120)}
          data-testid="composer-input"
        />

        <div className="composer__bar">
          <div className="composer__left">
            <div className="composer__attach-wrap" ref={attachRef}>
              <button
                type="button"
                className="iconbtn composer__attach"
                title="Add an image or a file (also paste or drop files here)"
                aria-haspopup="menu"
                aria-expanded={attachMenuOpen}
                onClick={() => setAttachMenuOpen((o) => !o)}
                disabled={sending || drafts.length >= MAX_PENDING}
                data-testid="composer-attach"
              >
                <Paperclip size={15} />
              </button>
              {attachMenuOpen && (
                <div className="popover composer__attach-menu" role="menu" data-testid="composer-attach-menu">
                  <button
                    type="button" role="menuitem" className="menu__item"
                    onClick={() => openPicker('image/*')}
                    data-testid="composer-insert-image"
                  >
                    <ImageIcon size={14} /><span>Insert image</span>
                  </button>
                  <button
                    type="button" role="menuitem" className="menu__item"
                    onClick={() => openPicker('')}
                    data-testid="composer-insert-file"
                  >
                    <FileText size={14} /><span>Insert file</span>
                  </button>
                </div>
              )}
            </div>
            <Segmented<SendMode>
              size="xs"
              value={mode}
              onChange={setSendMode}
              options={[
                { value: 'queue', label: 'Queue', icon: ListPlus, title: 'While working: deliver after the current turn' },
                { value: 'steer', label: 'Steer', icon: CornerDownRight, title: 'While working: inject at the next step of the current run' },
              ]}
            />
          </div>
          <div className="composer__right">
            <ModelPicker task={task} />
            <EffortPicker task={task} />
            {running && (
              <button className="composer__stop" onClick={stop} title="Stop the current run" data-testid="composer-stop">
                <Square size={13} fill="currentColor" />
              </button>
            )}
            {sttEnabled && (
              <button
                type="button"
                className={cls('iconbtn composer__mic', recording && 'is-recording')}
                title={micNeedsHttps ? (trustedUrl ? `Dictation needs HTTPS — open ${trustedUrl} (trusted Tailscale HTTPS) or use the desktop app` : 'Dictation needs HTTPS — open Salfa via its trusted Tailscale https:// address or the desktop app') : recording ? 'Stop dictation and insert the text' : transcribing ? 'Transcribing…' : 'Dictate (click to start, click again to insert)'}
                aria-label={recording ? 'Stop dictation' : 'Start dictation'}
                aria-pressed={recording}
                onClick={() => void toggleDictation()}
                disabled={openingMic || transcribing}
                data-testid="composer-mic"
                data-recording={recording ? '1' : '0'}
                data-busy={openingMic || transcribing ? '1' : '0'}
                data-secure={micNeedsHttps ? '0' : '1'}
              >
                {openingMic || transcribing ? <Loader2 size={15} className="spin" /> : <Mic size={15} />}
              </button>
            )}
            <button
              className={cls('composer__send', running && 'is-running')}
              onClick={submit}
              disabled={!canSend}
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
