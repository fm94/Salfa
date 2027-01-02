/* Task workflow tab: the agent's live execution plan (planned steps, added steps, progress). */

import { useMemo, useState } from 'react';
import {
  Activity, AlertTriangle, ArrowRight, Check, CheckCircle2, Circle, Clock, History,
  ListChecks, Loader2, Play, SkipForward, Target, Workflow as WorkflowIcon,
} from 'lucide-react';
import { useStore } from '../lib/store';
import { cls, dateTime, relativeTime } from '../lib/format';
import type { Task, WorkflowHistoryEvent, WorkflowPlan, WorkflowStep, WorkflowStepStatus } from '../lib/types';
import { Button } from '../components/ui';

const STATUS_META: Record<WorkflowStepStatus, { label: string; tone: string; icon: typeof Circle }> = {
  pending: { label: 'Pending', tone: 'pending', icon: Circle },
  in_progress: { label: 'In progress', tone: 'in_progress', icon: Loader2 },
  done: { label: 'Done', tone: 'done', icon: Check },
  skipped: { label: 'Skipped', tone: 'skipped', icon: SkipForward },
  blocked: { label: 'Blocked', tone: 'blocked', icon: AlertTriangle },
};

const ACTION_LABEL: Record<string, string> = {
  planned: 'Plan created',
  added: 'Step added',
  started: 'Started',
  in_progress: 'Started',
  done: 'Completed',
  skipped: 'Skipped',
  blocked: 'Blocked',
  pending: 'Reopened',
  updated: 'Note updated',
};

function StepIcon({ status, size = 14 }: { status: WorkflowStepStatus; size?: number }) {
  const meta = STATUS_META[status] || STATUS_META.pending;
  const Icon = meta.icon;
  return <Icon size={size} className={status === 'in_progress' ? 'spin' : undefined} />;
}

function stepDuration(step: WorkflowStep): string {
  const start = step.started_at;
  const end = step.completed_at;
  if (!start) return '';
  if (!end) return step.status === 'in_progress' ? 'running' : '';
  const secs = Math.max(0, Math.round(end - start));
  if (secs < 60) return `${secs}s`;
  const mins = Math.floor(secs / 60);
  if (mins < 60) return `${mins}m ${secs % 60}s`;
  return `${Math.floor(mins / 60)}h ${mins % 60}m`;
}

function StepNode({ step }: { step: WorkflowStep }) {
  const meta = STATUS_META[step.status] || STATUS_META.pending;
  const added = step.origin === 'added';
  const dur = stepDuration(step);
  return (
    <article
      className={cls('wf-step', `is-${meta.tone}`, added && 'is-added', `origin-${step.origin}`)}
      data-testid="wf-step"
      data-step-id={step.id}
      data-status={step.status}
      data-origin={step.origin}
    >
      <header className="wf-step__head">
        <span className="wf-step__id mono">{step.id}</span>
        <span className={cls('wf-step__status', `is-${meta.tone}`)} title={meta.label}>
          <StepIcon status={step.status} />
          {meta.label}
        </span>
        <span className={cls('wf-step__origin', added ? 'is-added' : 'is-planned')} title={added ? 'Added while executing the task (not in the initial plan)' : 'Part of the initial plan'}>
          {added ? 'Added later' : 'Planned'}
        </span>
      </header>
      <h3 className="wf-step__title">{step.title}</h3>
      {step.description && <p className="wf-step__desc">{step.description}</p>}
      {step.note && (
        <div className="wf-step__note" data-testid="wf-step-note">
          <Activity size={11} />
          <span>{step.note}</span>
        </div>
      )}
      <footer className="wf-step__foot">
        {step.started_at ? <span title={`Started ${dateTime(step.started_at)}`}><Play size={10} />{dateTime(step.started_at)}</span> : <span className="muted">not started</span>}
        {step.completed_at && <span title={`Completed ${dateTime(step.completed_at)}`}><CheckCircle2 size={10} />{dateTime(step.completed_at)}</span>}
        {dur && <span className="wf-step__dur"><Clock size={10} />{dur}</span>}
      </footer>
    </article>
  );
}

function TimelineEvent({ ev }: { ev: WorkflowHistoryEvent }) {
  return (
    <li className={cls('wf-event', `is-${ev.action}`)} data-testid="wf-event" data-action={ev.action}>
      <span className="wf-event__dot" />
      <div className="wf-event__body">
        <div className="wf-event__head">
          <b>{ACTION_LABEL[ev.action] || ev.action}</b>
          {ev.step_id && <span className="wf-event__step mono">{ev.step_id}</span>}
          <span className="wf-event__title">{ev.title}</span>
          <time className="wf-event__time" title={dateTime(ev.at)}>{relativeTime(ev.at)}</time>
        </div>
        {ev.note && <div className="wf-event__note">{ev.note}</div>}
      </div>
    </li>
  );
}

function PlanBreakdown({ plan, steps }: { plan: WorkflowPlan; steps: WorkflowStep[] }) {
  const planned = steps.filter((s) => s.origin === 'planned');
  const added = steps.filter((s) => s.origin === 'added');
  const pending = steps.filter((s) => s.status === 'pending' || s.status === 'in_progress');
  const done = steps.filter((s) => s.status === 'done');
  const skipped = steps.filter((s) => s.status === 'skipped');
  const blocked = steps.filter((s) => s.status === 'blocked');
  return (
    <div className="wf-breakdown" data-testid="wf-breakdown">
      <div className="wf-breakdown__col">
        <div className="wf-breakdown__head"><ListChecks size={13} /> Initial plan ({planned.length})</div>
        {planned.length === 0 ? <div className="wf-muted">No planned steps.</div> : (
          <ul className="wf-list">
            {planned.map((s) => (
              <li key={s.id} className={cls(`is-${s.status}`)} data-testid="wf-planned-step" data-step-id={s.id}>
                <StepIcon status={s.status} size={12} />
                <span className="mono wf-list__id">{s.id}</span>
                <span className="wf-list__title">{s.title}</span>
                <span className="wf-list__status">{STATUS_META[s.status]?.label || s.status}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="wf-breakdown__col">
        <div className="wf-breakdown__head"><Activity size={13} /> Added while executing ({added.length})</div>
        {added.length === 0 ? <div className="wf-muted">Nothing was added later — the task followed its initial plan.</div> : (
          <ul className="wf-list">
            {added.map((s) => (
              <li key={s.id} className={cls(`is-${s.status}`, 'is-added')} data-testid="wf-added-step" data-step-id={s.id}>
                <StepIcon status={s.status} size={12} />
                <span className="mono wf-list__id">{s.id}</span>
                <span className="wf-list__title">{s.title}</span>
                <span className="wf-list__status">{STATUS_META[s.status]?.label || s.status}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="wf-breakdown__summary">
        <span className="wf-chip is-done"><Check size={11} />{done.length} done</span>
        {pending.length > 0 && <span className="wf-chip is-open"><Loader2 size={11} />{pending.length} open</span>}
        {skipped.length > 0 && <span className="wf-chip is-skipped"><SkipForward size={11} />{skipped.length} skipped</span>}
        {blocked.length > 0 && <span className="wf-chip is-blocked"><AlertTriangle size={11} />{blocked.length} blocked</span>}
        {plan.completed_at && <span className="wf-chip is-complete"><CheckCircle2 size={11} />Completed {dateTime(plan.completed_at)}</span>}
      </div>
    </div>
  );
}

export function WorkflowTab({ task }: { task: Task }) {
  const refreshDetail = useStore((s) => s.refreshDetail);
  const sendMessage = useStore((s) => s.sendMessage);
  const [tab, setTab] = useState<'plan' | 'compare' | 'timeline'>('plan');
  const [asking, setAsking] = useState(false);
  const busy = task.status === 'running' || task.status === 'awaiting_approval' || task.status === 'awaiting_input';
  const plan = task.workflow || null;
  const steps = useMemo(
    () => (plan ? [...(plan.steps || [])].sort((a, b) => (a.order ?? 0) - (b.order ?? 0)) : []),
    [plan],
  );
  const history = useMemo(
    () => (plan ? [...(plan.history || [])].sort((a, b) => a.at - b.at) : []),
    [plan],
  );

  const workflowOn = !!task.workflow_enabled;
  if (!plan || steps.length === 0) {
    return (
      <div className="wf wf--empty" data-testid="workflow-tab" data-has-plan="0">
        <div className="wf-empty">
          <div className="wf-empty__icon"><WorkflowIcon size={26} strokeWidth={1.6} /></div>
          <h2 className="wf-empty__title">{workflowOn ? 'Waiting for the agent to plan this task' : 'Workflow planning is off for this task'}</h2>
          <p className="wf-empty__text">
            {workflowOn
              ? 'With the Workflow toggle on, the agent plans the task before starting. The plan appears here as a live diagram and is updated step by step: finished steps turn green, the current step pulses, and anything discovered along the way is added to the flow.'
              : 'The Workflow toggle in the task header is off, so no workflow prompt, tools or status are sent to the model. Turn it on to have the agent generate an execution plan on its next prompt.'}
          </p>
          {workflowOn && (
            <p className="wf-empty__text" data-testid="wf-empty-help">
              No plan yet? If the agent skipped its first planning step, you can ask it to create the plan now —
              it will run one short turn and the diagram appears as soon as it calls <code>workflow_plan</code>.
            </p>
          )}
          <div className="wf-empty__hint">
            <span><Target size={13} /> Plan from your request</span>
            <ArrowRight size={12} />
            <span><Play size={13} /> Steps turn green as they finish</span>
            <ArrowRight size={12} />
            <span><Activity size={13} /> Added steps &amp; full history at the end</span>
          </div>
          <div className="row row--wrap" style={{ gap: 8, justifyContent: 'center' }}>
            <Button
              variant="secondary" size="xs" icon={WorkflowIcon} disabled={busy || asking || !workflowOn}
              title={workflowOn ? undefined : 'Turn on Workflow in the task header first'}
              onClick={async () => {
                setAsking(true);
                try {
                  await sendMessage(task.id, 'Create the execution plan for this task now with workflow_plan (short goal and 2-8 ordered, verifiable steps), then keep it updated with workflow_update as you work.');
                } finally { setAsking(false); }
              }}
              data-testid="wf-ask-plan"
            >
              {asking ? 'Asking…' : busy ? 'Task is running…' : 'Ask agent to create plan'}
            </Button>
            <Button variant="ghost" size="xs" onClick={() => void refreshDetail(task.id)} data-testid="wf-refresh">Refresh</Button>
          </div>
        </div>
      </div>
    );
  }

  const done = steps.filter((s) => s.status === 'done').length;
  const skipped = steps.filter((s) => s.status === 'skipped').length;
  const total = steps.length;
  const active = steps.find((s) => s.status === 'in_progress');
  const addedCount = steps.filter((s) => s.origin === 'added').length;
  const pct = total ? Math.round(((done + skipped) / total) * 100) : 0;
  const finished = !!plan.completed_at;

  return (
    <div className="wf" data-testid="workflow-tab" data-has-plan="1" data-completed={finished ? '1' : '0'}>
      <div className="wf__tabs" role="tablist" aria-label="Workflow views" data-testid="wf-tabs">
        <button
          type="button" role="tab" aria-selected={tab === 'plan'}
          className={cls('wf__tab', tab === 'plan' && 'is-active')}
          onClick={() => setTab('plan')} data-testid="wf-tab-plan"
        >
          <WorkflowIcon size={13} /><span>Execution plan</span>
        </button>
        <button
          type="button" role="tab" aria-selected={tab === 'compare'}
          className={cls('wf__tab', tab === 'compare' && 'is-active')}
          onClick={() => setTab('compare')} data-testid="wf-tab-compare"
        >
          <ListChecks size={13} /><span>Planned vs executed</span>
        </button>
        <button
          type="button" role="tab" aria-selected={tab === 'timeline'}
          className={cls('wf__tab', tab === 'timeline' && 'is-active')}
          onClick={() => setTab('timeline')} data-testid="wf-tab-timeline"
        >
          <History size={13} /><span>Timeline</span>
          {history.length > 0 && <span className="wf__tab-count">{history.length}</span>}
        </button>
      </div>
      <div className="wf__scroll" data-testid="wf-tab-panel" data-tab={tab}>
        {tab === 'plan' && (
          <>
            <header className="wf__head">
              <div className="wf__headtext">
                <div className="wf__eyebrow"><WorkflowIcon size={14} /> Execution plan</div>
                <h2 className="wf__goal" data-testid="wf-goal">{plan.goal}</h2>
                <div className="wf__meta">
                  <span>Planned {dateTime(plan.created_at)}</span>
                  <span>·</span>
                  <span>Updated {relativeTime(plan.updated_at)}</span>
                  {addedCount > 0 && <><span>·</span><span className="wf__meta-added">{addedCount} step{addedCount === 1 ? '' : 's'} added later</span></>}
                </div>
              </div>
              <div className="wf__headscores">
                <div className={cls('wf-score', finished && 'is-complete')} data-testid="wf-progress">
                  <span className="wf-score__num">{done}<small>/{total}</small></span>
                  <span className="wf-score__label">{finished ? 'Complete' : active ? 'In progress' : 'Open'}</span>
                </div>
                <Button variant="ghost" size="xs" onClick={() => void refreshDetail(task.id)} data-testid="wf-refresh">Refresh</Button>
              </div>
            </header>

            <div className="wf__progressbar" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
              <div className={cls('wf__progressfill', finished && 'is-complete')} style={{ width: `${Math.max(2, pct)}%` }} />
            </div>

            <div className="wf__stats">
              <span className="wf-chip is-done"><Check size={11} />{done} done</span>
              {active && <span className="wf-chip is-open"><Loader2 size={11} className="spin" />Working on {active.id}: {active.title}</span>}
              {skipped > 0 && <span className="wf-chip is-skipped"><SkipForward size={11} />{skipped} skipped</span>}
              {steps.some((s) => s.status === 'blocked') && <span className="wf-chip is-blocked"><AlertTriangle size={11} />{steps.filter((s) => s.status === 'blocked').length} blocked</span>}
              {finished && <span className="wf-chip is-complete"><CheckCircle2 size={11} />Workflow complete</span>}
              {!finished && !active && <span className="wf-chip is-skipped"><Clock size={11} />No step active</span>}
            </div>

            <div className="wf-flow-wrap">
              <div className="wf-flow" data-testid="wf-diagram">
                {steps.map((step, i) => (
                  <div key={step.id} className="wf-flow__item">
                    <StepNode step={step} />
                    {i < steps.length - 1 && (
                      <ArrowRight size={16} className={cls('wf-flow__arrow', step.status === 'done' && 'is-done')} aria-hidden />
                    )}
                  </div>
                ))}
              </div>
            </div>
          </>
        )}

        {tab === 'compare' && (
          <section className="wf-panel wf-panel--tab" data-testid="wf-breakdown-panel">
            <PlanBreakdown plan={plan} steps={steps} />
          </section>
        )}

        {tab === 'timeline' && (
          <section className="wf-panel wf-panel--tab" data-testid="wf-timeline-panel">
            {history.length === 0 ? (
              <div className="wf-muted">No events recorded yet.</div>
            ) : (
              <ol className="wf-timeline" data-testid="wf-timeline">
                {history.map((ev) => <TimelineEvent key={ev.id} ev={ev} />)}
              </ol>
            )}
          </section>
        )}
      </div>
    </div>
  );
}

export default WorkflowTab;
