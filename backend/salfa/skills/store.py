"""Skill catalog — progressive-disclosure procedural knowledge.

A skill is a directory holding ``SKILL.md`` (YAML frontmatter + markdown body) plus
optional ``references/``, ``templates/``, ``scripts/`` and ``assets/`` folders.

- Built-in skills ship inside the ``salfa`` package (read-only).
- User / learned / installed skills live in ``<SALFA_HOME>/skills/[category/]<name>/``.

Only the skill *index* (name + description) enters the system prompt. The body is loaded
on demand through the ``skill_view`` tool, so adding skills never bloats the context and
loading one never breaks the prompt cache.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ..util import atomic_write_text, estimate_tokens, now, slugify

PACKAGE_BUILTIN_DIR = Path(__file__).resolve().parent.parent / "builtin_skills"
_SKILL_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SUPPORT_DIRS = ("references", "templates", "scripts", "assets")
MAX_BODY_CHARS = 60_000


class SkillError(Exception):
    """User-facing skill operation error."""


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    text = text.replace("\r\n", "\n")
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            raw = text[4:end]
            body = text[end + 4 :].lstrip("\n")
            try:
                meta = yaml.safe_load(raw) or {}
            except yaml.YAMLError:
                meta = {}
            return (meta if isinstance(meta, dict) else {}), body
    return {}, text


def render_skill_md(name: str, description: str, body: str, extra: dict[str, Any] | None = None) -> str:
    meta: dict[str, Any] = {"name": name, "description": description}
    if extra:
        for k, v in extra.items():
            if v is not None:
                meta[k] = v
    front = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, width=1000).strip()
    return f"---\n{front}\n---\n{body.rstrip()}\n"


@dataclass
class Skill:
    name: str
    description: str
    origin: str  # builtin | user | learned | installed
    category: str | None
    path: Path
    body: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True

    def to_dict(self, *, include_body: bool = False) -> dict[str, Any]:
        d: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "origin": self.origin,
            "category": self.category,
            "enabled": self.enabled,
            "path": str(self.path),
        }
        if include_body:
            d["body"] = self.body
            d["files"] = self.files()
            d["chars"] = len(self.body)
        return d

    def files(self) -> list[str]:
        root = self.path.parent
        out: list[str] = []
        for sub in _SUPPORT_DIRS:
            base = root / sub
            if base.is_dir():
                for p in sorted(base.rglob("*")):
                    if p.is_file():
                        out.append(str(p.relative_to(root)))
        return out


class SkillStore:
    def __init__(self, skills_dir: Path, *, db: Any = None):
        self.dir = Path(skills_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db = db

    # --- discovery -------------------------------------------------------
    def _iter_candidates(self) -> list[tuple[Path, str]]:
        """(skill_dir, origin) for built-ins and user skills."""
        out: list[tuple[Path, str]] = []
        builtin = PACKAGE_BUILTIN_DIR
        if builtin.is_dir():
            for md in builtin.glob("*/SKILL.md"):
                out.append((md.parent, "builtin"))
        for md in sorted(self.dir.rglob("SKILL.md")):
            rel = md.parent.relative_to(self.dir)
            if any(part.startswith(".") for part in rel.parts):
                continue
            if len(rel.parts) > 2:  # only <name>/ or <category>/<name>/
                continue
            out.append((md.parent, "user"))
        return out

    def _load_dir(self, skill_dir: Path, origin_hint: str, disabled: set[str]) -> Skill | None:
        md = skill_dir / "SKILL.md"
        try:
            text = md.read_text(encoding="utf-8")
        except OSError:
            return None
        meta, body = parse_frontmatter(text)
        name = str(meta.get("name") or skill_dir.name)
        description = str(meta.get("description") or "").strip()
        origin = meta.get("origin") if isinstance(meta.get("origin"), str) else None
        if origin_hint == "builtin":
            origin = "builtin"
            category = "built-in"
        else:
            origin = origin or "user"
            rel = skill_dir.relative_to(self.dir)
            category = rel.parts[0] if len(rel.parts) > 1 else (meta.get("category") or None)
        return Skill(
            name=name,
            description=description,
            origin=origin,
            category=category,
            path=md,
            body=body,
            meta=meta,
            enabled=name not in disabled,
        )

    def _disabled(self, disabled: list[str] | None) -> set[str]:
        return set(disabled or [])

    def list(self, disabled: list[str] | None = None) -> list[Skill]:
        off = self._disabled(disabled)
        skills: dict[str, Skill] = {}
        for skill_dir, origin in self._iter_candidates():
            sk = self._load_dir(skill_dir, origin, off)
            if sk is None:
                continue
            # user skills shadow built-ins with the same name
            if sk.name in skills and skills[sk.name].origin != "builtin":
                continue
            skills[sk.name] = sk
        return sorted(skills.values(), key=lambda s: (s.category or "zzz", s.name))

    def get(self, name: str, disabled: list[str] | None = None) -> Skill | None:
        for s in self.list(disabled):
            if s.name == name:
                return s
        return None

    def _require_user_skill(self, name: str) -> Skill:
        sk = self.get(name)
        if sk is None:
            raise SkillError(f"skill {name!r} not found")
        if sk.origin == "builtin":
            raise SkillError("built-in skills are read-only — create a new skill instead")
        return sk

    # --- view ------------------------------------------------------------
    def view(self, name: str, file: str | None = None, disabled: list[str] | None = None) -> dict[str, Any]:
        sk = self.get(name, disabled)
        if sk is None:
            raise SkillError(f"skill {name!r} not found")
        out: dict[str, Any] = {
            "name": sk.name,
            "description": sk.description,
            "origin": sk.origin,
            "files": sk.files(),
            "enabled": sk.enabled,
        }
        if file:
            root = sk.path.parent.resolve()
            target = (root / file).resolve()
            if root not in target.parents or not target.exists() or not target.is_file():
                raise SkillError(f"file {file!r} is not part of skill {name!r}")
            text = target.read_text(encoding="utf-8", errors="replace")
            if len(text) > MAX_BODY_CHARS:
                text = text[:MAX_BODY_CHARS] + f"\n... [truncated {len(text) - MAX_BODY_CHARS} chars]"
            out["file"] = file
            out["content"] = text
        else:
            out["content"] = sk.body
        return out

    # --- create / update / delete ---------------------------------------
    def create(
        self,
        name: str,
        description: str,
        body: str,
        *,
        category: str | None = None,
        origin: str = "user",
        overwrite: bool = False,
    ) -> Skill:
        name = slugify(name, max_len=64)
        if not _SKILL_NAME.match(name):
            raise SkillError("skill names use lowercase letters, digits, '-' and '_'")
        if not description.strip():
            raise SkillError("a skill needs a one-line description (used in the prompt index)")
        if self.get(name) is not None and not overwrite:
            raise SkillError(f"skill {name!r} already exists")
        existing = self.get(name)
        if existing and existing.origin == "builtin":
            raise SkillError("a built-in skill has this name — choose another name")
        if len(body) > MAX_BODY_CHARS * 2:
            raise SkillError("skill body is too large (max 120k chars)")
        if category:
            category = slugify(category, max_len=32)
        base = self.dir / category / name if category else self.dir / name
        base.mkdir(parents=True, exist_ok=True)
        extra = {"origin": origin, "version": "0.1.0", "updated": int(now())}
        atomic_write_text(base / "SKILL.md", render_skill_md(name, description.strip(), body, extra))
        return self.get(name)  # type: ignore[return-value]

    def update(self, name: str, *, description: str | None = None, body: str | None = None) -> Skill:
        sk = self._require_user_skill(name)
        new_desc = description.strip() if description is not None and description.strip() else sk.description
        new_body = body if body is not None else sk.body
        meta = dict(sk.meta)
        meta["name"] = sk.name
        meta["description"] = new_desc
        meta["origin"] = sk.origin
        meta["updated"] = int(now())
        atomic_write_text(sk.path, render_skill_md(sk.name, new_desc, new_body, {k: v for k, v in meta.items() if k not in ("name", "description")}))
        return self.get(name)  # type: ignore[return-value]

    def patch(self, name: str, old_text: str, new_text: str) -> Skill:
        sk = self._require_user_skill(name)
        if not old_text:
            raise SkillError("old_text is required")
        if old_text not in sk.body:
            raise SkillError("old_text was not found in the skill body")
        if sk.body.count(old_text) > 1:
            raise SkillError("old_text appears more than once — include more context")
        return self.update(name, body=sk.body.replace(old_text, new_text, 1))

    def delete(self, name: str) -> None:
        sk = self._require_user_skill(name)
        shutil.rmtree(sk.path.parent, ignore_errors=True)
        # prune empty category dir
        try:
            parent = sk.path.parent.parent
            if parent != self.dir and parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
        except OSError:
            pass

    # --- install from outside -------------------------------------------
    def install(self, source_type: str, value: str, *, origin: str = "installed") -> list[str]:
        """Install skills from a folder, a zip archive or a git repository."""
        value = (value or "").strip()
        if not value:
            raise SkillError("nothing to install: give a path, zip file or git URL")
        tmp: tempfile.TemporaryDirectory | None = None
        try:
            if source_type == "path":
                root = Path(value).expanduser()
                if not root.is_dir():
                    raise SkillError(f"folder not found: {value}")
                return self._install_from_tree(root, origin)
            if source_type == "zip":
                zpath = Path(value).expanduser()
                if not zpath.is_file():
                    raise SkillError(f"zip file not found: {value}")
                tmp = tempfile.TemporaryDirectory(prefix="salfa-skills-")
                with zipfile.ZipFile(zpath) as zf:
                    for member in zf.namelist():
                        dest = (Path(tmp.name) / member).resolve()
                        if Path(tmp.name).resolve() not in dest.parents and dest != Path(tmp.name).resolve():
                            raise SkillError("zip contains unsafe paths")
                    zf.extractall(tmp.name)
                return self._install_from_tree(Path(tmp.name), origin)
            if source_type == "git":
                tmp = tempfile.TemporaryDirectory(prefix="salfa-skills-")
                try:
                    proc = subprocess.run(
                        ["git", "clone", "--depth", "1", value, tmp.name],
                        capture_output=True, text=True, timeout=120,
                    )
                except FileNotFoundError as exc:
                    raise SkillError("git is not installed on the backend host") from exc
                if proc.returncode != 0:
                    raise SkillError(f"git clone failed: {(proc.stderr or '').strip()[:300]}")
                return self._install_from_tree(Path(tmp.name), origin)
            raise SkillError(f"unknown install source: {source_type}")
        finally:
            if tmp is not None:
                tmp.cleanup()

    def _install_from_tree(self, root: Path, origin: str) -> list[str]:
        skill_dirs: list[Path] = []
        if (root / "SKILL.md").is_file():
            skill_dirs.append(root)
        for md in sorted(root.rglob("SKILL.md")):
            if md.parent == root:
                continue
            if any(part.startswith(".") or part == "node_modules" for part in md.relative_to(root).parts):
                continue
            skill_dirs.append(md.parent)
        if not skill_dirs:
            raise SkillError("no SKILL.md found in the source")
        installed: list[str] = []
        for sdir in skill_dirs[:50]:
            try:
                meta, _ = parse_frontmatter((sdir / "SKILL.md").read_text(encoding="utf-8"))
            except OSError:
                continue
            name = slugify(str(meta.get("name") or sdir.name))
            if len(name) > 64:
                name = name[:64].rstrip("-")
            existing = self.get(name)
            if existing and existing.origin == "builtin":
                name = f"{name}-custom"[:64].rstrip("-")
            dest = self.dir / name
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(sdir, dest, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"))
            md_path = dest / "SKILL.md"
            meta2, body = parse_frontmatter(md_path.read_text(encoding="utf-8"))
            desc = str(meta2.get("description") or "").strip() or f"Installed skill {name}"
            extra = {k: v for k, v in meta2.items() if k not in ("name", "description")}
            extra["origin"] = str(meta2.get("origin") or origin)
            atomic_write_text(md_path, render_skill_md(name, desc, body, extra))
            installed.append(name)
        return installed

    # --- prompt index ----------------------------------------------------
    def index(self, *, agent: Any = None, disabled: list[str] | None = None, max_items: int = 40, desc_limit: int = 160) -> list[dict[str, str]]:
        items: list[dict[str, str]] = []
        for sk in self.list(disabled):
            if not sk.enabled:
                continue
            if agent is not None and not agent.allows_skill(sk.name):
                continue
            desc = sk.description.replace("\n", " ").strip()
            if len(desc) > desc_limit:
                desc = desc[: desc_limit - 1].rstrip() + "…"
            items.append({"name": sk.name, "description": desc, "category": sk.category or ""})
            if len(items) >= max_items:
                break
        return items

    def validate_name(self, name: str) -> str:
        n = slugify(name, max_len=64)
        if not _SKILL_NAME.match(n):
            raise SkillError("invalid skill name")
        return n


__all__ = ["Skill", "SkillStore", "SkillError", "parse_frontmatter", "render_skill_md", "PACKAGE_BUILTIN_DIR", "estimate_tokens"]
