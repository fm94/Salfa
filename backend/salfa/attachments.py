"""Chat attachments: upload validation, text extraction, storage paths, image scanning.

Used by the runtime, agent wire conversion and API routes. Images travel as native provider
content parts (OpenAI ``image_url`` / Anthropic ``image`` / Responses ``input_image``); text
and document files are extracted into an ``<attachments>`` block appended to the user message;
local images produced by tools / assistant messages (``MEDIA:/path``, markdown image links,
named tool result fields) are copied into task storage and returned as message metadata so
the GUI can show screenshots inline.
"""

from __future__ import annotations

import base64
import html
import io
import json
import mimetypes
import os
import re
import zipfile
from pathlib import Path
from typing import Any

MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024
MAX_TEXT_EXTRACT_CHARS = 120_000
MAX_ATTACHMENTS_PER_MESSAGE = 8
MAX_MESSAGE_ATTACHMENT_BYTES = 40 * 1024 * 1024
# Native image parts in a model request: the newest N user images are replayed; older ones
# keep their text hint (mirrors Hermes' replay window and keeps requests bounded).
MAX_NATIVE_IMAGES = 3
MAX_GENERATED_IMAGE_BYTES = 20 * 1024 * 1024
MAX_GENERATED_IMAGES_PER_MESSAGE = 6

IMAGE_EXTS = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}
# Raster types that are safe to serve inline in a browser (no script execution).
SAFE_INLINE_MIMES = frozenset(IMAGE_EXTS.values())

TEXT_EXTS = {
    ".txt", ".text", ".md", ".markdown", ".rst", ".log", ".csv", ".tsv", ".json", ".jsonl",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env", ".xml", ".html", ".htm", ".css",
    ".scss", ".less", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".py", ".pyi", ".rb", ".php",
    ".java", ".kt", ".kts", ".swift", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".go", ".rs",
    ".sh", ".bash", ".zsh", ".fish", ".ps1", ".bat", ".cmd", ".sql", ".graphql", ".gql", ".vue",
    ".svelte", ".diff", ".patch", ".tex", ".bib", ".dockerfile", ".gitignore", ".editorconfig",
}
TEXT_MIMES = {
    "application/json", "application/xml", "application/x-yaml", "application/yaml",
    "application/javascript", "application/typescript", "application/toml", "application/sql",
    "application/x-sh", "application/x-python-code", "application/graphql",
}

_IMAGE_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"BM", "image/bmp"),
)


def format_size(size: int) -> str:
    n = int(size or 0)
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


def sanitize_filename(raw: Any) -> str:
    name = str(raw or "").replace("\\", "/").split("/")[-1]
    name = re.sub(r"[\x00-\x1f\x7f]+", "_", name).strip().strip(".").strip()
    if not name:
        name = "attachment"
    if len(name) > 160:
        stem, dot, ext = name.rpartition(".")
        if dot and len(ext) <= 12:
            name = stem[: max(1, 160 - len(ext) - 1)] + "." + ext
        else:
            name = name[:160]
    return name or "attachment"


def sniff_image_mime(data: bytes) -> str | None:
    if not data:
        return None
    for sig, mime in _IMAGE_MAGIC:
        if data.startswith(sig):
            return mime
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def image_mime_from_name(name: str) -> str | None:
    return IMAGE_EXTS.get(Path(str(name or "")).suffix.lower())


def classify(name: str, declared_mime: str | None, data: bytes) -> tuple[str, str]:
    """Return ``(mime, kind)`` with ``kind`` = ``image`` | ``file``."""
    sniffed = sniff_image_mime(data)
    by_ext = image_mime_from_name(name)
    declared = (declared_mime or "").split(";")[0].strip().lower()
    if sniffed:
        return sniffed, "image"
    if by_ext and (not declared or declared.startswith("image/") or declared == "application/octet-stream"):
        # Extension alone never promotes bytes to an image: an unsupported/corrupt/mislabeled
        # ".png" (e.g. HTML or SVG payload) stays an opaque file instead of being rendered.
        return "application/octet-stream", "file"
    mime = declared or mimetypes.guess_type(name)[0] or "application/octet-stream"
    if mime.startswith("image/"):
        # Declared image that did not sniff as a supported raster -> treat as a normal file.
        return "application/octet-stream", "file"
    return mime, "file"


def safe_ext(name: str, mime: str) -> str:
    ext = Path(str(name or "")).suffix.lower()
    if re.fullmatch(r"\.[a-z0-9]{1,10}", ext or ""):
        return ext
    for known, known_mime in IMAGE_EXTS.items():
        if known_mime == mime:
            return known
    ext = mimetypes.guess_extension(mime) or ""
    return ext if re.fullmatch(r"\.[a-z0-9]{1,10}", ext) else ".bin"


def storage_rel(task_id: str, att_id: str, name: str, mime: str) -> str:
    """Path relative to ``<home>``. Only the id and a safe extension land on disk."""
    return f"attachments/{task_id}/{att_id}{safe_ext(name, mime)}"


def public_attachment(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "mime": row["mime"],
        "size": int(row["size"]),
        "kind": row["kind"],
        "source": row.get("source") or "user",
        "created_at": row.get("created_at"),
    }


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8", "utf-16", "latin-1"):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def _cap(text: str, limit: int = MAX_TEXT_EXTRACT_CHARS) -> str:
    text = text.replace("\x00", "")
    if len(text) > limit:
        return text[:limit] + f"\n... [truncated at {limit} chars]"
    return text


def _pdf_text(data: bytes, limit: int) -> str | None:
    reader = None
    try:
        import pypdf  # type: ignore[import-not-found]
        reader = pypdf.PdfReader(io.BytesIO(data))
    except Exception:  # noqa: BLE001
        try:
            import PyPDF2  # type: ignore[import-not-found]
            reader = PyPDF2.PdfReader(io.BytesIO(data))
        except Exception:  # noqa: BLE001
            return None
    try:
        chunks: list[str] = []
        total = 0
        for page in list(reader.pages)[:60]:
            text = page.extract_text() or ""
            chunks.append(text)
            total += len(text)
            if total > limit:
                break
        return _cap("\n\n".join(chunks), limit)
    except Exception:  # noqa: BLE001
        return None


def _office_text(name: str, data: bytes, limit: int) -> str | None:
    suffix = Path(name).suffix.lower()
    members: list[str] = []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = zf.namelist()
            if suffix == ".docx":
                members = [n for n in names if n == "word/document.xml"]
            elif suffix == ".pptx":
                members = sorted(n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n))
            elif suffix == ".xlsx":
                members = sorted(n for n in names if n == "xl/sharedStrings.xml" or re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
            if not members:
                return None
            chunks: list[str] = []
            xml_budget = 20 * 1024 * 1024
            for member in members[:80]:
                info = zf.getinfo(member)
                if info.file_size > 8 * 1024 * 1024 or info.file_size > xml_budget:
                    continue  # zip-bomb guard: skip oversized XML members
                xml_budget -= info.file_size
                xml = zf.read(member).decode("utf-8", errors="replace")
                xml = re.sub(r"</(?:w:p|a:p|row|si)>", "\n", xml)
                xml = re.sub(r"<[^>]+>", " ", xml)
                text = html.unescape(xml)
                text = re.sub(r"[ \t]+", " ", text)
                text = re.sub(r"\n\s*\n+", "\n", text).strip()
                if text:
                    chunks.append(text)
            return _cap("\n\n".join(chunks), limit)
    except Exception:  # noqa: BLE001
        return None


def extract_text(name: str, mime: str, data: bytes, *, limit: int = MAX_TEXT_EXTRACT_CHARS) -> str | None:
    """Extracted readable text for a non-image attachment, or None when it is binary."""
    suffix = Path(str(name or "")).suffix.lower()
    mime = (mime or "").split(";")[0].strip().lower()
    if suffix == ".pdf" or mime == "application/pdf":
        return _pdf_text(data, limit)
    if suffix in {".docx", ".pptx", ".xlsx"}:
        return _office_text(name, data, limit)
    if mime.startswith("text/") or mime in TEXT_MIMES or suffix in TEXT_EXTS or (not suffix and not mime):
        # Read at most a bounded prefix so huge logs do not balloon memory.
        raw = data[: max(limit * 4, 2_000_000)]
        return _cap(_decode_text(raw), limit)
    return None


_ATTR_ESCAPE = {"&": "&amp;", '"': "&quot;", "<": "&lt;", ">": "&gt;"}


def escape_attr(value: str) -> str:
    return "".join(_ATTR_ESCAPE.get(ch, ch) for ch in str(value or ""))


def attachments_block(rows: list[dict[str, Any]], home: Path) -> str:
    """Stable text block appended to the stored user message for its attachments."""
    if not rows:
        return ""
    lines = ["<attachments>"]
    for row in rows:
        name = str(row.get("name") or "attachment")
        mime = str(row.get("mime") or "application/octet-stream")
        size = format_size(int(row.get("size") or 0))
        if row.get("kind") == "image":
            lines.append(f"[Image attached: {name} ({mime}, {size})]")
        elif row.get("text_content") is not None:
            lines.append(f'<file name="{escape_attr(name)}" mime="{escape_attr(mime)}" size="{int(row.get("size") or 0)}">')
            lines.append(str(row.get("text_content") or "").rstrip())
            lines.append("</file>")
        else:
            abs_path = str(Path(home) / str(row.get("path") or ""))
            lines.append(f"[File attached: {name} ({mime}, {size}) — binary content not inlined; saved at {abs_path}]")
    lines.append("</attachments>")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Local image references in assistant / tool output (screenshots etc.)
# ---------------------------------------------------------------------------

_MEDIA_LINE_RE = re.compile(r"(?im)^\s*MEDIA:\s*(.+?)\s*$")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_TOOL_IMAGE_KEYS = ("image_path", "screenshot_path", "image", "image_url")


def _clean_candidate(raw: str) -> str:
    value = str(raw or "").strip().strip("<>").strip("\"'`").rstrip(".,;:)")
    return value.strip()


def local_image_path(candidate: Any, *, workdir: str | Path | None = None) -> str | None:
    """Resolve a candidate to an existing supported image file, else None."""
    if not isinstance(candidate, str):
        return None
    raw = _clean_candidate(candidate)
    if not raw or "://" in raw or raw.startswith("data:"):
        return None
    raw = os.path.expanduser(raw)
    options: list[Path] = []
    p = Path(raw)
    if p.is_absolute():
        options.append(p)
    else:
        if workdir:
            options.append(Path(workdir) / p)
        options.append(Path.cwd() / p)
    for opt in options:
        try:
            if opt.is_file() and opt.suffix.lower() in IMAGE_EXTS:
                return str(opt.resolve())
        except OSError:
            continue
    return None


def _walk_named_images(obj: Any, out: list[str], *, workdir: str | Path | None = None, depth: int = 0) -> None:
    if depth > 6:
        return
    if isinstance(obj, dict):
        for key, value in obj.items():
            if str(key).lower() in _TOOL_IMAGE_KEYS:
                if isinstance(value, str):
                    path = local_image_path(value, workdir=workdir)
                    if path:
                        out.append(path)
                elif isinstance(value, dict):
                    nested = value.get("url") or value.get("path") or value.get("image_url")
                    if isinstance(nested, str):
                        path = local_image_path(nested, workdir=workdir)
                        if path:
                            out.append(path)
            _walk_named_images(value, out, workdir=workdir, depth=depth + 1)
    elif isinstance(obj, list):
        for item in obj[:50]:
            _walk_named_images(item, out, workdir=workdir, depth=depth + 1)


def extract_media_refs(text: str, *, tool_result: bool = False, workdir: str | Path | None = None) -> list[str]:
    """Existing local image paths referenced by assistant text or a tool result."""
    if not isinstance(text, str) or not text:
        return []
    found: list[str] = []

    def add(candidate: Any) -> None:
        path = local_image_path(candidate, workdir=workdir)
        if path and path not in found:
            found.append(path)

    for m in _MEDIA_LINE_RE.finditer(text):
        add(m.group(1))
    for m in _MD_IMAGE_RE.finditer(text):
        add(m.group(1))
    if tool_result:
        stripped = text.strip()
        try:
            parsed = json.loads(stripped) if stripped[:1] in "{[" else None
        except ValueError:
            parsed = None
        if parsed is not None:
            _walk_named_images(parsed, found, workdir=workdir)
        else:
            # JSON embedded in a tool message (e.g. prefixed warnings) or newline-delimited paths.
            for line in text.splitlines():
                raw = line.strip().lstrip("-*").strip().strip("\"'`")
                if not raw:
                    continue
                if raw.lower().startswith(("image_path:", "screenshot_path:", "image:")):
                    raw = raw.split(":", 1)[1].strip().strip("\"'`,")
                if len(raw) > 4 and (raw.startswith(("/", "~/", "./")) or re.match(r"^[A-Za-z]:[\\/]", raw)):
                    if Path(raw).suffix.lower() in IMAGE_EXTS:
                        add(raw)
    # newest-first? keep encounter order, dedupe
    return found[:MAX_GENERATED_IMAGES_PER_MESSAGE]


def decode_upload_body(body: dict[str, Any]) -> tuple[str, str, bytes]:
    """Validate an upload JSON body → ``(name, mime, bytes)``."""
    name = sanitize_filename(body.get("name"))
    raw = body.get("data")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("attachment data is required")
    cleaned = raw.strip()
    m = re.match(r"^data:([^;,]+)?;base64,(.*)$", cleaned, re.DOTALL)
    declared = body.get("mime") or ""
    if m:
        declared = declared or m.group(1) or ""
        cleaned = m.group(2)
    cleaned = re.sub(r"\s+", "", cleaned)
    if len(cleaned) > 4 * ((MAX_ATTACHMENT_BYTES + 2) // 3):
        raise ValueError(f"attachment too large (max {format_size(MAX_ATTACHMENT_BYTES)})")
    try:
        data = base64.b64decode(cleaned, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("attachment data is not valid base64") from exc
    if not data:
        raise ValueError("attachment is empty")
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise ValueError(f"attachment too large (max {format_size(MAX_ATTACHMENT_BYTES)})")
    mime, _kind = classify(name, str(declared), data)
    return name, mime, data
