/* Composer: text input, send / stop, queue-vs-steer toggle, queued message chips. */

import { useEffect, useRef, useState } from 'react';
import { ArrowUp, CornerDownRight, ListPlus, Play, Square, X } from 'lucide-react';
import { api } from '../../lib/api';
import { cls } from '../../lib/format';
import { useStore, type DetailState } from '../../lib/store';
import type { SendMode, Task } from '../../lib/types';
import { Segmented } from '../../components/ui';

export function Composer({ task, detail }: { task: Task; detail: DetailState }) {
  const [text, setText] = useState('');
  const [mode, setMode] = useState<SendMode>(task.send_mode);
  const [sending, setSending] = useState(false);
  const taRef = useRef<HTMLTextAreaElement>(null);
  const sendMessage = useStore((s) => s.sendMessage);
  const toast = useStore((s) => s.toast);
  const running = task.status === 'running' || task.status === 'awaiting_approval' || task.status === 'awaiting_input';

  useEffect(() => {
    setMode(task.send_mode);
  }, [task.send_mode]);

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

        <textarea
          ref={taRef}
          className="composer__input"
          rows={1}
          placeholder={running ? (mode === 'steer' ? 'Steer the agent — your message is injected at the next step…' : 'Queue a follow-up for after this turn…') : 'Message Salfa — describe what you want done…'}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void submit();
            }
          }}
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
              {running ? (mode === 'queue' ? 'Will run after this turn finishes' : 'Injected into the running turn') : 'Enter to send · Shift+Enter for a new line'}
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
