"""Workflows: reusable stage graphs (Plan → Implement → Build → Test …).

A *stage* is an instruction block for the model (free text or a reference to a
skill). A *workflow* is a small DAG of stage nodes with optional labels, stored
in ``<SALFA_HOME>/workflows.json``. When a task has a workflow bound, Salfa injects
the plan into the task's system prompt and exposes a ``workflow_complete`` tool so
the model can tick stages off while the GUI colours them green.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from .util import new_id, slugify

# ---------------------------------------------------------------------------
# Premade stages (merged with the user's own; a stored copy overrides)
# ---------------------------------------------------------------------------

PREMAKE_STAGES: list[dict[str, Any]] = [
    {
        "id": "plan", "name": "Plan", "kind": "text", "color": "#818cf8",
        "description": "Analyse the request and codebase, write a short plan before changing anything.",
        "instructions": (
            "Analyse the user's request and the relevant parts of the project. Inspect the files you need, "
            "then write a concise numbered plan (what you will change, in which files, in what order, how you will verify it). "
            "Do not modify files yet unless the plan is trivial. Continue to the next stage with the plan clear in mind."
        ),
    },
    {
        "id": "research", "name": "Research", "kind": "text", "color": "#38bdf8",
        "description": "Investigate the codebase and collect facts with file paths.",
        "instructions": (
            "Investigate thoroughly before making changes: read the relevant modules, search for usages, check tests and docs. "
            "Summarise what you learned with concrete file paths and line references, and list open questions or risks."
        ),
    },
    {
        "id": "implement", "name": "Implement", "kind": "text", "color": "#34d399",
        "description": "Make the requested code changes following project conventions.",
        "instructions": (
            "Implement the changes for this stage — the project named in your stage label or the parts of the user's request that belong to this stage. "
            "Follow the project's conventions and existing patterns, keep edits focused, create or update tests where sensible, and read files before editing. "
            "Report what you changed."
        ),
    },
    {
        "id": "build", "name": "Build", "kind": "text", "color": "#fbbf24",
        "description": "Compile / bundle / type-check the project and fix build errors.",
        "instructions": (
            "Build the project (install dependencies if needed, run its build or type-check command). "
            "If the build fails, read the errors and fix them, then rebuild until it succeeds. Report the final build status."
        ),
    },
    {
        "id": "test", "name": "Test", "kind": "text", "color": "#a78bfa",
        "description": "Run the test suite (and add tests), fix failures.",
        "instructions": (
            "Run the project's tests. Add or update tests for the new behaviour when the project has a test setup. "
            "If anything fails, diagnose and fix the cause and re-run until green. Report the results honestly."
        ),
    },
    {
        "id": "fix", "name": "Fix issues", "kind": "text", "color": "#fb7185",
        "description": "Diagnose and fix problems reported in the previous stage.",
        "instructions": (
            "Diagnose the failures or review findings from the previous stage, find the root cause (not the symptom), "
            "fix it, and verify the fix by re-running the relevant checks."
        ),
    },
    {
        "id": "review", "name": "Review", "kind": "text", "color": "#f472b6",
        "description": "Review the changes like a senior engineer and fix what you find.",
        "instructions": (
            "Review all changes made so far like a senior engineer: correctness, edge cases, error handling, performance, security, "
            "style and test coverage. Apply clear fixes directly; note anything you deliberately left for the user."
        ),
    },
    {
        "id": "document", "name": "Document", "kind": "text", "color": "#22d3ee",
        "description": "Update README, docs and comments for the changes.",
        "instructions": (
            "Update the documentation affected by this work: README sections, usage examples, configuration docs and tricky code comments. "
            "Keep it accurate and concise."
        ),
    },
    {
        "id": "refactor", "name": "Refactor", "kind": "text", "color": "#94a3b8",
        "description": "Clean up the implementation without changing behaviour.",
        "instructions": (
            "Refactor the touched code for clarity and maintainability without changing behaviour: remove duplication, "
            "improve naming, split long functions. Re-run tests/checks afterwards."
        ),
    },
    {
        "id": "deploy", "name": "Deploy", "kind": "text", "color": "#f97316",
        "description": "Deploy or release using the project's documented process.",
        "instructions": (
            "Deploy the project using its documented release/deploy process (scripts, CI, docs). Verify the deployment or release "
            "artefact (smoke check, health endpoint, version output) and report the result."
        ),
    },
    {
        "id": "skill-review", "name": "Review (skill)", "kind": "skill", "skill": "code-review",
        "color": "#f472b6", "description": "Use the code-review skill on the changes.",
        "instructions": "",
    },
]


def _node(nid: str, stage_id: str, x: float, y: float, label: str = "") -> dict[str, Any]:
    node: dict[str, Any] = {"id": nid, "stage_id": stage_id, "x": x, "y": y}
    if label:
        node["label"] = label
    return node


def _chain(nodes: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [{"from": a["id"], "to": b["id"]} for a, b in zip(nodes, nodes[1:], strict=False)]


def _premade_workflows() -> list[dict[str, Any]]:
    default = [
        _node("n1", "implement", 40, 80),
    ]
    std = [
        _node("n1", "plan", 40, 80),
        _node("n2", "implement", 280, 80),
        _node("n3", "build", 520, 80),
        _node("n4", "test", 760, 80),
        _node("n5", "review", 1000, 80),
        _node("n6", "deploy", 1240, 80),
    ]
    multi = [
        _node("n1", "implement", 40, 80, "Implement project 1"),
        _node("n2", "build", 280, 80, "Build project 1"),
        _node("n3", "implement", 520, 80, "Implement project 2"),
        _node("n4", "build", 760, 80, "Build project 2"),
        _node("n5", "test", 1000, 80, "Test everything"),
    ]
    quick = [
        _node("n1", "implement", 40, 80),
        _node("n2", "test", 280, 80),
    ]
    research = [
        _node("n1", "research", 40, 80),
        _node("n2", "plan", 280, 80),
        _node("n3", "implement", 520, 80),
        _node("n4", "test", 760, 80),
        _node("n5", "document", 1000, 80),
    ]
    ts = time.time()
    return [
        {"id": "default", "name": "Default", "description": "Just implement what the user asked — one Implement stage",
         "nodes": default, "edges": [], "builtin": True, "created_at": ts, "updated_at": ts},
        {"id": "standard-delivery", "name": "Standard delivery", "description": "Plan → Implement → Build → Test → Review → Deploy",
         "nodes": std, "edges": _chain(std), "builtin": True, "created_at": ts, "updated_at": ts},
        {"id": "multi-project", "name": "Multi-project delivery", "description": "Implement project 1 → build → implement project 2 → build → test",
         "nodes": multi, "edges": _chain(multi), "builtin": True, "created_at": ts, "updated_at": ts},
        {"id": "quick-fix", "name": "Quick fix", "description": "Implement → Test",
         "nodes": quick, "edges": _chain(quick), "builtin": True, "created_at": ts, "updated_at": ts},
        {"id": "research-and-ship", "name": "Research & ship", "description": "Research → Plan → Implement → Test → Document",
         "nodes": research, "edges": _chain(research), "builtin": True, "created_at": ts, "updated_at": ts},
    ]


_STAGE_KINDS = ("text", "skill")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _clean_stage(raw: dict[str, Any], stage_id: str, *, builtin: bool = False) -> dict[str, Any]:
    kind = str(raw.get("kind") or "text")
    if kind not in _STAGE_KINDS:
        kind = "text"
    name = str(raw.get("name") or "").strip()[:80] or stage_id
    color = str(raw.get("color") or "").strip()
    if not _COLOR_RE.match(color):
        color = "#818cf8"
    stage = {
        "id": stage_id,
        "name": name,
        "description": str(raw.get("description") or "").strip()[:300],
        "kind": kind,
        "instructions": str(raw.get("instructions") or "").strip()[:6000],
        "skill": str(raw.get("skill") or "").strip() if kind == "skill" else "",
        "color": color,
        "builtin": builtin,
    }
    if kind == "text" and not stage["instructions"]:
        raise ValueError("a text stage needs instructions for the model")
    if kind == "skill" and not stage["skill"]:
        raise ValueError("a skill stage needs the name of a skill")
    return stage


def _clean_node(raw: dict[str, Any], idx: int) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    nid = str(raw.get("id") or "").strip() or f"n{idx + 1}"
    nid = re.sub(r"[^A-Za-z0-9_-]", "", nid)[:24] or f"n{idx + 1}"
    stage_id = str(raw.get("stage_id") or "").strip()
    if not stage_id:
        return None
    try:
        x = float(raw.get("x") or 0)
        y = float(raw.get("y") or 0)
    except (TypeError, ValueError):
        x, y = 0.0, 0.0
    node: dict[str, Any] = {"id": nid, "stage_id": stage_id, "x": round(x, 1), "y": round(y, 1)}
    label = str(raw.get("label") or "").strip()[:80]
    if label:
        node["label"] = label
    return node


def _clean_workflow(raw: dict[str, Any], wid: str) -> dict[str, Any]:
    name = str(raw.get("name") or "").strip()[:100] or "Workflow"
    nodes: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, rn in enumerate(raw.get("nodes") or []):
        node = _clean_node(rn, i)
        if node is None:
            continue
        base = node["id"]
        k = 2
        while node["id"] in seen:
            node["id"] = f"{base}_{k}"
            k += 1
        seen.add(node["id"])
        nodes.append(node)
    edges: list[dict[str, str]] = []
    seen_e: set[tuple[str, str]] = set()
    for re_ in raw.get("edges") or []:
        if not isinstance(re_, dict):
            continue
        a, b = str(re_.get("from") or ""), str(re_.get("to") or "")
        if a in seen and b in seen and a != b and (a, b) not in seen_e:
            seen_e.add((a, b))
            edges.append({"from": a, "to": b})
    return {
        "id": wid,
        "name": name,
        "description": str(raw.get("description") or "").strip()[:300],
        "nodes": nodes,
        "edges": edges,
        "builtin": bool(raw.get("builtin")),
    }


def topological_order(wf: dict[str, Any]) -> list[dict[str, Any]]:
    """Nodes in dependency order (Kahn); falls back to stored order for cycles."""
    nodes = wf.get("nodes") or []
    by_id = {n["id"]: n for n in nodes}
    indeg: dict[str, int] = {n["id"]: 0 for n in nodes}
    adj: dict[str, list[str]] = {n["id"]: [] for n in nodes}
    for e in wf.get("edges") or []:
        a, b = e.get("from"), e.get("to")
        if a in by_id and b in by_id and a != b:
            adj[a].append(b)
            indeg[b] += 1
    order_idx = {n["id"]: i for i, n in enumerate(nodes)}
    ready = sorted([nid for nid, d in indeg.items() if d == 0], key=lambda n: order_idx[n])
    out: list[dict[str, Any]] = []
    while ready:
        nid = ready.pop(0)
        out.append(by_id[nid])
        for nxt in adj[nid]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                ready.append(nxt)
        ready.sort(key=lambda n: order_idx[n])
    if len(out) < len(nodes):
        done = {n["id"] for n in out}
        out.extend(n for n in nodes if n["id"] not in done)
    return out


class WorkflowStore:
    """JSON-file backed store for workflow stages and graphs."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._data = self._load()

    # --- persistence -------------------------------------------------------
    def _default(self) -> dict[str, Any]:
        return {"version": 1, "stages": {}, "hidden_stages": [], "workflows": {}, "removed_workflows": [], "seeded": False}

    def _load(self) -> dict[str, Any]:
        data = self._default()
        try:
            if self.path.exists():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    data.update({k: raw.get(k, data[k]) for k in data})
        except (OSError, ValueError):
            data = self._default()
        if not isinstance(data.get("stages"), dict):
            data["stages"] = {}
        if not isinstance(data.get("workflows"), dict):
            data["workflows"] = {}
        if not isinstance(data.get("removed_workflows"), list):
            data["removed_workflows"] = []
        # Always merge in premade workflows that are missing (new builtins reach existing
        # installs); a stored copy wins, and a builtin the user deleted stays deleted.
        removed = set(data.get("removed_workflows") or [])
        changed = False
        if not data.get("seeded"):
            data["seeded"] = True
            changed = True
        for wf in _premade_workflows():
            if wf["id"] not in data["workflows"] and wf["id"] not in removed:
                data["workflows"][wf["id"]] = wf
                changed = True
        if changed:
            self._data = data
            self._save()
        return data

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    # --- stages -------------------------------------------------------------
    def stages(self) -> list[dict[str, Any]]:
        with self._lock:
            hidden = set(self._data.get("hidden_stages") or [])
            stored: dict[str, dict[str, Any]] = self._data.get("stages") or {}
            out: list[dict[str, Any]] = []
            seen: set[str] = set()
            for base in PREMAKE_STAGES:
                sid = base["id"]
                if sid in hidden:
                    continue
                seen.add(sid)
                merged = {**base, **{k: v for k, v in (stored.get(sid) or {}).items() if k != "builtin"}, "builtin": True}
                out.append(merged)
            for sid, st in stored.items():
                if sid in seen or sid in hidden:
                    continue
                out.append({**st, "id": sid, "builtin": False})
            return out

    def stage_map(self) -> dict[str, dict[str, Any]]:
        return {s["id"]: s for s in self.stages()}

    def save_stage(self, stage_id: str, raw: dict[str, Any]) -> dict[str, Any]:
        sid = slugify(stage_id or str(raw.get("id") or raw.get("name") or ""), max_len=48)
        if not sid or not _ID_RE.match(sid):
            raise ValueError("stage id must be lowercase letters, digits, '-' or '_'")
        builtin_ids = {s["id"] for s in PREMAKE_STAGES}
        with self._lock:
            existing = self.stage_map().get(sid)
            hidden = set(self._data.get("hidden_stages") or [])
            is_builtin = sid in builtin_ids
            # When re-saving an existing custom stage, missing fields keep their old values.
            base = dict(existing or {})
            merged = {**base, **(raw or {}), "id": sid}
            if "kind" not in (raw or {}) and base.get("kind"):
                merged["kind"] = base["kind"]
            if merged.get("kind") == "text" and "instructions" not in (raw or {}) and base.get("instructions"):
                merged["instructions"] = base["instructions"]
            if merged.get("kind") == "skill" and "skill" not in (raw or {}) and base.get("skill"):
                merged["skill"] = base["skill"]
            stage = _clean_stage(merged, sid, builtin=is_builtin)
            if is_builtin and sid in hidden:
                hidden.discard(sid)
                self._data["hidden_stages"] = sorted(hidden)
            self._data.setdefault("stages", {})[sid] = stage
            self._save()
            return stage

    def delete_stage(self, sid: str) -> bool:
        builtin_ids = {s["id"] for s in PREMAKE_STAGES}
        with self._lock:
            existed = sid in (self._data.get("stages") or {}) or sid in builtin_ids
            (self._data.get("stages") or {}).pop(sid, None)
            if sid in builtin_ids:
                hidden = set(self._data.get("hidden_stages") or [])
                hidden.add(sid)
                self._data["hidden_stages"] = sorted(hidden)
            if existed:
                self._save()
            return existed

    # --- workflows ----------------------------------------------------------
    def workflows(self) -> list[dict[str, Any]]:
        with self._lock:
            items = list((self._data.get("workflows") or {}).values())
        order = {"default": -1, "standard-delivery": 0, "multi-project": 1, "quick-fix": 2, "research-and-ship": 3}
        items.sort(key=lambda w: (order.get(w.get("id"), 50 + 0), w.get("name", "")))
        return items

    def get(self, wid: str | None) -> dict[str, Any] | None:
        if not wid:
            return None
        with self._lock:
            wf = (self._data.get("workflows") or {}).get(wid)
            return dict(wf) if wf else None

    def save_workflow(self, wid: str, raw: dict[str, Any]) -> dict[str, Any]:
        wid = slugify(wid or str(raw.get("id") or raw.get("name") or ""), max_len=48) or new_id("wf", 3)
        if not _ID_RE.match(wid):
            raise ValueError("workflow id must be lowercase letters, digits, '-' or '_'")
        with self._lock:
            existing = (self._data.get("workflows") or {}).get(wid) or {}
            clean = _clean_workflow(raw, wid)
            if not clean["name"] or clean["name"] == "Workflow":
                clean["name"] = existing.get("name") or "Workflow"
            known_stages = set(self.stage_map().keys())
            missing = [n["stage_id"] for n in clean["nodes"] if n["stage_id"] not in known_stages]
            if missing:
                raise ValueError(f"unknown stage(s): {', '.join(sorted(set(missing)))}")
            ts = time.time()
            clean["builtin"] = bool(existing.get("builtin"))
            clean["created_at"] = existing.get("created_at") or ts
            clean["updated_at"] = ts
            self._data.setdefault("workflows", {})[wid] = clean
            self._save()
            return clean

    def delete_workflow(self, wid: str) -> bool:
        with self._lock:
            existing = (self._data.get("workflows") or {}).get(wid)
            existed = existing is not None
            if existed:
                (self._data.get("workflows") or {}).pop(wid, None)
                if existing.get("builtin"):
                    removed = list(self._data.get("removed_workflows") or [])
                    if wid not in removed:
                        removed.append(wid)
                    self._data["removed_workflows"] = removed
                self._save()
            return existed

    def new_workflow(self) -> dict[str, Any]:
        wid = new_id("wf", 3)
        return self.save_workflow(wid, {"name": "New workflow", "description": "", "nodes": [], "edges": []})

    # --- prompt + progress helpers -----------------------------------------
    def node_label(self, wf: dict[str, Any], node: dict[str, Any], stages: dict[str, dict[str, Any]]) -> str:
        if node.get("label"):
            return str(node["label"])
        st = stages.get(node.get("stage_id") or "")
        return str(st["name"]) if st else str(node.get("stage_id") or "Stage")

    def stage_instructions(self, stage: dict[str, Any] | None) -> str:
        if not stage:
            return "Follow the user's request for this stage."
        if stage.get("kind") == "skill":
            return f"Load the skill `{stage.get('skill')}` with skill_view and follow its instructions for this stage."
        return str(stage.get("instructions") or "").strip() or "Follow the user's request for this stage."

    def plan_text(self, wf: dict[str, Any], completed: list[str] | None = None) -> str:
        """System-prompt section describing the workflow plan (empty when wf has no nodes)."""
        nodes = topological_order(wf)
        if not nodes:
            return ""
        stages = self.stage_map()
        done = set(completed or [])
        lines: list[str] = [
            f"## Workflow plan: {wf.get('name') or 'Workflow'}",
        ]
        if wf.get("description"):
            lines.append(str(wf["description"]))
        lines.append(
            "You are executing a user-defined workflow. Work through the stages below in dependency order, doing the real work of each stage. "
            "When you finish a stage, immediately call the `workflow_complete` tool with the stage id shown in brackets and a one-line summary, "
            "then continue with the next stage in the same turn — do not stop to ask for permission between stages. "
            "The user sees the workflow graph turn green as stages complete. If a stage truly does not apply, mark it complete with a summary that says why. "
            "If the user's message is unrelated to this workflow or tells you to ignore it, skip the workflow and answer normally."
        )
        lines.append("")
        for i, node in enumerate(nodes, start=1):
            st = stages.get(node.get("stage_id") or "")
            label = self.node_label(wf, node, stages)
            mark = "[x]" if node["id"] in done else "[ ]"
            instr = self.stage_instructions(st).replace("\n", " ")
            lines.append(f"{i}. {mark} [{node['id']}] {label} — {instr}")
        if done:
            names = [self.node_label(wf, n, stages) for n in nodes if n["id"] in done]
            lines.append("")
            lines.append("Already completed when this plan was loaded: " + ", ".join(names) + ".")
        return "\n".join(lines)

    def status_text(self, wf: dict[str, Any], completed: list[str] | None = None) -> str:
        """Small progress block appended to user messages while a workflow is active."""
        nodes = topological_order(wf)
        if not nodes:
            return ""
        stages = self.stage_map()
        done = set(completed or [])
        marks = ["✓" if n["id"] in done else "○" for n in nodes]
        names = [f"{m} {self.node_label(wf, n, stages)}" for m, n in zip(marks, nodes, strict=True)]
        return f"<workflow-status>\nWorkflow: {wf.get('name') or wf.get('id')} — " + " · ".join(names) + "\n</workflow-status>"
