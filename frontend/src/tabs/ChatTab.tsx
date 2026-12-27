/* Chat tab: transcript (user / assistant / tool / approvals / questions), live stream, composer. */

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, ArrowDown, Brain, Check, ChevronDown, ChevronRight, FileCode2, FileDiff, RotateCcw, Sparkles } from 'lucide-react';
import { api } from '../lib/api';
import { cls, clockTime, fmtCost, fmtPercent, fmtTokens, shortModel } from '../lib/format';
import { useStore, type DetailState } from '../lib/store';
import type { Approval, Message, Question, Task, ToolCall } from '../lib/types';
import { ApprovalCard } from './chat/ApprovalCard';
import { Composer } from './chat/Composer';
import { Markdown } from './chat/Markdown';
import { QuestionCard } from './chat/QuestionCard';
import { ToolCard } from './chat/ToolCard';
import { useSmoothText } from './chat/useSmoothText';

type Item =
  | { kind: 'user'; msg: Message }
  | { kind: 'assistant'; msg: Message; calls: ToolCall[]; results: Map<string, Message>; approvals: Approval[]; questions: Question[] }
  | { kind: 'summary'; msg: Message }
  | { kind: 'live'; streamId: string; text: string; reasoning: string }
  | { kind: 'error'; message: string }
  | { kind: 'changes' }
  | { kind: 'collapsed'; count: number; names: string[] };

type ChatDetail = 'everything' | 'thinking' | 'answer';

function AssistantOrb({ pulse }: { pulse?: boolean }) {
  return (
    <span className={cls('orb', pulse && 'orb--pulse')} aria-hidden="true">
      <svg viewBox="0 0 32 32" width="13" height="13"><path d="M22.6 10.4c-1.3-1.7-3.4-2.5-5.8-2.5-3.7 0-6.6 2.1-6.6 5.2 0 2.8 1.9 4.3 5.1 5.1l2.2.5c1.6.4 2.5 1 2.5 2.1 0 1.2-1.2 2-3 2-1.9 0-3.4-.8-4.4-2.3l-2.5 2.1c1.4 2.2 3.8 3.4 6.8 3.4 4 0 6.8-2.1 6.8-5.4 0-2.8-1.8-4.3-5.2-5.2l-2.2-.5c-1.5-.4-2.4-.9-2.4-2 0-1.1 1.1-1.8 2.6-1.8 1.5 0 2.7.6 3.6 1.7l2.3-1.4z" fill="#fff" /></svg>
    </span>
  );
}

export function ReasoningBlock({ text, live, defaultOpen }: { text: string; live?: boolean; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(!!defaultOpen);
  const firstLine = text.trim().split('\n').find((l) => l.trim()) || '';
  const tokens = Math.round(text.length / 4);
  return (
    <div className={cls('reasoning', live && 'is-live', open && 'is-open')} data-testid="reasoning-block" data-open={open ? '1' : '0'} data-live={live ? '1' : '0'}>
      <button
        type="button" className="reasoning__head" aria-expanded={open} aria-label={open ? 'Hide thinking' : 'Show thinking'}
        onClick={() => setOpen((o) => !o)} data-testid="reasoning-toggle"
      >
        <Brain size={12} className={cls(live && !text && 'spin-slow')} />
        <span className="reasoning__label">
          <span className="reasoning__tag">{live && !firstLine ? 'Thinking…' : live ? 'Thinking' : 'Thought'}</span>
          {!open && firstLine ? <span className="reasoning__preview">{firstLine}</span> : null}
        </span>
        {tokens > 0 && <span className="reasoning__meta">{fmtTokens(tokens)} tok</span>}
        {open ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
      </button>
      {open && (
        <div className="reasoning__body" data-testid="reasoning-body">
          {text ? text : 'Waiting for the model…'}
          {live && <span className="caret" />}
        </div>
      )}
    </div>
  );
}

/** Gateways sometimes inline thinking as `<think>…</think>` in content — show it as a reasoning block. */
function splitInlineThink(content: string, reasoning?: string | null): { content: string; reasoning: string } {
  const c = content || '';
  const r = reasoning || '';
  const m = /^\s*<(think|thinking)>([\s\S]*?)<\/\1>\s*/i.exec(c);
  if (m) {
    const merged = [m[2].trim(), r.trim()].filter(Boolean).join('\n\n');
    return { content: c.slice(m[0].length), reasoning: merged };
  }
  return { content: c, reasoning: r };
}

/** The streaming assistant message: reasoning block (collapsed) + smoothly revealed markdown. */
function LiveMessage({ streamId, text, reasoning, showReasoning, onGrow }: { streamId: string; text: string; reasoning: string; showReasoning: boolean; onGrow?: (streamId: string, revealed: number) => void }) {
  const { text: shown, revealed, total } = useSmoothText(text, true);
  const lastRef = useRef(-1);
  useEffect(() => {
    if (revealed !== lastRef.current) {
      lastRef.current = revealed;
      onGrow?.(streamId, revealed);
    }
  }, [revealed, streamId, onGrow]);
  return (
    <div className="msg msg--assistant is-live" data-testid="live-message" data-stream-id={streamId}>
      <div className="msg__orb"><AssistantOrb pulse /></div>
      <div className="msg__col">
        {showReasoning && reasoning ? <ReasoningBlock text={reasoning} live /> : null}
        {total > 0 ? (
          <div className="live-text" data-testid="live-text" data-revealed={revealed} data-total={total}>
            <Markdown text={shown} streaming />
            <span className="caret" data-testid="live-caret" />
          </div>
        ) : (
          <div className="thinking-line" data-testid="thinking-line">
            <Brain size={14} className="spin-slow" /> Thinking<span className="dots"><i>.</i><i>.</i><i>.</i></span>
          </div>
        )}
      </div>
    </div>
  );
}

/** Finishes a message whose live reveal had not caught up when the stream completed. */
function FinishMessage({ text, startAt, onDone }: { text: string; startAt: number; onDone?: () => void }) {
  const [finishing, setFinishing] = useState(startAt < text.length);
  const { text: shown, revealed, total } = useSmoothText(text, finishing, Math.min(Math.max(0, startAt), text.length));
  useEffect(() => {
    if (finishing && revealed >= total) {
      setFinishing(false);
      onDone?.();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [finishing, revealed, total]);
  if (!finishing) return <Markdown text={text} />;
  return (
    <div className="live-text finish-text" data-testid="finish-text" data-revealed={revealed} data-total={total}>
      <Markdown text={shown} streaming />
      <span className="caret" />
    </div>
  );
}

function cleanUserContent(content: string): string {
  // strip the machine blocks Salfa appends to stored user messages (kept at the tail for cache safety)
  return (content || '').split(/\n\n<(referenced-context|workflow-status)>/)[0].trim();
}

function UserMessage({ msg }: { msg: Message }) {
  const steer = !!(msg.meta && msg.meta.steer);
  const refs: { path: string; symbol?: string | null; missing?: boolean }[] = Array.isArray(msg.meta?.refs) ? msg.meta!.refs : [];
  const text = cleanUserContent(msg.content);
  return (
    <div className="msg msg--user" data-testid="msg-user">
      <div className="msg__bubble">
        <div className="msg__text">
          {text}
          {refs.length > 0 && (
            <div className="msg__refs" data-testid="msg-refs">
              {refs.map((r, i) => (
                <span key={i} className={cls('ref-chip', r.missing && 'is-missing')} title={r.missing ? 'Symbol not found when the message was sent' : r.path}>
                  <FileCode2 size={11} />{r.path}{r.symbol ? `#${r.symbol}` : ''}
                </span>
              ))}
            </div>
          )}
        </div>
        <div className="msg__meta">
          {steer && <span className="badge badge--violet">steered</span>}
          <span>{clockTime(msg.created_at)}</span>
        </div>
      </div>
    </div>
  );
}

function AssistantMeta({ msg }: { msg: Message }) {
  const u = msg.usage;
  if (!u) return null;
  const cache = u.input_tokens ? (u.cached_tokens || 0) / u.input_tokens : 0;
  return (
    <div className="msg__assistant-meta">
      <span>{shortModel((msg.meta && msg.meta.model) || '')}</span>
      <span>↑ {fmtTokens(u.input_tokens)}</span>
      <span>↓ {fmtTokens(u.output_tokens)}</span>
      {u.input_tokens > 0 && <span className={cls('meta-cache', cache >= 0.9 ? 'good' : cache >= 0.6 ? 'warn' : 'bad')}>cache {fmtPercent(cache, 0)}</span>}
      {typeof u.cost_usd === 'number' && u.cost_usd > 0 && <span data-testid="msg-cost" title={`Cost of this call: ${u.cost_source === 'provider' ? 'reported by the provider' : u.cost_source === 'catalog' ? 'estimated from the provider\u2019s model catalog' : 'estimated from model pricing'}`}>{fmtCost(u.cost_usd)}</span>}
      {u.latency_ms ? <span>{(u.latency_ms / 1000).toFixed(1)}s</span> : null}
    </div>
  );
}

function SummaryBlock({ msg }: { msg: Message }) {
  const [open, setOpen] = useState(false);
  const removed = msg.meta?.removed || 0;
  const fallback = !!msg.meta?.fallback;
  return (
    <div className="summary" data-testid="summary-block">
      <button type="button" className="summary__head" onClick={() => setOpen((o) => !o)}>
        <span className="summary__line" />
        <span className="summary__chip"><Sparkles size={12} /> Context compacted{removed ? ` · ${removed} messages summarized` : ''}{fallback ? ' · fallback' : ''}</span>
        {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
        <span className="summary__line" />
      </button>
      {open && (
        <div className="summary__body">
          <Markdown text={msg.content.replace(/^## Context summary[^\n]*\n+/, '')} />
        </div>
      )}
    </div>
  );
}

function ChangesCard({ task, detail }: { task: Task; detail: DetailState }) {
  const patchDetail = useStore((s) => s.patchDetail);
  const changes = detail.changes;
  if (!changes || changes.files.length === 0) return null;
  const openReview = (path?: string) => {
    patchDetail(task.id, { tab: 'changes', focusChange: path ? { path, nonce: Date.now() } : null });
  };
  return (
    <div className="changes-card" data-testid="changes-card">
      <div className="changes-card__head">
        <span className="changes-card__icon"><FileDiff size={16} /></span>
        <div className="grow">
          <div className="changes-card__title">
            {changes.summary.files} file{changes.summary.files === 1 ? '' : 's'} changed
            {changes.summary.adds > 0 && <span className="add"> +{changes.summary.adds}</span>}
            {changes.summary.dels > 0 && <span className="del"> −{changes.summary.dels}</span>}
          </div>
          <div className="changes-card__sub">Review and accept or reject individual hunks.</div>
        </div>
        <button className="btn btn--primary btn--sm" onClick={() => openReview()} data-testid="review-changes">
          Review changes
        </button>
      </div>
      <div className="changes-card__files">
        {changes.files.map((f) => (
          <button key={f.path} className="changes-chip" onClick={() => openReview(f.path)} title={f.path} data-testid="changed-file-chip" data-path={f.path}>
            <span className={cls('dfile__status', `tone-${f.status === 'A' ? 'green' : f.status === 'D' ? 'red' : 'amber'}`)}>{f.status}</span>
            <span className="mono truncate">{f.path}</span>
            <span className="changes-chip__stats">
              {f.adds > 0 && <span className="add">+{f.adds}</span>}
              {f.dels > 0 && <span className="del">−{f.dels}</span>}
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}

export function ChatTab({ task, detail }: { task: Task; detail: DetailState }) {
  const refreshDetail = useStore((s) => s.refreshDetail);
  const toast = useStore((s) => s.toast);
  const level = (useStore((s) => s.settings?.ui.chat_detail) || 'everything') as ChatDetail;
  const scrollRef = useRef<HTMLDivElement>(null);
  const [atBottom, setAtBottom] = useState(true);
  const atBottomRef = useRef(true);
  atBottomRef.current = atBottom;
  // how far the smooth reveal got for the live stream (handed over to the finished message)
  const revealRef = useRef<{ streamId: string; revealed: number } | null>(null);
  const liveStreamId = detail.live?.streamId || '';
  useEffect(() => {
    if (liveStreamId && revealRef.current?.streamId !== liveStreamId) revealRef.current = { streamId: liveStreamId, revealed: 0 };
  }, [liveStreamId]);
  const [dismissedError, setDismissedError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);

  const running = task.status === 'running' || task.status === 'awaiting_approval' || task.status === 'awaiting_input';

  const { items, leftoverApprovals, leftoverQuestions } = useMemo(() => {
    const msgs = detail.messages;
    const toolResults = new Map<string, Message>();
    for (const m of msgs) if (m.role === 'tool' && m.tool_call_id) toolResults.set(m.tool_call_id, m);
    const out: Item[] = [];
    const attachedApprovals = new Set<string>();
    const attachedQuestions = new Set<string>();
    let lastAssistantFinal = false;
    for (const m of msgs) {
      if (!m.active) continue;
      if (m.role === 'user') {
        if (m.meta && m.meta.kind === 'summary') out.push({ kind: 'summary', msg: m });
        else out.push({ kind: 'user', msg: m });
        lastAssistantFinal = false;
      } else if (m.role === 'assistant') {
        const calls = m.tool_calls || [];
        const ids = new Set(calls.map((c) => c.id));
        const approvals = detail.pendingApprovals.filter((a) => a.tool_call_id && ids.has(a.tool_call_id));
        const questions = detail.pendingQuestions.filter((q) => q.tool_call_id && ids.has(q.tool_call_id));
        approvals.forEach((a) => attachedApprovals.add(a.id));
        questions.forEach((q) => attachedQuestions.add(q.id));
        out.push({ kind: 'assistant', msg: m, calls, results: toolResults, approvals, questions });
        lastAssistantFinal = calls.length === 0 && !(m.meta && m.meta.interrupted);
      }
    }
    const live = detail.live;
    if (live && (live.text || live.reasoning)) {
      out.push({ kind: 'live', streamId: live.streamId, text: live.text, reasoning: live.reasoning });
      lastAssistantFinal = false;
    }
    if (task.status === 'error' && task.error && dismissedError !== task.error) out.push({ kind: 'error', message: task.error });
    const hasChanges = !!detail.changes && detail.changes.files.length > 0;
    if (hasChanges && lastAssistantFinal && !live && !running) out.push({ kind: 'changes' });

    // Transcript verbosity: in `thinking` / `answer` modes the tool-driven intermediate
    // assistant steps collapse into one quiet marker per run; answers (and, for `thinking`,
    // the collapsed reasoning block) stay. Pending approvals/questions are never hidden.
    if (level === 'everything') {
      return {
        items: out,
        leftoverApprovals: detail.pendingApprovals.filter((a) => !attachedApprovals.has(a.id)),
        leftoverQuestions: detail.pendingQuestions.filter((q) => !attachedQuestions.has(q.id)),
      };
    }
    const filtered: Item[] = [];
    let hiddenCount = 0;
    const hiddenNames: string[] = [];
    const flushHidden = () => {
      if (hiddenCount === 0) return;
      filtered.push({ kind: 'collapsed', count: hiddenCount, names: hiddenNames.slice(0, 6) });
      hiddenCount = 0;
      hiddenNames.length = 0;
    };
    for (const it of out) {
      if (it.kind !== 'assistant') {
        flushHidden();
        filtered.push(it);
        continue;
      }
      const m = it.msg;
      const { content, reasoning } = splitInlineThink(m.content, m.reasoning);
      const hasPending = it.approvals.length > 0 || it.questions.length > 0;
      const isToolStep = it.calls.length > 0;
      let hidden = false;
      if (isToolStep && !hasPending) {
        // `answer`: every tool-driving step disappears (even if it carried narration or
        // thoughts). `thinking`: steps collapse only when they have neither text nor a
        // reasoning block to show — pure tool calls would otherwise be empty shells.
        hidden = level === 'answer' ? true : !content && !reasoning;
      }
      if (hidden) {
        hiddenCount += 1;
        for (const c of it.calls) if (!hiddenNames.includes(c.name)) hiddenNames.push(c.name);
        continue;
      }
      flushHidden();
      filtered.push(it);
    }
    flushHidden();
    return {
      items: filtered,
      leftoverApprovals: detail.pendingApprovals.filter((a) => !attachedApprovals.has(a.id)),
      leftoverQuestions: detail.pendingQuestions.filter((q) => !attachedQuestions.has(q.id)),
    };
  }, [detail.messages, detail.live, detail.pendingApprovals, detail.pendingQuestions, detail.changes, task.status, task.error, dismissedError, running, level]);

  const scrollToBottom = (smooth = false) => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? 'smooth' : 'auto' });
    setAtBottom(true);
  };

  useEffect(() => {
    setAtBottom(true);
    setDismissedError(null);
    requestAnimationFrame(() => scrollToBottom());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [task.id]);

  useLayoutEffect(() => {
    if (atBottom) scrollToBottom();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [items.length, detail.live?.text, detail.live?.reasoning, detail.pendingApprovals.length, detail.pendingQuestions.length, detail.changes?.summary.files]);

  const retry = async () => {
    setRetrying(true);
    try {
      const res = await api.resumeTask(task.id);
      if (!res.ok) toast('error', 'Retry failed', res.error || '');
      setDismissedError(null);
      await refreshDetail(task.id);
    } catch (err) {
      toast('error', 'Retry failed', (err as Error).message);
    } finally {
      setRetrying(false);
    }
  };

  const empty = items.length === 0 && !running;

  return (
    <div className="chat">
      <div
        className="chat__scroll" ref={scrollRef}
        onScroll={(e) => {
          const el = e.currentTarget;
          setAtBottom(el.scrollHeight - el.scrollTop - el.clientHeight < 90);
        }}
      >
        <div className="chat__inner">
          {empty && (
            <div className="chat-empty">
              <AssistantOrb />
              <div className="chat-empty__title">{task.kind === 'quick' ? 'Quick chat — just you and the model' : 'Ready when you are'}</div>
              <div className="chat-empty__sub">
                {task.kind === 'quick' ? (
                  <>No project context here: just the quick-chat system prompt (editable in Settings → Context &amp; learning). No workspace, files or memory — but web search and page reading are available.</>
                ) : (
                  <>You are in <span className="mono">{task.workdir}</span>. Describe the task — Salfa reads the code, edits files, runs commands to verify, and asks before anything risky.</>
                )}
              </div>
              <div className="chat-empty__tips">
                {task.kind === 'quick' ? (
                  <>
                    <span><Check size={12} /> Fast answers without loading a repository</span>
                    <span><Check size={12} /> Web search &amp; page reading when you need current info</span>
                    <span><Check size={12} /> Keep everything else in regular tasks</span>
                  </>
                ) : (
                  <>
                    <span><Check size={12} /> Files it edits show up for hunk-by-hunk review</span>
                    <span><Check size={12} /> Type <span className="kbd">@</span> to reference files or functions like @src/app.ts#main</span>
                    <span><Check size={12} /> Queue or steer while it works</span>
                    <span><Check size={12} /> Learning updates memory &amp; skills for next time</span>
                  </>
                )}
              </div>
            </div>
          )}

          {items.map((it) => {
            if (it.kind === 'user') return <UserMessage key={`u-${it.msg.seq}`} msg={it.msg} />;
            if (it.kind === 'summary') return <SummaryBlock key={`s-${it.msg.seq}`} msg={it.msg} />;
            if (it.kind === 'assistant') {
              const m = it.msg;
              const interrupted = !!(m.meta && m.meta.interrupted);
              const { content, reasoning } = splitInlineThink(m.content, m.reasoning);
              const showReasoning = level !== 'answer';
              const showTools = level === 'everything';
              return (
                <div key={`a-${m.seq}`} className="msg msg--assistant" data-testid="msg-assistant">
                  <div className="msg__orb"><AssistantOrb /></div>
                  <div className="msg__col">
                    {showReasoning && reasoning ? <ReasoningBlock text={reasoning} /> : null}
                    {content ? (() => {
                      const rev = revealRef.current;
                      const sid = m.meta?.stream_id ? String(m.meta.stream_id) : '';
                      const startAt = rev && sid && rev.streamId === sid ? rev.revealed : content.length;
                      if (startAt < content.length) {
                        return <FinishMessage text={content} startAt={startAt} onDone={() => { if (revealRef.current?.streamId === sid) revealRef.current = null; }} />;
                      }
                      return <Markdown text={content} />;
                    })() : (!m.tool_calls?.length ? <div className="muted" style={{ fontSize: 12.5 }}>{interrupted ? '(interrupted)' : '(empty response)'}</div> : null)}
                    {interrupted && <span className="badge badge--amber">interrupted</span>}
                    {showTools && it.calls.map((c) => (
                      <div key={c.id} className="msg__tool">
                        <ToolCard call={c} result={it.results.get(c.id)} waitingApproval={it.approvals.some((a) => a.tool_call_id === c.id)} />
                        {it.approvals.filter((a) => a.tool_call_id === c.id).map((a) => <ApprovalCard key={a.id} approval={a} />)}
                        {it.questions.filter((q) => q.tool_call_id === c.id).map((q) => <QuestionCard key={q.id} question={q} />)}
                      </div>
                    ))}
                    {!showTools && it.calls.map((c) => {
                      const approvals = it.approvals.filter((a) => a.tool_call_id === c.id);
                      const questions = it.questions.filter((q) => q.tool_call_id === c.id);
                      if (!approvals.length && !questions.length) return null;
                      return (
                        <div key={c.id} className="msg__tool">
                          {approvals.map((a) => <ApprovalCard key={a.id} approval={a} />)}
                          {questions.map((q) => <QuestionCard key={q.id} question={q} />)}
                        </div>
                      );
                    })}
                    {(showTools || content || (showReasoning && !!reasoning)) && <AssistantMeta msg={m} />}
                  </div>
                </div>
              );
            }
            if (it.kind === 'collapsed') {
              return (
                <div
                  key={`c-${it.count}-${it.names.join('-')}`}
                  className="steps-hidden"
                  data-testid="steps-hidden"
                  data-count={it.count}
                  title={`${it.count} intermediate step${it.count === 1 ? '' : 's'} (${it.names.join(', ')}) hidden by the transcript detail setting. Change it in Settings → Appearance → Chat transcript.`}
                >
                  <ChevronRight size={12} />
                  <span>{it.count} step{it.count === 1 ? '' : 's'} hidden{it.names.length ? ` · ${it.names.join(', ')}` : ''}</span>
                </div>
              );
            }
            if (it.kind === 'live') {
              return (
                <LiveMessage
                  key={`live-${it.streamId}`} streamId={it.streamId} text={it.text} reasoning={it.reasoning}
                  showReasoning={level !== 'answer'}
                  onGrow={(sid, revealed) => {
                    revealRef.current = { streamId: sid, revealed };
                    if (atBottomRef.current) scrollToBottom();
                  }}
                />
              );
            }
            if (it.kind === 'error') {
              return (
                <div key={`err-${it.message.slice(0, 24)}`} className="error-card" data-testid="error-card">
                  <div className="error-card__icon"><AlertTriangle size={18} /></div>
                  <div className="grow">
                    <div className="error-card__title">The run stopped</div>
                    <div className="error-card__msg">{it.message}</div>
                    <div className="error-card__hint">Fix the cause (Settings → Providers / model) and retry, or send a new message.</div>
                  </div>
                  <div className="error-card__actions">
                    <button className="btn btn--secondary btn--sm" onClick={retry} disabled={retrying} data-testid="retry-run">
                      <RotateCcw size={13} className={retrying ? 'spin' : ''} /> Retry
                    </button>
                    <button className="btn btn--ghost btn--sm" onClick={() => setDismissedError(it.message)}>Dismiss</button>
                  </div>
                </div>
              );
            }
            if (it.kind === 'changes') return <ChangesCard key="changes" task={task} detail={detail} />;
            return null;
          })}

          {leftoverApprovals.map((a) => <ApprovalCard key={a.id} approval={a} />)}
          {leftoverQuestions.map((q) => <QuestionCard key={q.id} question={q} />)}

          {task.status === 'interrupted' && (
            <div className="error-card" data-testid="error-card">
              <div className="error-card__icon"><AlertTriangle size={18} /></div>
              <div className="grow">
                <div className="error-card__title">Interrupted</div>
                <div className="error-card__msg">{task.error || 'The server restarted while this task was running.'}</div>
              </div>
              <div className="error-card__actions">
                <button className="btn btn--secondary btn--sm" onClick={retry}>
                  <RotateCcw size={13} /> Continue
                </button>
              </div>
            </div>
          )}
        </div>
      </div>

      {!atBottom && (
        <button className="chat__tobottom" onClick={() => scrollToBottom(true)} title="Scroll to the latest message">
          <ArrowDown size={15} />
        </button>
      )}

      <Composer task={task} detail={detail} />
    </div>
  );
}

export default ChatTab;
