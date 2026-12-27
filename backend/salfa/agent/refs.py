"""@-references in user messages: files, symbols (functions/classes), symbol index."""

from __future__ import annotations

import re
from typing import Any

# Directories always skipped when scanning for symbols
SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", "out", "target",
    ".next", ".nuxt", ".cache", ".pytest_cache", ".mypy_cache", ".idea", ".vs", "coverage",
    ".hermes", ".salfa", ".turbo", ".parcel-cache",
}
MAX_FILE_BYTES = 800_000
MAX_SCAN_FILES = 4000
MAX_BLOCK_LINES = 220

# `@path` or `@path#symbol` — must not be preceded by a word char, @, / or . (emails, decorators)
REF_RE = re.compile(r"(?<![\w@/.])(@[A-Za-z0-9_][\w./\\-]*)(?:#([A-Za-z_$][\w$]*))?")

# Symbol declaration patterns (name in group 1, kind in group 2 where present)
_SYMBOL_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*\("), "function"),
    (re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)"), "class"),
    (re.compile(r"^\s*(?:export\s+)?(?:interface|type|enum|struct|trait|record)\s+([A-Za-z_$][\w$]*)"), "type"),
    (re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>"), "function"),
    (re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\("), "function"),
    (re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+([A-Za-z_]\w*)"), "function"),
    (re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*\("), "function"),
    (re.compile(r"^\s*(?:public|private|protected|internal)?\s*(?:static\s+)?(?:final\s+)?(?:abstract\s+)?[\w<>\[\],\s?]+\s+([A-Za-z_]\w*)\s*\([^;]*\)\s*(?:throws [\w.,\s]+)?\{\s*$"), "method"),
    (re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*"), "const"),
]

_BRACE_LANGS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".java", ".kt", ".kts", ".rs", ".go", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".swift", ".scala", ".php", ".dart", ".sol", ".vue", ".svelte"}
_PY_LANGS = {".py", ".pyi"}
_HASH_COMMENT_LANGS = {".py", ".pyi", ".rb", ".sh", ".bash", ".zsh", ".yaml", ".yml", ".toml", ".r", ".pl", ".ps1", ".fish"}


def _ext(path: str) -> str:
    i = path.rfind(".")
    return path[i:].lower() if i >= 0 else ""


def comment_prefix(path: str) -> str:
    ext = _ext(path)
    if ext in _HASH_COMMENT_LANGS:
        return "#"
    if ext in {".sql", ".lua", ".hs"}:
        return "--"
    if ext == ".html" or ext == ".xml":
        return "<!--"
    return "//"


def extract_symbols(text: str, path: str, *, limit: int = 200) -> list[dict[str, Any]]:
    """Regex-based symbol index for common languages (functions, classes, types, consts)."""
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for lineno, line in enumerate(text.splitlines(), start=1):
        if len(line) > 400:
            continue
        stripped = line.lstrip()
        if not stripped or stripped.startswith(("//", "#", "*", "/*", "--")):
            continue
        for rx, kind in _SYMBOL_PATTERNS:
            m = rx.match(line)
            if not m:
                continue
            name = m.group(1)
            if not name or name in ("if", "for", "while", "switch", "catch", "return", "else", "new", "class", "function", "const", "let", "var", "await"):
                break
            key = (name, lineno)
            if key in seen:
                break
            seen.add(key)
            out.append({"name": name, "kind": kind, "line": lineno})
            break
        if len(out) >= limit:
            break
    return out


def find_symbol_block(text: str, symbol: str, path: str) -> tuple[int, int] | None:
    """(start_line, end_line) 1-based of the symbol's definition block, or None."""
    lines = text.splitlines()
    ext = _ext(path)
    decl = extract_symbols(text, path, limit=1000)
    hits = [d for d in decl if d["name"] == symbol]
    if not hits:
        return None
    start = hits[0]["line"]  # 1-based
    if len(lines) < start:
        return None
    # Python-style: block ends at the next line with indent <= start indent
    if ext in _PY_LANGS:
        first = lines[start - 1]
        base_indent = len(first) - len(first.lstrip())
        end = start
        while end < len(lines):
            nxt = lines[end]  # 0-based index end == next line after current end
            if nxt.strip() and (len(nxt) - len(nxt.lstrip())) <= base_indent:
                break
            end += 1
        while end > start and not lines[end - 1].strip():
            end -= 1
        return start, min(end, start + MAX_BLOCK_LINES - 1)
    if ext in _BRACE_LANGS or ext == "" or ext in {".json"}:
        # Walk forward counting braces from the declaration line
        depth = 0
        opened = False
        end = start
        while end <= len(lines) and end - start < MAX_BLOCK_LINES:
            ln = lines[end - 1]
            # crude string/comment stripper so braces in strings don't count
            cl = re.sub(r"`(?:\\.|[^`\\])*`|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|//.*$", "", ln)
            for ch in cl:
                if ch == "{":
                    depth += 1
                    opened = True
                elif ch == "}":
                    depth -= 1
            if opened and depth <= 0:
                return start, end
            end += 1
        return start, max(start, end - 1)
    # Unknown language: from declaration to the next blank-line-then-nonindented line
    end = start
    while end < len(lines) and end - start < 40:
        end += 1
    return start, end


def parse_refs(text: str) -> list[dict[str, Any]]:
    """Extract `@path` / `@path#symbol` tokens in order of appearance."""
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for m in REF_RE.finditer(text or ""):
        raw = m.group(1)
        path = raw[1:].replace("\\", "/").strip().rstrip(".")
        sym = m.group(2) or ""
        path = path.rstrip("/")
        if not path:
            continue
        # skip things that are clearly not files (emails handled by lookbehind; URLs by lookbehind '/')
        if "." not in path and "#" not in m.group(0):
            # allow directory refs only when they exist; runtime decides
            pass
        key = (path, sym)
        if key in seen:
            continue
        seen.add(key)
        out.append({"path": path, "symbol": sym, "token": m.group(0)})
    return out


def strip_refs(text: str) -> str:
    out = REF_RE.sub("", text or "")
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"[ \t]+([,.;:!?])", r"\1", out)
    return out.strip()


def symbol_line_matches(text: str, query: str, path: str, *, limit: int = 40) -> list[dict[str, Any]]:
    """Symbols whose name contains the query (case-insensitive), with line numbers."""
    q = (query or "").lower()
    out = []
    for d in extract_symbols(text, path, limit=1000):
        if not q or q in d["name"].lower():
            out.append(d)
            if len(out) >= limit:
                break
    return out
