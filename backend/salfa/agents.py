"""Agent profiles stored as Markdown files with YAML frontmatter.

One file per agent in ``<SALFA_HOME>/agents/<id>.md``::

    ---
    name: Coder
    description: Writes and reviews code
    model: commandcode/deepseek/deepseek-v4.1-flash
    approval: auto
    tools: all
    mcp_servers: all
    custom_tools: all
    skills: all
    memory: true
    ---
    You are a careful, pragmatic software engineer…
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml

from .tools.schemas import BUILTIN_TOOL_NAMES
from .util import atomic_write_text, parse_frontmatter, slugify

_AGENT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

# Re-exported for callers that filter agents' tool allowlists (builtins only).

DEFAULT_SOUL = (
    "You are Salfa, a capable and careful agentic assistant. You work inside the user's "
    "working directory and use your tools to inspect, change and verify things directly. "
    "Prefer concrete actions over speculation: read before you edit, run tests when they "
    "exist, and report exactly what you changed. Keep answers concise and factual."
)


@dataclass
class Agent:
    id: str
    name: str
    description: str = ""
    soul: str = DEFAULT_SOUL
    model: str | None = None  # "provider/model"
    approval: str | None = None  # ask | auto | yolo
    reasoning_effort: str | None = None
    tools: list[str] | str = "all"
    mcp_servers: list[str] | str = "all"
    custom_tools: list[str] | str = "all"
    skills: list[str] | str = "all"
    memory: bool = True
    created_at: float | None = None

    # --- helpers ---------------------------------------------------------
    def _allows(self, spec: list[str] | str, name: str) -> bool:
        if spec == "all" or spec is None:
            return True
        if isinstance(spec, str):
            return spec == name or spec == "all"
        return name in spec or "all" in spec

    def allows_tool(self, name: str) -> bool:
        return self._allows(self.tools, name)

    def allows_mcp(self, server_id: str) -> bool:
        return self._allows(self.mcp_servers, server_id)

    def allows_custom_tool(self, name: str) -> bool:
        return self._allows(self.custom_tools, name)

    def allows_skill(self, name: str) -> bool:
        return self._allows(self.skills, name)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def dump_agent(agent: Agent) -> str:
    meta: dict[str, Any] = {
        "name": agent.name,
        "description": agent.description,
        "model": agent.model,
        "approval": agent.approval,
        "reasoning_effort": agent.reasoning_effort,
        "tools": agent.tools,
        "mcp_servers": agent.mcp_servers,
        "custom_tools": agent.custom_tools,
        "skills": agent.skills,
        "memory": agent.memory,
    }
    meta = {k: v for k, v in meta.items() if v is not None}
    front = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{front}\n---\n{agent.soul.rstrip()}\n"


class AgentStore:
    def __init__(self, agents_dir: Path):
        self.dir = Path(agents_dir)
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, agent_id: str) -> Path:
        if not isinstance(agent_id, str) or not _AGENT_ID_RE.match(agent_id):
            raise ValueError("invalid agent id")
        path = (self.dir / f"{agent_id}.md").resolve()
        if path.parent != self.dir.resolve():
            raise ValueError("invalid agent id")
        return path

    def ensure_default(self) -> None:
        if not any(self.dir.glob("*.md")):
            self.save(
                Agent(
                    id="default",
                    name="Default",
                    description="General-purpose coding agent",
                    soul=DEFAULT_SOUL,
                )
            )

    def list(self) -> list[Agent]:
        out = []
        for p in sorted(self.dir.glob("*.md")):
            try:
                out.append(self._load(p))
            except OSError:
                continue
        return out

    def _load(self, path: Path) -> Agent:
        meta, body = parse_frontmatter(path.read_text(encoding="utf-8"))
        return Agent(
            id=path.stem,
            name=str(meta.get("name") or path.stem),
            description=str(meta.get("description") or ""),
            soul=body.strip() or DEFAULT_SOUL,
            model=meta.get("model") or None,
            approval=meta.get("approval") or None,
            reasoning_effort=meta.get("reasoning_effort") or None,
            tools=_norm_spec(meta.get("tools"), "all"),
            mcp_servers=_norm_spec(meta.get("mcp_servers"), "all"),
            custom_tools=_norm_spec(meta.get("custom_tools"), "all"),
            skills=_norm_spec(meta.get("skills"), "all"),
            memory=bool(meta.get("memory", True)),
            created_at=path.stat().st_mtime,
        )

    def get(self, agent_id: str) -> Agent | None:
        try:
            path = self._path(agent_id)
        except ValueError:
            return None
        if not path.exists():
            return None
        return self._load(path)

    def save(self, agent: Agent) -> Agent:
        raw = (agent.id or slugify(agent.name)).lower()
        agent.id = re.sub(r"[^a-z0-9_-]+", "-", raw).strip("-_")[:64] or slugify(agent.name, max_len=64)
        if not _AGENT_ID_RE.match(agent.id):
            raise ValueError("invalid agent id")
        atomic_write_text(self._path(agent.id), dump_agent(agent))
        return agent

    def delete(self, agent_id: str) -> bool:
        if agent_id == "default":
            return False
        try:
            path = self._path(agent_id)
        except ValueError:
            return False
        if path.exists():
            path.unlink()
            return True
        return False


def _norm_spec(value: Any, default: str = "all") -> list[str] | str:
    if value is None:
        return default
    if isinstance(value, str):
        return value if value == "all" else [v.strip() for v in value.split(",") if v.strip()]
    if isinstance(value, list):
        return [str(v) for v in value]
    return default


__all__ = ["Agent", "AgentStore", "BUILTIN_TOOL_NAMES", "DEFAULT_SOUL", "dump_agent"]
