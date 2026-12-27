/* Workflow tab: stage palette (left) + draggable node graph canvas (right).
   A workflow bound to the task is injected into the agent's system prompt as a plan; the
   `workflow_complete` tool marks nodes done and they turn green here. */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  BookOpen, Check, Copy, GitBranch, GripVertical, Loader2, Pencil, Play, Plus, Save, Trash2, Workflow as WorkflowIcon, X,
} from 'lucide-react';
import { api } from '../lib/api';
import { cls, parseErrorText } from '../lib/format';
import { useStore } from '../lib/store';
import type { Task, WorkflowDef, WorkflowEdge, WorkflowNode, WorkflowStage, WorkflowsData } from '../lib/types';
import { Badge, Button, EmptyState, Field, InlineError, Input, Modal, Select, Textarea } from '../components/ui';

const NODE_W = 200;
const NODE_H = 86;

interface DraftWorkflow extends WorkflowDef {
  dirty?: boolean;
}

function topoOrder(wf: WorkflowDef): WorkflowNode[] {
  const nodes = wf.nodes;
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const indeg = new Map(nodes.map((n) => [n.id, 0]));
  const adj = new Map(nodes.map((n) => [n.id, [] as string[]]));
  for (const e of wf.edges) {
    if (byId.has(e.from) && byId.has(e.to) && e.from !== e.to) {
      adj.get(e.from)!.push(e.to);
      indeg.set(e.to, (indeg.get(e.to) || 0) + 1);
    }
  }
  const order = new Map(nodes.map((n, i) => [n.id, i]));
  const ready = nodes.filter((n) => indeg.get(n.id) === 0).map((n) => n.id);
  const out: WorkflowNode[] = [];
  while (ready.length) {
    ready.sort((a, b) => (order.get(a) || 0) - (order.get(b) || 0));
    const id = ready.shift()!;
    out.push(byId.get(id)!);
    for (const nxt of adj.get(id) || []) {
      indeg.set(nxt, (indeg.get(nxt) || 0) - 1);
      if (indeg.get(nxt) === 0) ready.push(nxt);
    }
  }
  if (out.length < nodes.length) {
    const seen = new Set(out.map((n) => n.id));
    out.push(...nodes.filter((n) => !seen.has(n.id)));
  }
  return out;
}

function edgePath(a: WorkflowNode, b: WorkflowNode): string {
  const x1 = a.x + NODE_W;
  const y1 = a.y + NODE_H / 2;
  const x2 = b.x;
  const y2 = b.y + NODE_H / 2;
  const dx = Math.max(40, Math.abs(x2 - x1) * 0.5);
  return `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
}

export function WorkflowTab({ task }: { task: Task }) {
  const toast = useStore((s) => s.toast);
  const workflowsVersion = useStore((s) => s.workflowsVersion);
  const [data, setData] = useState<WorkflowsData | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [wf, setWf] = useState<DraftWorkflow | null>(null);
  const [selectedNode, setSelectedNode] = useState<string | null>(null);
  const [editingNode, setEditingNode] = useState<string | null>(null);
  const [linkFrom, setLinkFrom] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [binding, setBinding] = useState(false);
  const [stageEditor, setStageEditor] = useState<{ stage: Partial<WorkflowStage>; isNew: boolean } | null>(null);
  const canvasRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<{ id: string; dx: number; dy: number } | null>(null);
  const wfRef = useRef<DraftWorkflow | null>(null);
  wfRef.current = wf;

  const activeWfId = task.workflow_id || '';
  const completed = useMemo(() => new Set(task.workflow_state?.completed || []), [task.workflow_state]);
  const notes = task.workflow_state?.notes || {};

  const load = useCallback(async (selectId?: string) => {
    setLoading(true);
    try {
      const res = await api.workflows();
      setData(res);
      setError('');
      const cur = wfRef.current;
      // keep an unsaved draft when the reload was triggered by an unrelated workflows.updated event
      if (selectId === undefined && cur?.dirty && res.workflows.some((w) => w.id === cur.id)) {
        return;
      }
      const target = selectId !== undefined ? selectId : (cur?.id || activeWfId || (task.kind !== 'quick' ? res.workflows[0]?.id || '' : ''));
      const found = res.workflows.find((w) => w.id === target) || null;
      setWf(found ? { ...found } : null);
      setSelectedNode(null);
      setEditingNode(null);
      setLinkFrom(null);
    } catch (err) {
      setError(parseErrorText(err));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeWfId, task.kind]);

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workflowsVersion, task.kind]);

  // switching the task's bound workflow selects that workflow in the editor
  useEffect(() => {
    if (!data) return;
    if (activeWfId) {
      const found = data.workflows.find((w) => w.id === activeWfId);
      if (found && wf?.id !== activeWfId) {
        setWf({ ...found });
        setSelectedNode(null);
        setEditingNode(null);
        setLinkFrom(null);
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeWfId]);

  const stages = data?.stages || [];
  const stageMap = useMemo(() => new Map(stages.map((s) => [s.id, s])), [stages]);
  const ordered = useMemo(() => (wf ? topoOrder(wf) : []), [wf]);
  const nextNodeId = useMemo(() => {
    if (!wf || wf.id !== activeWfId) return null;
    return ordered.find((n) => !completed.has(n.id))?.id || null;
  }, [wf, activeWfId, ordered, completed]);

  const selected = wf?.nodes.find((n) => n.id === selectedNode) || null;

  const patchWf = (patch: Partial<WorkflowDef>) => setWf((cur) => (cur ? { ...cur, ...patch, dirty: true } : cur));

  const updateNode = (id: string, patch: Partial<WorkflowNode>) => setWf((cur) => {
    if (!cur) return cur;
    return {
      ...cur,
      dirty: true,
      nodes: cur.nodes.map((n) => {
        if (n.id !== id) return n;
        const copy: WorkflowNode = { ...n, ...patch };
        if (!copy.label) delete copy.label;
        return copy;
      }),
    };
  });

  const addNode = (stage: WorkflowStage) => {
    if (!wf) return;
    const idBase = `n${Date.now().toString(36).slice(-4)}`;
    let id = idBase;
    let k = 2;
    while (wf.nodes.some((n) => n.id === id)) id = `${idBase}_${k++}`;
    const idx = wf.nodes.length;
    const node: WorkflowNode = { id, stage_id: stage.id, x: 40 + (idx % 5) * 260, y: 70 + Math.floor(idx / 5) * 140 };
    // linear pipelines build themselves: chain from the last node when it has no outgoing edge yet
    const edges = [...wf.edges];
    const tail = wf.nodes[wf.nodes.length - 1];
    if (tail && !edges.some((e) => e.from === tail.id)) edges.push({ from: tail.id, to: id });
    patchWf({ nodes: [...wf.nodes, node], edges });
    setSelectedNode(id);
  };

  const removeNode = (id: string) => {
    if (!wf) return;
    patchWf({ nodes: wf.nodes.filter((n) => n.id !== id), edges: wf.edges.filter((e) => e.from !== id && e.to !== id) });
    if (selectedNode === id) setSelectedNode(null);
    if (linkFrom === id) setLinkFrom(null);
  };

  const onNodeClick = (id: string) => {
    if (linkFrom) {
      if (linkFrom !== id) {
        if (!wf!.edges.some((e) => e.from === linkFrom && e.to === id)) {
          patchWf({ edges: [...wf!.edges, { from: linkFrom, to: id }] });
        }
      }
      setLinkFrom(null);
      return;
    }
    setSelectedNode(id);
  };

  const removeEdge = (edge: WorkflowEdge) => {
    if (!wf) return;
    patchWf({ edges: wf.edges.filter((e) => !(e.from === edge.from && e.to === edge.to)) });
  };

  const onCanvasDown = (e: React.MouseEvent) => {
    if (e.target === e.currentTarget || (e.target as HTMLElement).classList.contains('wf-canvas__inner')) {
      setSelectedNode(null);
      setLinkFrom(null);
    }
  };

  const onNodePointerDown = (e: React.PointerEvent, node: WorkflowNode) => {
    if ((e.target as HTMLElement).closest('button')) return;
    e.stopPropagation();
    const inner = canvasRef.current;
    if (!inner) return;
    const rect = inner.getBoundingClientRect();
    dragRef.current = { id: node.id, dx: e.clientX - rect.left + inner.scrollLeft - node.x, dy: e.clientY - rect.top + inner.scrollTop - node.y };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  };

  const onNodePointerMove = (e: React.PointerEvent) => {
    const drag = dragRef.current;
    const inner = canvasRef.current;
    if (!drag || !inner || !wf) return;
    const rect = inner.getBoundingClientRect();
    const x = Math.max(8, Math.round(e.clientX - rect.left + inner.scrollLeft - drag.dx));
    const y = Math.max(8, Math.round(e.clientY - rect.top + inner.scrollTop - drag.dy));
    setWf((cur) => (cur ? { ...cur, nodes: cur.nodes.map((n) => (n.id === drag.id ? { ...n, x, y } : n)), dirty: true } : cur));
  };

  const onNodePointerUp = () => { dragRef.current = null; };

  const save = async () => {
    if (!wf) return;
    setSaving(true);
    try {
      const res = await api.saveWorkflow(wf.id, { name: wf.name, description: wf.description, nodes: wf.nodes, edges: wf.edges });
      setData({ stages: res.stages, workflows: res.workflows });
      setWf({ ...res.workflow });
      toast('success', 'Workflow saved', wf.name);
    } catch (err) {
      toast('error', 'Could not save the workflow', (err as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const bindToTask = async (wid: string) => {
    setBinding(true);
    try {
      await api.patchTask(task.id, { workflow_id: wid || '' });
      toast(wid ? 'success' : 'info', wid ? 'Workflow bound to this task' : 'Workflow cleared', wid ? 'The plan is injected on the next prompt epoch (context reloaded).' : 'The agent will ignore workflows for this task.');
      void useStore.getState().refreshDetail(task.id);
    } catch (err) {
      toast('error', 'Could not update the task workflow', (err as Error).message);
    } finally {
      setBinding(false);
    }
  };

  const newWorkflow = async () => {
    try {
      const res = await api.createWorkflow();
      setData({ stages: res.stages, workflows: res.workflows });
      wfRef.current = { ...res.workflow };
      setWf({ ...res.workflow });
      setSelectedNode(null);
      toast('success', 'Workflow created', 'Rename it and add stages from the palette.');
    } catch (err) {
      toast('error', 'Could not create a workflow', (err as Error).message);
    }
  };

  const duplicateWorkflow = async () => {
    if (!wf) return;
    try {
      const res = await api.saveWorkflow('', { name: `${wf.name} copy`, description: wf.description, nodes: wf.nodes.map((n) => ({ ...n, x: n.x + 20, y: n.y + 20 })), edges: wf.edges });
      setData({ stages: res.stages, workflows: res.workflows });
      wfRef.current = { ...res.workflow };
      setWf({ ...res.workflow });
      toast('success', 'Workflow duplicated', res.workflow.name);
    } catch (err) {
      toast('error', 'Could not duplicate the workflow', (err as Error).message);
    }
  };

  const deleteWorkflow = async () => {
    if (!wf) return;
    if (!window.confirm(`Delete the workflow “${wf.name}”?`)) return;
    try {
      const res = await api.deleteWorkflow(wf.id);
      setData({ stages: res.stages, workflows: res.workflows });
      setWf(res.workflows[0] ? { ...res.workflows[0] } : null);
      setSelectedNode(null);
      toast('success', 'Workflow deleted');
      if (task.workflow_id === wf.id) void useStore.getState().refreshDetail(task.id);
    } catch (err) {
      toast('error', 'Could not delete the workflow', (err as Error).message);
    }
  };

  const deleteStage = async (sid: string) => {
    if (!window.confirm('Delete this stage? Workflows that use it will show a missing stage.')) return;
    try {
      const res = await api.deleteStage(sid);
      setData(res);
      toast('success', 'Stage deleted');
    } catch (err) {
      toast('error', 'Could not delete the stage', (err as Error).message);
    }
  };

  if (loading && !data) {
    return <div className="wf wf--loading"><Loader2 size={18} className="spin" /> Loading workflows…</div>;
  }
  if (error) {
    return <div style={{ padding: 20 }}><InlineError>{error}</InlineError></div>;
  }

  return (
    <div className="wf" data-testid="workflow-tab">
      {/* ------------------------------------------------------------ palette */}
      <aside className="wf__palette">
        <div className="wf__palette-head">
          <span className="wf__palette-title"><WorkflowIcon size={13} /> Stages</span>
          <button className="iconbtn" title="New stage" data-testid="wf-new-stage" onClick={() => setStageEditor({ stage: { name: '', kind: 'text', instructions: '', color: '#818cf8', description: '' }, isNew: true })}>
            <Plus size={14} />
          </button>
        </div>
        <div className="wf__palette-list scroll-y">
          {stages.map((st) => (
            <div key={st.id} className="wf-stage-card" data-testid="wf-stage" data-stage={st.id} title={st.description || st.name}>
              <span className="wf-stage-card__dot" style={{ background: st.color }} />
              <div className="wf-stage-card__body">
                <div className="wf-stage-card__name">{st.name}{st.kind === 'skill' && <Badge tone="violet">skill</Badge>}</div>
                <div className="wf-stage-card__desc truncate">{st.description || st.instructions || st.skill}</div>
              </div>
              <div className="wf-stage-card__actions">
                <button className="iconbtn" title="Edit stage" data-testid="wf-edit-stage" onClick={() => setStageEditor({ stage: { ...st }, isNew: false })}><Pencil size={12} /></button>
                <button className="iconbtn" title="Delete stage" data-testid="wf-delete-stage" onClick={() => void deleteStage(st.id)}><Trash2 size={12} /></button>
                <button className="iconbtn wf-stage-card__add" title="Add to workflow" data-testid="wf-add-stage" disabled={!wf} onClick={() => addNode(st)}><Plus size={13} /></button>
              </div>
            </div>
          ))}
        </div>
      </aside>

      {/* ------------------------------------------------------------- canvas */}
      <section className="wf__main">
        <div className="wf__bar">
          <div className="wf__bar-left">
            <Select
              className="wf__select" value={wf?.id || ''} title="Workflow to view and edit" data-testid="wf-select"
              onChange={(e) => {
                const found = data?.workflows.find((w) => w.id === e.target.value);
                setWf(found ? { ...found } : null);
                setSelectedNode(null);
                setLinkFrom(null);
              }}
            >
              {(data?.workflows || []).map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
            </Select>
            {wf && (
              <input
                className="wf__name" value={wf.name} placeholder="Workflow name" title="Workflow name — saved with Save" data-testid="wf-name"
                onChange={(e) => patchWf({ name: e.target.value })}
              />
            )}
          </div>
          <div className="wf__bar-right">
            <label className="wf__bind" title="The bound workflow's plan is injected into this task's system prompt">
              <GitBranch size={13} />
              <span>Task workflow</span>
              <Select
                className="wf__bind-select" value={activeWfId} disabled={binding || task.kind === 'quick'} data-testid="wf-bind"
                onChange={(e) => void bindToTask(e.target.value)}
              >
                <option value="">None — agent ignores workflows</option>
                {(data?.workflows || []).map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
              </Select>
            </label>
            <Button size="xs" variant="secondary" icon={Plus} onClick={() => void newWorkflow()} data-testid="wf-new">New</Button>
            <Button size="xs" variant="secondary" icon={Copy} onClick={() => void duplicateWorkflow()} disabled={!wf} data-testid="wf-duplicate">Duplicate</Button>
            <Button size="xs" variant="secondary" icon={Trash2} onClick={() => void deleteWorkflow()} disabled={!wf} data-testid="wf-delete">Delete</Button>
            <Button size="xs" variant="primary" icon={Save} loading={saving} disabled={!wf || !wf.dirty} onClick={() => void save()} data-testid="wf-save">Save</Button>
          </div>
        </div>

        {!wf || !data || data.workflows.length === 0 ? (
          <EmptyState
            icon={WorkflowIcon} title="No workflow selected"
            hint="Create one, then click stages in the left palette to place them and connect them. Bind it to this task to inject it as a plan the agent follows."
            action={<Button variant="primary" icon={Plus} onClick={() => void newWorkflow()}>New workflow</Button>}
          />
        ) : (
          <div
            className="wf__canvas" ref={canvasRef} onMouseDown={onCanvasDown}
            onPointerMove={onNodePointerMove} onPointerUp={onNodePointerUp}
            data-testid="wf-canvas"
          >
            <div className="wf-canvas__inner" style={{ minWidth: Math.max(900, ...wf.nodes.map((n) => n.x + NODE_W + 80)), minHeight: Math.max(480, ...wf.nodes.map((n) => n.y + NODE_H + 80)) }}>
              <svg className="wf-edges" width="100%" height="100%">
                <defs>
                  <marker id="wf-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                    <path d="M 0 0 L 10 5 L 0 10 z" className="wf-edges__arrow" />
                  </marker>
                </defs>
                {wf.edges.map((e) => {
                  const a = wf.nodes.find((n) => n.id === e.from);
                  const b = wf.nodes.find((n) => n.id === e.to);
                  if (!a || !b) return null;
                  const done = completed.has(a.id) && completed.has(b.id) && wf.id === activeWfId;
                  return (
                    <path
                      key={`${e.from}->${e.to}`} d={edgePath(a, b)} className={cls('wf-edge', done && 'is-done')}
                      markerEnd="url(#wf-arrow)" onClick={() => removeEdge(e)} data-testid="wf-edge"
                    >
                      <title>Click to remove this connection</title>
                    </path>
                  );
                })}
              </svg>

              {wf.nodes.length === 0 && (
                <div className="wf-canvas__hint">
                  <WorkflowIcon size={26} />
                  <div>Click a stage on the left to place it here.</div>
                  <small>Drag nodes to arrange them · click “+” on a node then another node to connect · click a line to remove it.</small>
                </div>
              )}

              {wf.nodes.map((node) => {
                const st = stageMap.get(node.stage_id);
                const label = node.label || st?.name || node.stage_id;
                const bound = wf.id === activeWfId;
                const isDone = bound && completed.has(node.id);
                const isNext = bound && !isDone && node.id === nextNodeId;
                const isSel = node.id === selectedNode;
                const linking = linkFrom === node.id;
                return (
                  <div
                    key={node.id}
                    className={cls('wf-node', isSel && 'is-sel', isDone && 'is-done', isNext && 'is-next', linking && 'is-linking', !st && 'is-missing')}
                    style={{ left: node.x, top: node.y, width: NODE_W, minHeight: NODE_H, ['--stage-color' as any]: st?.color || '#818cf8' }}
                    onPointerDown={(e) => onNodePointerDown(e, node)}
                    onClick={(e) => { e.stopPropagation(); onNodeClick(node.id); }}
                    onDoubleClick={(e) => { e.stopPropagation(); setSelectedNode(node.id); setEditingNode(node.id); }}
                    data-testid="wf-node" data-node-id={node.id} data-stage={node.stage_id} data-done={isDone ? '1' : '0'} data-next={isNext ? '1' : '0'}
                  >
                    <div className="wf-node__strip" />
                    <div className="wf-node__head">
                      <GripVertical size={12} className="wf-node__grip" />
                      <span className="wf-node__kind">{st ? (st.kind === 'skill' ? <BookOpen size={11} /> : <WorkflowIcon size={11} />) : '?'}</span>
                      <span className="wf-node__label truncate" title={label}>{label}</span>
                      {isDone && <span className="wf-node__status is-done" title={notes[node.id] || 'Stage complete'}><Check size={12} /></span>}
                      {isNext && <span className="wf-node__status is-next" title="Next stage"><Play size={10} /></span>}
                    </div>
                    {!st ? (
                      <div className="wf-node__sub truncate">missing stage · {node.stage_id}</div>
                    ) : node.label && node.label !== st.name ? (
                      <div className="wf-node__sub truncate">{st.name}</div>
                    ) : null}
                    {isDone && notes[node.id] && <div className="wf-node__note truncate" title={notes[node.id]}>{notes[node.id]}</div>}
                    <div className="wf-node__actions">
                      <button className="iconbtn" title="Connect to another node" data-testid="wf-link" onClick={(e) => { e.stopPropagation(); setLinkFrom(linking ? null : node.id); }}><Plus size={12} /></button>
                      <button className="iconbtn" title="Edit node (label, stage, instructions)" data-testid="wf-edit-node" onClick={(e) => { e.stopPropagation(); setSelectedNode(node.id); setEditingNode(node.id); }}><Pencil size={11} /></button>
                      <button className="iconbtn" title="Remove from workflow" data-testid="wf-remove-node" onClick={(e) => { e.stopPropagation(); removeNode(node.id); }}><X size={12} /></button>
                    </div>
                  </div>
                );
              })}
            </div>
            {linkFrom && (
              <div className="wf__linking-hint" data-testid="wf-linking-hint">
                <GitBranch size={13} /> Click the target stage to connect it — <button onClick={() => setLinkFrom(null)}>cancel</button>
              </div>
            )}
          </div>
        )}

        {selectedNode && (
          <div className="wf__selected-bar" data-testid="wf-selected-bar">
            <span className="mono">[{selectedNode}] {selected ? (selected.label || stageMap.get(selected.stage_id)?.name || selected.stage_id) : 'missing'}</span>
            <span className="muted">Click the pencil (or double-click the node) to edit it · drag to move</span>
            <span className="grow" />
            {selected && <Button size="xs" variant="secondary" icon={Pencil} onClick={() => setEditingNode(selected.id)} data-testid="wf-edit-selected">Edit node</Button>}
            <Button size="xs" variant="ghost" onClick={() => setSelectedNode(null)}>Deselect</Button>
          </div>
        )}
      </section>

      <StageEditorModal
        state={stageEditor} onClose={() => setStageEditor(null)}
        onSaved={(res) => { setData(res); setStageEditor(null); toast('success', 'Stage saved'); }}
      />

      <NodeEditorModal
        wf={wf} nodeId={editingNode} stages={stages}
        onClose={() => setEditingNode(null)}
        onChange={updateNode}
        onRemove={(id) => { removeNode(id); setEditingNode(null); }}
        onEditStage={(stageId) => {
          const st = stageMap.get(stageId);
          setEditingNode(null);
          if (st) setStageEditor({ stage: { ...st }, isNew: false });
        }}
      />
    </div>
  );
}

/* Node editor: label, stage choice and a peek at the stage definition (editable in place). */

function NodeEditorModal({ wf, nodeId, stages, onClose, onChange, onRemove, onEditStage }: {
  wf: DraftWorkflow | null;
  nodeId: string | null;
  stages: WorkflowStage[];
  onClose: () => void;
  onChange: (nodeId: string, patch: Partial<WorkflowNode>) => void;
  onRemove: (nodeId: string) => void;
  onEditStage: (stageId: string) => void;
}) {
  const node = nodeId && wf ? wf.nodes.find((n) => n.id === nodeId) : null;
  const [label, setLabel] = useState('');
  useEffect(() => {
    setLabel(node?.label || '');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodeId, node?.label]);
  if (!wf || !node) return null;
  const st = stages.find((s) => s.id === node.stage_id);
  const stageName = st?.name || node.stage_id;
  return (
    <Modal
      open onClose={onClose} title={`Edit node [${node.id}]`}
      subtitle="Change the label, switch to a different stage, or edit what the stage tells the agent to do."
      width={560}
      footer={
        <>
          <Button variant="ghost" icon={Trash2} onClick={() => onRemove(node.id)} data-testid="wf-node-remove">Remove node</Button>
          <Button variant="primary" onClick={onClose} data-testid="wf-node-done">Done</Button>
        </>
      }
    >
      <div className="wfn" data-testid="wf-node-editor">
        <Field label="Label" hint={`Shown on the node and in the agent's workflow plan. Leave empty to use the stage name (“${stageName}”).`}>
          <Input
            value={label}
            placeholder={stageName}
            onChange={(e) => {
              setLabel(e.target.value);
              const v = e.target.value.trim();
              onChange(node.id, v ? { label: v } : { label: undefined });
            }}
            data-testid="wf-node-label"
          />
        </Field>
        <Field label="Stage" hint="The stage supplies the instructions, colour and (for skill stages) the skill the agent loads at this step.">
          <Select value={node.stage_id} onChange={(e) => onChange(node.id, { stage_id: e.target.value })} data-testid="wf-node-stage">
            {!st && <option value={node.stage_id}>missing stage · {node.stage_id}</option>}
            {stages.map((s) => (
              <option key={s.id} value={s.id}>{s.name}{s.kind === 'skill' ? ' (skill)' : ''}</option>
            ))}
          </Select>
        </Field>
        <div className="wfn__stage">
          <div className="row">
            <b>{stageName}</b>
            {st?.kind === 'skill' && <Badge tone="violet">skill</Badge>}
            <span className="grow" />
            {st && (
              <Button size="xs" variant="secondary" icon={Pencil} onClick={() => onEditStage(node.stage_id)} data-testid="wf-edit-stage-from-node">
                Edit stage definition…
              </Button>
            )}
          </div>
          {st ? (
            <>
              <div className="muted wfn__desc">{st.description}</div>
              <pre className="wfn__instr" data-testid="wf-node-stage-info">{st.kind === 'skill' ? `Loads the “${st.skill}” skill with skill_view and follows its instructions.` : st.instructions}</pre>
            </>
          ) : (
            <div className="inline-warn">This stage no longer exists in the palette — pick another stage above or remove the node.</div>
          )}
        </div>
      </div>
    </Modal>
  );
}

function StageEditorModal({ state, onClose, onSaved }: {
  state: { stage: Partial<WorkflowStage>; isNew: boolean } | null;
  onClose: () => void;
  onSaved: (data: WorkflowsData) => void;
}) {
  const [id, setId] = useState('');
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [kind, setKind] = useState<'text' | 'skill'>('text');
  const [instructions, setInstructions] = useState('');
  const [skill, setSkill] = useState('');
  const [color, setColor] = useState('#818cf8');
  const [skills, setSkills] = useState<{ name: string; description: string }[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!state) return;
    const st = state.stage;
    setId(st.id || '');
    setName(st.name || '');
    setDescription(st.description || '');
    setKind((st.kind as 'text' | 'skill') || 'text');
    setInstructions(st.instructions || '');
    setSkill(st.skill || '');
    setColor(st.color || '#818cf8');
    setError('');
    api.skills().then((r) => setSkills(r.skills.map((s) => ({ name: s.name, description: s.description })))).catch(() => undefined);
  }, [state]);

  if (!state) return null;
  const builtin = !!state.stage.builtin;

  const save = async () => {
    setError('');
    setSaving(true);
    try {
      const sid = (state.isNew ? id : state.stage.id) || name;
      const body = {
        name: name.trim(), description: description.trim(), kind, color,
        instructions: kind === 'text' ? instructions : '', skill: kind === 'skill' ? skill.trim() : '',
        ...(builtin || !state.isNew ? {} : {}),
      };
      const res = await api.saveStage(sid, body);
      onSaved(res);
    } catch (err) {
      setError(parseErrorText(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={!!state} onClose={onClose} width={620}
      title={state.isNew ? 'New stage' : `Edit stage: ${state.stage.name || state.stage.id}`}
      subtitle="Stages are instruction blocks for the model. Use a text stage for custom guidance, or point a stage at one of your skills."
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" icon={Save} loading={saving} onClick={() => void save()} data-testid="wf-stage-save" disabled={!name.trim() || (kind === 'text' ? !instructions.trim() : !skill.trim())}>Save stage</Button>
        </>
      }
    >
      {error && <InlineError>{error}</InlineError>}
      <div className="grid-2">
        {state.isNew && (
          <Field label="Id" hint="Lowercase letters, digits, dashes. Optional — derived from the name.">
            <Input className="mono" value={id} onChange={(e) => setId(e.target.value)} placeholder="e.g. lint" data-testid="wf-stage-id" />
          </Field>
        )}
        <Field label="Name"><Input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Lint" data-testid="wf-stage-name" /></Field>
      </div>
      <div className="grid-2" style={{ marginTop: 10 }}>
        <Field label="Kind">
          <Select value={kind} onChange={(e) => setKind(e.target.value as 'text' | 'skill')} data-testid="wf-stage-kind">
            <option value="text">Text instructions</option>
            <option value="skill">Use a skill</option>
          </Select>
        </Field>
        <Field label="Colour">
          <div className="row" style={{ gap: 8 }}>
            <input type="color" value={color} onChange={(e) => setColor(e.target.value)} className="wf-color" data-testid="wf-stage-color" />
            <Input className="mono grow" value={color} onChange={(e) => setColor(e.target.value)} />
          </div>
        </Field>
      </div>
      <Field label="Short description" hint="Shown in the palette and the workflow plan.">
        <Input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="What this stage does" data-testid="wf-stage-desc" />
      </Field>
      {kind === 'text' ? (
        <Field label="Instructions for the model" hint="What to do in this stage — written to the agent as part of its workflow plan.">
          <Textarea rows={5} value={instructions} onChange={(e) => setInstructions(e.target.value)} placeholder="e.g. Run the linter, fix all warnings, then re-run until clean." data-testid="wf-stage-instructions" />
        </Field>
      ) : (
        <Field label="Skill" hint="The agent loads this skill with skill_view and follows it for this stage.">
          <Select value={skill} onChange={(e) => setSkill(e.target.value)} data-testid="wf-stage-skill">
            <option value="">Pick a skill…</option>
            {skills.map((s) => <option key={s.name} value={s.name}>{s.name}</option>)}
          </Select>
        </Field>
      )}
    </Modal>
  );
}

export default WorkflowTab;
