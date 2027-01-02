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

import os
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from ..util import atomic_write_text, clean_child_env, estimate_tokens, now, parse_frontmatter, slugify

PACKAGE_BUILTIN_DIR = Path(__file__).resolve().parent.parent / "builtin_skills"
_SKILL_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
# Remote-only git sources: ext::/file:: helpers and option-like values are rejected.
_GIT_SOURCE_RE = re.compile(r"^(?:(?:https?|ssh|git)://[^\s]+|[A-Za-z0-9._-]+@[A-Za-z0-9.-]+:[^\s]+)$")
_SUPPORT_DIRS = ("references", "templates", "scripts", "assets")
MAX_BODY_CHARS = 60_000
MAX_ZIP_FILES = 1_000
MAX_ZIP_BYTES = 50 * 1024 * 1024
MAX_TREE_BYTES = 50 * 1024 * 1024


class SkillError(Exception):
    """User-facing skill operation error."""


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
        root = self.path.parent.resolve()
        out: list[str] = []
        for sub in _SUPPORT_DIRS:
            base = root / sub
            if base.is_dir():
                for p in sorted(base.rglob("*")):
                    try:
                        if p.is_symlink() or not p.is_file() or root not in p.resolve().parents:
                            continue
                    except OSError:
                        continue
                    out.append(str(p.relative_to(root)))
        return out


def _safe_md(path: Path, base: Path) -> bool:
    """SKILL.md must be a regular file whose resolved path stays inside ``base``."""
    try:
        if path.is_symlink():
            return False
        resolved = path.resolve()
        return path.is_file() and base.resolve() in resolved.parents
    except OSError:
        return False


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
                if _safe_md(md, builtin):
                    out.append((md.parent, "builtin"))
        for md in sorted(self.dir.rglob("SKILL.md")):
            if not _safe_md(md, self.dir):
                continue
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
                root = Path(tmp.name)
                with zipfile.ZipFile(zpath) as zf:
                    infos = zf.infolist()
                    if len(infos) > MAX_ZIP_FILES:
                        raise SkillError(f"zip has too many entries (max {MAX_ZIP_FILES})")
                    total = 0
                    for info in infos:
                        mode = (info.external_attr >> 16) & 0o170000
                        if stat.S_ISLNK(mode):
                            raise SkillError("zip contains symlinks — refusing to install")
                        if info.flag_bits & 0x1:
                            raise SkillError("zip is encrypted — refusing to install")
                        name = info.filename
                        if "\\" in name or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
                            raise SkillError("zip contains unsafe paths")
                        parts = PurePosixPath(name).parts
                        if any(part == ".." for part in parts):
                            raise SkillError("zip contains unsafe paths")
                        dest = (root / name).resolve()
                        root_r = root.resolve()
                        if dest != root_r and root_r not in dest.parents:
                            raise SkillError("zip contains unsafe paths")
                        if info.is_dir():
                            continue
                        total += info.file_size
                        if total > MAX_ZIP_BYTES:
                            raise SkillError(f"zip expands to more than {MAX_ZIP_BYTES // (1024 * 1024)} MB — refusing to install")
                    written = 0
                    for info in infos:
                        dest = root / info.filename
                        if info.is_dir():
                            dest.mkdir(parents=True, exist_ok=True)
                            continue
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        with zf.open(info) as src, dest.open("wb") as out:
                            while True:
                                chunk = src.read(256 * 1024)
                                if not chunk:
                                    break
                                written += len(chunk)
                                if written > MAX_ZIP_BYTES:
                                    raise SkillError(f"zip expands to more than {MAX_ZIP_BYTES // (1024 * 1024)} MB — refusing to install")
                                out.write(chunk)
                return self._install_from_tree(root, origin)
            if source_type == "git":
                # Reject option injection, ext::/file:: transport helpers and local paths;
                # remote URLs only. GIT_TERMINAL_PROMPT=0 keeps a private repo from hanging.
                if value.startswith("-") or "::" in value or not _GIT_SOURCE_RE.match(value):
                    raise SkillError("git source must be an http(s), ssh://, git:// or git@host:repo URL")
                tmp = tempfile.TemporaryDirectory(prefix="salfa-skills-")
                try:
                    proc = subprocess.run(
                        [
                            "git", "-c", "protocol.ext.allow=never", "-c", "protocol.file.allow=never",
                            "clone", "--depth", "1", "--no-tags", "--", value, tmp.name,
                        ],
                        capture_output=True, text=True, timeout=120,
                        env={**clean_child_env(), "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "echo"},
                    )
                except FileNotFoundError as exc:
                    raise SkillError("git is not installed on the backend host") from exc
                except subprocess.TimeoutExpired as exc:
                    raise SkillError("git clone timed out after 120s") from exc
                if proc.returncode != 0:
                    raise SkillError(f"git clone failed: {(proc.stderr or '').strip()[:300]}")
                return self._install_from_tree(Path(tmp.name), origin)
            raise SkillError(f"unknown install source: {source_type}")
        finally:
            if tmp is not None:
                tmp.cleanup()

    def _install_from_tree(self, root: Path, origin: str) -> list[str]:
        root = Path(root)
        skill_dirs: list[Path] = []
        root_md = root / "SKILL.md"
        if _safe_md(root_md, root):
            skill_dirs.append(root)
        # Walk without following directory symlinks; never treat a symlinked SKILL.md as a skill.
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = sorted(
                d for d in dirnames
                if not d.startswith(".") and d != "node_modules" and not os.path.islink(os.path.join(dirpath, d))
            )
            sdir = Path(dirpath)
            if sdir == root or "SKILL.md" not in filenames:
                continue
            md = sdir / "SKILL.md"
            if md.is_symlink() or not _safe_md(md, root):
                continue
            skill_dirs.append(sdir)
        if not skill_dirs:
            raise SkillError("no SKILL.md found in the source")

        def _ignore(dirpath: str, names: list[str]) -> set[str]:
            ignored: set[str] = set()
            for name in names:
                p = Path(dirpath) / name
                try:
                    if p.is_symlink():
                        ignored.add(name)
                        continue
                except OSError:
                    ignored.add(name)
                    continue
                if name in (".git", "__pycache__") or name.endswith(".pyc"):
                    ignored.add(name)
            return ignored

        installed: list[str] = []
        for sdir in skill_dirs[:50]:
            try:
                meta, _ = parse_frontmatter((sdir / "SKILL.md").read_text(encoding="utf-8"))
            except OSError:
                continue
            # Refuse oversized skill folders (untrusted archives / repos could be disk bombs).
            total = 0
            for dirpath, dirnames, filenames in os.walk(sdir, followlinks=False):
                dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
                for fn in filenames:
                    p = Path(dirpath) / fn
                    try:
                        if p.is_symlink():
                            continue
                        total += p.stat().st_size
                    except OSError:
                        continue
                    if total > MAX_TREE_BYTES:
                        raise SkillError(f"skill folder is larger than {MAX_TREE_BYTES // (1024 * 1024)} MB — refusing to install")
            name = slugify(str(meta.get("name") or sdir.name))
            if len(name) > 64:
                name = name[:64].rstrip("-")
            existing = self.get(name)
            if existing and existing.origin == "builtin":
                name = f"{name}-custom"[:64].rstrip("-")
            dest = self.dir / name
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(sdir, dest, ignore=_ignore)
            # Belt and braces: if a symlink slipped in through a race, remove it / refuse.
            for dirpath, dirnames, filenames in os.walk(dest, followlinks=False):
                if any(os.path.islink(os.path.join(dirpath, n)) for n in (*dirnames, *filenames)):
                    shutil.rmtree(dest, ignore_errors=True)
                    raise SkillError("skill source contains symlinks — refusing to install")
            md_path = dest / "SKILL.md"
            if md_path.is_symlink() or not _safe_md(md_path, dest):
                shutil.rmtree(dest, ignore_errors=True)
                raise SkillError("skill SKILL.md is not a regular file inside the skill folder")
            meta2, body = parse_frontmatter(md_path.read_text(encoding="utf-8"))
            desc = str(meta2.get("description") or "").strip() or f"Installed skill {name}"
            extra = {k: v for k, v in meta2.items() if k not in ("name", "description")}
            extra["origin"] = str(meta2.get("origin") or origin)
            atomic_write_text(md_path, render_skill_md(name, desc, body, extra))
            installed.append(name)
        return installed

    # --- prompt index ----------------------------------------------------
    def index(
        self, *, agent: Any = None, disabled: list[str] | None = None, max_items: int = 40,
        desc_limit: int = 160, only: list[str] | None = None,
    ) -> list[dict[str, str]]:
        items: list[dict[str, str]] = []
        only_set = set(only) if only is not None else None
        for sk in self.list(disabled):
            if not sk.enabled:
                continue
            if only_set is not None and sk.name not in only_set:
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


__all__ = ["Skill", "SkillStore", "SkillError", "parse_frontmatter", "render_skill_md", "PACKAGE_BUILTIN_DIR", "estimate_tokens"]
