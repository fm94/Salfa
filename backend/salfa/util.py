"""Small shared helpers: ids, time, atomic writes, .env files, token estimates."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any


def now() -> float:
    return time.time()


BINARY_SNIFF = 8192


def is_binary_bytes(raw: bytes, sniff: int = BINARY_SNIFF) -> bool:
    """Cheap binary detection shared by file previews, change tracking and tools."""
    return b"\x00" in raw[:sniff]


def new_id(prefix: str, nbytes: int = 6) -> str:
    return f"{prefix}_{secrets.token_hex(nbytes)}"


def dumps(obj: Any, *, sort_keys: bool = False) -> str:
    """Compact, deterministic JSON for storage (key order preserved by default)."""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=sort_keys)


def loads(text: str | None, default: Any = None) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return default


def normalize_tool_calls(raw: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Clean provider tool calls: unique ids and string JSON arguments (deterministic)."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for tc in raw:
        if not isinstance(tc, dict) or not tc.get("name"):
            continue
        tid = str(tc.get("id") or "")
        if not tid or tid in seen:
            tid = new_id("call", 4)
        seen.add(tid)
        args = tc.get("arguments")
        if not isinstance(args, str):
            args = dumps(args if args is not None else {})
        out.append({"id": tid, "name": str(tc["name"]), "arguments": args})
    return out


def atomic_write_text(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# --- token estimation --------------------------------------------------------

def estimate_tokens(text: str | None) -> int:
    """Cheap token estimate (~4 chars/token). Real numbers come from provider usage."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def estimate_messages_tokens(messages: list[dict]) -> int:
    """Rough prompt-token estimate for a list of internal message dicts."""
    total = 0
    for m in messages:
        total += 4  # per-message overhead
        content = m.get("content")
        if isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "text":
                    total += estimate_tokens(str(part.get("text") or ""))
                elif part.get("type") in ("image_url", "input_image"):
                    total += 800
        else:
            total += estimate_tokens(content or "")
        if m.get("reasoning"):
            total += estimate_tokens(m.get("reasoning"))
        for tc in m.get("tool_calls") or []:
            total += estimate_tokens(tc.get("name") or "") + estimate_tokens(tc.get("arguments") or "") + 8
    return total


def truncate_text(text: str, limit: int, *, head_ratio: float = 0.7) -> tuple[str, bool]:
    """Truncate to ``limit`` chars keeping head and tail. Returns (text, truncated)."""
    if text is None:
        return "", False
    if len(text) <= limit or limit <= 0:
        return text, False
    marker = "\n... [truncated {n} chars] ...\n"
    marker_len = len(marker.format(n=len(text)))
    keep = max(0, limit - marker_len)
    head = int(keep * head_ratio)
    tail = keep - head
    out = text[:head] + marker.format(n=len(text)) + (text[-tail:] if tail > 0 else "")
    return out, True


# --- .env files --------------------------------------------------------------

_ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        inner = value[1:-1]
        if value[0] == '"':
            out: list[str] = []
            i = 0
            escapes = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}
            while i < len(inner):
                ch = inner[i]
                if ch == "\\" and i + 1 < len(inner):
                    nxt = inner[i + 1]
                    out.append(escapes.get(nxt, "\\" + nxt))
                    i += 2
                else:
                    out.append(ch)
                    i += 1
            inner = "".join(out)
        return inner
    return value


def clean_child_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """Copy the environment for a child process without Salfa/provider secrets.

    Provider keys live in ``<home>/.env`` and are normally not exported, but a user or
    launcher may export ``SALFA_*_API_KEY`` / ``SALFA_TOKEN``. Subprocesses spawned by tools,
    MCP servers, git clones, update steps and workers have no reason to inherit them; the
    agent shell gets its task token added back explicitly by ``build_shell_env``.
    """
    env = dict(os.environ if base is None else base)
    for key in list(env):
        if key == "SALFA_TOKEN" or re.match(r"^SALFA_.*(?:API_KEY|TOKEN|SECRET|PASSWORD|PASSWD)$", key):
            env.pop(key, None)
    return env


def read_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        m = _ENV_LINE.match(line)
        if m:
            out[m.group(1)] = _unquote(m.group(2))
    return out


def write_env_var(path: Path, key: str, value: str) -> None:
    """Set KEY=value in a .env file, preserving comments and other lines."""
    path = Path(path)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    if re.fullmatch(r"[A-Za-z0-9_./:@+-]*", value):
        rendered = f"{key}={value}"
    else:
        escaped = (
            value.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n")
            .replace("\r", "\\r")
            .replace("\t", "\\t")
        )
        rendered = f'{key}="{escaped}"'

    replaced = False
    for i, line in enumerate(lines):
        m = _ENV_LINE.match(line)
        if m and m.group(1) == key and not line.lstrip().startswith("#"):
            lines[i] = rendered
            replaced = True
            break
    if not replaced:
        lines.append(rendered)
    atomic_write_text(path, "\n".join(lines) + "\n")


# --- misc --------------------------------------------------------------------

def slugify(value: str, *, max_len: int = 64) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower()).strip("-")
    return (slug or "item")[:max_len]


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def sha256_short(text: str, n: int = 12) -> str:
    return sha256_text(text)[:n]


def ensure_within(root: Path, candidate: Path) -> Path:
    """Resolve ``candidate`` and refuse anything outside ``root``."""
    root_r = Path(root).resolve()
    target = (Path(candidate) if Path(candidate).is_absolute() else root_r / candidate).resolve()
    if target != root_r and root_r not in target.parents:
        raise ValueError(f"path escapes the working directory: {candidate}")
    return target


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Split a Markdown document with YAML frontmatter into ``(metadata, body)``."""
    text = text.replace("\r\n", "\n")
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            raw = text[4:end]
            body = text[end + 4 :].lstrip("\n")
            import yaml

            try:
                meta = yaml.safe_load(raw) or {}
            except yaml.YAMLError:
                meta = {}
            return (meta if isinstance(meta, dict) else {}), body
    return {}, text


def env_ref(name: str) -> str:
    return "${" + name + "}"


_ENV_REF = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")


def parse_env_ref(value: str | None) -> str | None:
    """Return the variable name when ``value`` is a ``${VAR}`` reference."""
    if not value:
        return None
    m = _ENV_REF.match(value.strip())
    return m.group(1) if m else None
