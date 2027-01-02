/* Chat tab: transcript (user / assistant / tool / approvals / questions), live stream, composer. */

import { Fragment, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, ArrowDown, Brain, Check, ChevronDown, ChevronRight, Copy, FileCode2, FileDiff, Loader2, RotateCcw, Sparkles, Terminal } from 'lucide-react';
import { api } from '../lib/api';
import { copyText } from '../lib/clipboard';
import { cls, clockTime, fmtCost, fmtDuration, fmtNumber, fmtTokens, shortModel } from '../lib/format';
import { statusLetter } from '../components/DiffView';
import { useLiveStore, useStore, type DetailState, type LiveState } from '../lib/store';
import type { Approval, Attachment, Message, Question, Task, ToolCall } from '../lib/types';
import { GeneratedImages, UserAttachments } from '../components/AttachmentView';
import { ApprovalCard } from './chat/ApprovalCard';
import { Composer } from './chat/Composer';
import { Markdown } from './chat/Markdown';
import { QuestionCard } from './chat/QuestionCard';
import { ToolCard } from './chat/ToolCard';
import { useSmoothText } from './chat/useSmoothText';

type TurnStep = {
  msg: Message;
  content: string; // content after splitting an inline <think> block out
  reasoning: string; // reasoning + inline think text
  calls: ToolCall[];
  results: Map<string, Message>;
  approvals: Approval[];
  questions: Question[];
  interrupted: boolean;
};

type Item =
  | { kind: 'user'; msg: Message }
  | { kind: 'summary'; msg: Message }
  | { kind: 'bg'; msg: Message }
  | { kind: 'turn'; key: string; rounds: TurnStep[]; answer: TurnStep | null; startedAt: number | null; durationMs: number }
  | { kind: 'error'; message: string }
  | { kind: 'changes' };

type ChatDetail = 'everything' | 'thinking' | 'answer';

function AssistantOrb({ pulse }: { pulse?: boolean }) {
  return (
    <span className={cls('orb', pulse && 'orb--pulse')} aria-hidden="true">
      <svg viewBox="0 0 32 32" width="13" height="13"><path d="M22.6 10.4c-1.3-1.7-3.4-2.5-5.8-2.5-3.7 0-6.6 2.1-6.6 5.2 0 2.8 1.9 4.3 5.1 5.1l2.2.5c1.6.4 2.5 1 2.5 2.1 0 1.2-1.2 2-3 2-1.9 0-3.4-.8-4.4-2.3l-2.5 2.1c1.4 2.2 3.8 3.4 6.8 3.4 4 0 6.8-2.1 6.8-5.4 0-2.8-1.8-4.3-5.2-5.2l-2.2-.5c-1.5-.4-2.4-.9-2.4-2 0-1.1 1.1-1.8 2.6-1.8 1.5 0 2.7.6 3.6 1.7l2.3-1.4z" fill="#fff" /></svg>
    </span>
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

/** The streaming answer text (reasoning lives in the turn's single thinking section). */
function LiveText({ streamId, text, onGrow }: { streamId: string; text: string; onGrow?: (streamId: string, revealed: number) => void }) {
  const { text: shown, revealed, total } = useSmoothText(text, true);
  const lastRef = useRef(-1);
  useEffect(() => {
    if (revealed !== lastRef.current) {
      lastRef.current = revealed;
      onGrow?.(streamId, revealed);
    }
  }, [revealed, streamId, onGrow]);
  if (total === 0) return null;
  return (
    <div className="msg msg--assistant is-live" data-testid="live-message" data-stream-id={streamId}>
      <div className="msg__orb"><AssistantOrb pulse /></div>
      <div className="msg__col">
        <div className="live-text" data-testid="live-text" data-revealed={revealed} data-total={total}>
          <Markdown text={shown} streaming />
          <span className="caret" data-testid="live-caret" />
        </div>
      </div>
    </div>
  );
}

/** Records the very start of a stream (revealed=0) as soon as any live frame exists, even
 * while only reasoning is streaming and the answer bubble is not mounted yet. If the final
 * message lands before the live text had a paint, AnswerMessage hands off to FinishMessage
 * from 0 instead of snapping the whole answer in. */
function LiveRevealStart({ streamId, onGrow }: { streamId: string; onGrow: (streamId: string, revealed: number) => void }) {
  const fired = useRef('');
  useEffect(() => {
    if (fired.current === streamId) return;
    fired.current = streamId;
    onGrow(streamId, 0);
  }, [streamId, onGrow]);
  return null;
}

/** Subscribes to the live stream of one task — token flushes only re-render this slot, not
 * the whole TaskView/ChatTab transcript. While a stream is active without answer text the
 * thinking section already shows the single "Thinking" indicator, so this renders nothing
 * there (except in Answers-only mode, where the thinking section is hidden). */
function LiveSlot({ taskId, level, onGrow }: { taskId: string; level: ChatDetail; onGrow: (streamId: string, revealed: number) => void }) {
  const live = useLiveStore((s) => s.streams[taskId]);
  if (!live) return null;
  return (
    <>
      <LiveRevealStart streamId={live.streamId} onGrow={onGrow} />
      {!live.text ? (
        level === 'answer' ? (
          <div className="thinking-line" data-testid="thinking-line">
            <Brain size={14} className="spin-slow" /> Thinking<span className="dots"><i>.</i><i>.</i><i>.</i></span>
          </div>
        ) : null
      ) : (
        <LiveText streamId={live.streamId} text={live.text} onGrow={onGrow} />
      )}
    </>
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
  const raw = content || '';
  const idx = raw.search(/\n\n<(referenced-context|workflow-status|attachments)>|^<attachments>/);
  return (idx >= 0 ? raw.slice(0, idx) : raw).trim();
}

function stripEmbeddedImages(content: string, images: Attachment[]): string {
  // Images are rendered inline below the message; drop the MEDIA: / local-markdown tokens
  // the model wrote for them so they are not shown twice (or as broken links).
  let text = content || '';
  for (const img of images) {
    const path = img.source_path;
    if (!path) continue;
    const escaped = path.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    text = text.replace(new RegExp(`\\n?\\s*MEDIA:\\s*${escaped}\\s*`, 'gi'), '\n');
    text = text.replace(new RegExp(`!\\[[^\\]]*\\]\\(${escaped}(?:\\s+"[^"]*")?\\)`, 'g'), '');
  }
  text = text.replace(/^[ \t]*MEDIA:[ \t]*\S+\.(?:png|jpe?g|gif|webp|bmp)[ \t]*$/gim, '');
  // Local markdown image links rendered inline by us (remote http/data URLs stay as markdown).
  text = text.replace(/!\[([^\]]*)\]\((?!https?:|data:|blob:)[^)\s]+(?:\s+"[^"]*")?\)/g, '$1');
  return text.replace(/\n{3,}/g, '\n\n').trim();
}

function UserMessage({ msg }: { msg: Message }) {
  const steer = !!(msg.meta && msg.meta.steer);
  const toast = useStore((s) => s.toast);
  const refs: { path: string; symbol?: string | null; missing?: boolean }[] = Array.isArray(msg.meta?.refs) ? msg.meta!.refs : [];
  const attachments: Attachment[] = Array.isArray(msg.meta?.attachments) ? msg.meta!.attachments : [];
  const text = cleanUserContent(msg.content);
  const [copied, setCopied] = useState(false);
  const copyPrompt = async () => {
    const ok = await copyText(text);
    if (!ok) {
      toast('error', 'Copy failed', 'Your browser blocked clipboard access.');
      return;
    }
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1400);
  };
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
          <UserAttachments attachments={attachments} />
        </div>
        <div className="msg__meta">
          {steer && <span className="badge badge--violet">steered</span>}
          <button
            type="button" className={cls('msg__copy', copied && 'is-copied')}
            title={copied ? 'Copied' : 'Copy prompt'} aria-label={copied ? 'Copied' : 'Copy prompt'}
            data-testid="copy-user-message" onClick={copyPrompt}
          >
            {copied ? <Check size={11} /> : <Copy size={11} />}
          </button>
          <span>{clockTime(msg.created_at)}</span>
        </div>
      </div>
    </div>
  );
}

function AssistantMeta({ msg }: { msg: Message }) {
  const u = msg.usage;
  if (!u) return null;
  return (
    <div className="msg__assistant-meta">
      <span>{shortModel((msg.meta && msg.meta.model) || '')}</span>
      <span>↑ {fmtTokens(u.input_tokens)}</span>
      <span>↓ {fmtTokens(u.output_tokens)}</span>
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
            <span className={cls('dfile__status', `tone-${statusLetter(f.status).tone}`)}>{f.status}</span>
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

/** One collapsible thinking section per user turn: every round's reasoning, intermediate
 * narration and (in `everything` mode) its tool cards, collapsed by default. An active turn
 * shows its in-progress round inside this same section — the header word "Thinking" appears
 * once, and when the round completes it is appended to the history and the round count grows. */
function TurnThinking({ rounds, answerSeq, showTools, active, live, startedAt, durationMs = 0 }: {
  rounds: TurnStep[]; answerSeq: number | null; showTools: boolean; active: boolean; live?: LiveState | null;
  startedAt?: number | null; durationMs?: number;
}) {
  const [open, setOpen] = useState(false);
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    if (!active || !startedAt) return;
    setNowMs(Date.now());
    const timer = window.setInterval(() => setNowMs(Date.now()), 250);
    return () => window.clearInterval(timer);
  }, [active, startedAt]);
  const visible = rounds.filter((step) => (step.msg.seq === answerSeq ? !!step.reasoning : !!(step.reasoning || step.content || step.calls.length || step.interrupted)));
  const roundCount = visible.length;
  const liveReasoning = active ? (live?.reasoning || '') : '';
  const liveText = active ? (live?.text || '') : '';
  const liveExists = active && !!live;
  const liveWaiting = liveExists && !liveReasoning && !liveText;
  const showLiveRound = active && (!!liveReasoning || liveWaiting);
  // While answer text is streaming after the thinking (no live reasoning), the header is a
  // finished "Thought" history section; while waiting/reasoning (or before any stream) it is
  // the single "Thinking" indicator.
  const thinkingActive = active && (!liveExists || !!liveReasoning || !liveText);
  if (roundCount === 0 && !showLiveRound) return null;
  const toolCount = rounds.reduce((n, r) => n + r.calls.length, 0);
  const usage = rounds.reduce(
    (acc, r) => {
      const u = r.msg.usage;
      if (u) {
        acc.input += Number(u.input_tokens || 0);
        acc.cached += Number(u.cached_tokens || 0);
        acc.output += Number(u.output_tokens || 0);
      }
      return acc;
    },
    { input: 0, cached: 0, output: 0 },
  );
  const tokens = usage.input + usage.output;
  const elapsedMs = active && startedAt
    ? Math.max(0, nowMs - startedAt * 1000)
    : durationMs;
  const durationText = fmtDuration(elapsedMs);
  const base = thinkingActive ? 'Thinking' : 'Thought';
  const tag = roundCount > 1
    ? `${base} · ${roundCount} rounds`
    : (roundCount === 1 && thinkingActive ? `${base} · 1 round` : base);
  const meta: { testId: string; title: string; text: string }[] = [];
  if (durationText) {
    meta.push({
      testId: 'turn-duration',
      title: active ? 'Elapsed time for this turn' : `Total time for this turn — all ${rounds.length} model round${rounds.length === 1 ? '' : 's'} and tool calls`,
      text: durationText,
    });
  }
  if (tokens > 0) {
    meta.push({
      testId: 'turn-tokens',
      title: `Tokens this turn — input ${fmtNumber(usage.input)} (cached ${fmtNumber(usage.cached)}), output ${fmtNumber(usage.output)}`,
      text: `${fmtTokens(tokens)} tok`,
    });
  }
  if (toolCount > 0) {
    meta.push({ testId: 'turn-tools', title: '', text: `${toolCount} tool${toolCount === 1 ? '' : 's'}` });
  }
  return (
    <div
      className={cls('turn-thinking', thinkingActive && 'is-live', open && 'is-open')}
      data-testid="turn-thinking" data-open={open ? '1' : '0'} data-rounds={roundCount}
      data-steps={rounds.length} data-live={thinkingActive ? '1' : '0'}
    >
      <button
        type="button" className="reasoning__head" aria-expanded={open} aria-label={open ? 'Hide thinking' : 'Show thinking'}
        onClick={() => setOpen((o) => !o)} data-testid="turn-thinking-toggle"
      >
        <Brain size={12} className={cls(thinkingActive && 'spin-slow')} />
        <span className="reasoning__label">
          <span className="reasoning__tag">{tag}</span>
        </span>
        {meta.map((m, i) => (
          <Fragment key={m.testId}>
            {i > 0 && <span className="reasoning__dot" aria-hidden="true">·</span>}
            <span className="reasoning__meta" data-testid={m.testId} title={m.title || undefined}>{m.text}</span>
          </Fragment>
        ))}
        {open ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
      </button>
      {open && (
        <div className="turn-thinking__body" data-testid="turn-thinking-body">
          {visible.map((step, shown) => {
            const isAnswer = step.msg.seq === answerSeq;
            const u = step.msg.usage;
            const toolNames = step.calls.map((c) => c.name).filter((n, i, a) => a.indexOf(n) === i);
            return (
              <div className="turnstep" key={step.msg.seq} data-testid="turn-step">
                <div className="turnstep__head">
                  <span className="turnstep__round">Round {shown + 1}</span>
                  <span>{clockTime(step.msg.created_at)}</span>
                  {u ? <span>↑ {fmtTokens(u.input_tokens)} ↓ {fmtTokens(u.output_tokens)}{u.latency_ms ? ` · ${(u.latency_ms / 1000).toFixed(1)}s` : ''}</span> : null}
                </div>
                {step.reasoning ? <div className="turnstep__reasoning" data-testid="turnstep-reasoning">{step.reasoning}</div> : null}
                {!isAnswer && step.content ? <div className="turnstep__text"><Markdown text={stripEmbeddedImages(step.content, Array.isArray(step.msg.meta?.images) ? step.msg.meta!.images : [])} /></div> : null}
                {!isAnswer && Array.isArray(step.msg.meta?.images) && step.msg.meta!.images.length > 0 ? (
                  <GeneratedImages images={step.msg.meta!.images} testId="step-generated-image" />
                ) : null}
                {!isAnswer && showTools && step.calls.length > 0 && (
                  <div className="turnstep__tools">
                    {step.calls.map((c) => (
                      <ToolCard key={c.id} call={c} result={step.results.get(c.id)} waitingApproval={step.approvals.some((a) => a.tool_call_id === c.id)} />
                    ))}
                  </div>
                )}
                {!isAnswer && !showTools && step.calls.length > 0 && (
                  <div className="turnstep__used" data-testid="turnstep-used">tools: {toolNames.join(', ')}</div>
                )}
                {step.interrupted ? <span className="badge badge--amber">interrupted</span> : null}
              </div>
            );
          })}
          {showLiveRound && (
            <div className="turnstep turnstep--live" data-testid="turn-step-live" data-round={roundCount + 1}>
              <div className="turnstep__head">
                <span className="turnstep__round">Round {roundCount + 1}</span>
                <span className="turnstep__live"><Loader2 size={10} className="spin" /> live</span>
              </div>
              {liveReasoning ? (
                <div className="turnstep__reasoning" data-testid="turnstep-live-reasoning">
                  {liveReasoning}<span className="caret" />
                </div>
              ) : (
                <div className="turnstep__waiting" data-testid="turnstep-live-waiting">Waiting for the model…</div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** Subscribes to the live stream only for the active turn's thinking section, so token
 * flushes re-render just this card instead of the whole transcript. */
function ActiveTurnThinking({ taskId, rounds, answerSeq, showTools, startedAt }: {
  taskId: string; rounds: TurnStep[]; answerSeq: number | null; showTools: boolean; startedAt?: number | null;
}) {
  const live = useLiveStore((s) => s.streams[taskId]);
  return <TurnThinking rounds={rounds} answerSeq={answerSeq} showTools={showTools} active startedAt={startedAt} live={live} />;
}

/** The final (tool-free) answer of a turn — clean markdown, no per-step thinking boxes. */
function AnswerMessage({ step, revealRef }: { step: TurnStep; revealRef: { current: { streamId: string; revealed: number } | null } }) {
  const m = step.msg;
  const images: Attachment[] = Array.isArray(m.meta?.images) ? m.meta!.images : [];
  return (
    <div className="msg msg--assistant" data-testid="msg-assistant">
      <div className="msg__orb"><AssistantOrb /></div>
      <div className="msg__col">
        {step.content ? (() => {
          const rev = revealRef.current;
          const sid = m.meta?.stream_id ? String(m.meta.stream_id) : '';
          const startAt = rev && sid && rev.streamId === sid ? rev.revealed : step.content.length;
          if (startAt < step.content.length && images.length === 0) {
            return <FinishMessage text={step.content} startAt={startAt} onDone={() => { if (revealRef.current?.streamId === sid) revealRef.current = null; }} />;
          }
          return <Markdown text={stripEmbeddedImages(step.content, images)} />;
        })() : (
          !images.length && <div className="muted" style={{ fontSize: 12.5 }}>{step.interrupted ? '(interrupted)' : '(empty response)'}</div>
        )}
        <GeneratedImages images={images} />
        {step.interrupted && <span className="badge badge--amber">interrupted</span>}
        <AssistantMeta msg={m} />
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
  const liveActive = useLiveStore((s) => !!s.streams[task.id]);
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
    let steps: TurnStep[] = [];
    let lastAssistantFinal = false;
    let turnStartedAt: number | null = null;

    // Consecutive assistant steps belong to one user turn; its last tool-free step is the
    // answer, everything before it (reasoning, narration, tool calls) is the thinking.
    const flushTurn = () => {
      if (!steps.length) return;
      const rounds = steps;
      steps = [];
      const last = rounds[rounds.length - 1];
      const first = rounds[0];
      const answer = last.calls.length === 0 && !last.interrupted ? last : null;
      // Total wall time for the whole turn (model rounds + tool execution + approvals), from
      // the triggering user message until the last assistant step was persisted.
      const started = turnStartedAt ?? (first.msg.created_at - (first.msg.usage?.latency_ms || 0) / 1000);
      const endAt = rounds.reduce((mx, r) => Math.max(mx, r.msg.created_at || 0), 0) || last.msg.created_at;
      const durationMs = Math.max(0, Math.round((endAt - started) * 1000));
      out.push({ kind: 'turn', key: `t-${rounds[0].msg.seq}`, rounds, answer, startedAt: turnStartedAt, durationMs });
      turnStartedAt = null;
    };

    for (const m of msgs) {
      if (!m.active) continue;
      if (m.role === 'user') {
        // loop-internal nudges (length / empty / verify / budget / compaction) are not chat
        if (m.meta && m.meta.kind === 'nudge') continue;
        flushTurn();
        turnStartedAt = m.created_at;
        if (m.meta && m.meta.kind === 'background_result') out.push({ kind: 'bg', msg: m });
        else if (m.meta && m.meta.kind === 'summary') out.push({ kind: 'summary', msg: m });
        else out.push({ kind: 'user', msg: m });
        lastAssistantFinal = false;
      } else if (m.role === 'assistant') {
        const calls = m.tool_calls || [];
        const ids = new Set(calls.map((c) => c.id));
        const approvals = detail.pendingApprovals.filter((a) => a.tool_call_id && ids.has(a.tool_call_id));
        const questions = detail.pendingQuestions.filter((q) => q.tool_call_id && ids.has(q.tool_call_id));
        approvals.forEach((a) => attachedApprovals.add(a.id));
        questions.forEach((q) => attachedQuestions.add(q.id));
        const { content, reasoning } = splitInlineThink(m.content, m.reasoning);
        steps.push({
          msg: m, content, reasoning, calls, results: toolResults, approvals, questions,
          interrupted: !!(m.meta && m.meta.interrupted),
        });
        lastAssistantFinal = calls.length === 0 && !(m.meta && m.meta.interrupted);
      }
    }
    flushTurn();
    if (task.status === 'error' && task.error && dismissedError !== task.error) out.push({ kind: 'error', message: task.error });
    const hasChanges = !!detail.changes && detail.changes.files.length > 0;
    if (hasChanges && lastAssistantFinal && !liveActive && !running) out.push({ kind: 'changes' });

    return {
      items: out,
      leftoverApprovals: detail.pendingApprovals.filter((a) => !attachedApprovals.has(a.id)),
      leftoverQuestions: detail.pendingQuestions.filter((q) => !attachedQuestions.has(q.id)),
    };
  }, [detail.messages, detail.pendingApprovals, detail.pendingQuestions, detail.changes, task.status, task.error, dismissedError, running, liveActive]);
  const lastTurnKey = [...items].reverse().find((it) => it.kind === 'turn')?.key;
  const lastItem = items.length ? items[items.length - 1] : null;
  const hasActiveTurn = !!lastItem && lastItem.kind === 'turn' && running && !lastItem.answer;
  const lastUserLike = [...items].reverse().find((it) => it.kind === 'user' || it.kind === 'bg' || it.kind === 'summary');
  const activeStartedAt = lastUserLike && (lastUserLike.kind === 'user' || lastUserLike.kind === 'bg' || lastUserLike.kind === 'summary')
    ? lastUserLike.msg.created_at
    : null;

  const scrollToBottom = useCallback((smooth = false) => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? 'smooth' : 'auto' });
    setAtBottom(true);
  }, []);

  const handleLiveGrow = useCallback((sid: string, revealed: number) => {
    const cur = revealRef.current;
    if (cur && cur.streamId === sid) cur.revealed = revealed;
    else revealRef.current = { streamId: sid, revealed };
    if (atBottomRef.current) scrollToBottom();
  }, [scrollToBottom]);

  useEffect(() => {
    setAtBottom(true);
    setDismissedError(null);
    requestAnimationFrame(() => scrollToBottom());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [task.id]);

  useLayoutEffect(() => {
    if (atBottom) scrollToBottom();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detail.messages.length, liveActive, detail.pendingApprovals.length, detail.pendingQuestions.length, detail.changes?.summary.files]);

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
            <div className={cls('chat-empty', task.kind !== 'quick' && 'chat-empty--task')} data-testid="chat-empty">
              {task.kind === 'quick' ? (
                <>
                  <AssistantOrb />
                  <div className="chat-empty__title">Quick chat — just you and the model</div>
                  <div className="chat-empty__sub">
                    No project context here: just the quick-chat system prompt (editable in Settings → Context &amp; learning). No workspace, files or memory — web search and page reading are available, and you can switch skills on in the header.
                  </div>
                  <div className="chat-empty__tips">
                    <span><Check size={12} /> Fast answers without loading a repository</span>
                    <span><Check size={12} /> Web search &amp; page reading when you need current info</span>
                    <span><Check size={12} /> Attach images or files with the clip (or paste/drop them)</span>
                  </div>
                </>
              ) : (
                <div className="chat-empty__help" data-testid="chat-empty-help">
                  Type <span className="kbd">@</span> to reference files or functions like <span className="mono">@src/app.ts#main</span>
                </div>
              )}
            </div>
          )}

          {items.map((it) => {
            if (it.kind === 'user') return <UserMessage key={`u-${it.msg.seq}`} msg={it.msg} />;
            if (it.kind === 'summary') return <SummaryBlock key={`s-${it.msg.seq}`} msg={it.msg} />;
            if (it.kind === 'bg') {
              const bg = (it.msg.meta?.background || {}) as { id?: string; command?: string; status?: string; exit_code?: number | null };
              const command = bg.command || 'shell command';
              const state = bg.status === 'exited' ? 'finished' : bg.status === 'killed' ? 'stopped' : (bg.status || 'update');
              return (
                <div key={`bg-${it.msg.seq}`} className="bg-notice" data-testid="background-notice" title={command}>
                  <span className="bg-notice__line" />
                  <span className="bg-notice__chip">
                    <Terminal size={12} />
                    Background command {state}{bg.exit_code != null ? ` · exit ${bg.exit_code}` : ''}
                    <span className="bg-notice__cmd">{command}</span>
                  </span>
                  <span className="bg-notice__line" />
                </div>
              );
            }
            if (it.kind === 'turn') {
              const pendingApprovals = it.rounds.flatMap((r) => r.approvals);
              const pendingQuestions = it.rounds.flatMap((r) => r.questions);
              const isActiveTurn = running && it.key === lastTurnKey && !it.answer;
              return (
                <div key={it.key} className="turn" data-testid="turn">
                  {level !== 'answer' && (
                    isActiveTurn ? (
                      <ActiveTurnThinking
                        taskId={task.id}
                        rounds={it.rounds}
                        answerSeq={it.answer ? it.answer.msg.seq : null}
                        showTools={level === 'everything'}
                        startedAt={it.startedAt}
                      />
                    ) : (
                      <TurnThinking
                        rounds={it.rounds}
                        answerSeq={it.answer ? it.answer.msg.seq : null}
                        showTools={level === 'everything'}
                        active={false}
                        durationMs={it.durationMs}
                      />
                    )
                  )}
                  {pendingApprovals.map((a) => <ApprovalCard key={a.id} approval={a} />)}
                  {pendingQuestions.map((q) => <QuestionCard key={q.id} question={q} />)}
                  {it.answer && <AnswerMessage step={it.answer} revealRef={revealRef} />}
                </div>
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

          {/* A fresh turn (no persisted assistant step yet) still gets the one live thinking
              section; once the first step lands it is the same turn's section above. */}
          {running && !hasActiveTurn && level !== 'answer' && (
            <div className="turn" data-testid="turn">
              <ActiveTurnThinking
                taskId={task.id}
                rounds={[]}
                answerSeq={null}
                showTools={level === 'everything'}
                startedAt={activeStartedAt}
              />
            </div>
          )}

          <LiveSlot taskId={task.id} level={level} onGrow={handleLiveGrow} />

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
