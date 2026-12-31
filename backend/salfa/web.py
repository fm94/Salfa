"""Free web access: keyless web search (ddgs / SearXNG) and clean page extraction.

Search mirrors Hermes' free stack: the ``ddgs`` package (multi-engine metasearch with browser
impersonation, no API key) executed in a disposable subprocess with a hard wall-clock cap —
ddgs' native HTTP layer (primp) can block while holding the GIL, so a thread timeout could
never fire — plus an optional SearXNG instance (its JSON API) as a self-hosted free backend.
``web.search_backend = auto`` tries ddgs first and falls back to SearXNG when configured.

Extraction is Salfa's own: an httpx fetch guarded against SSRF (public IPs only unless
``web.allow_private_urls``; cloud-metadata endpoints always blocked; every redirect hop is
re-validated) followed by an HTML → readable-markdown conversion built on the stdlib
``html.parser`` (no third-party parser). Pages over the char budget are truncated head+tail
with an explicit footer.

Everything here is offline-testable: ``web_search`` accepts an injectable ``ddgs_runner``;
``web_extract`` accepts an ``httpx`` transport and a DNS ``resolver``.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import re
import socket
import sys
from html.parser import HTMLParser
from typing import Any, Callable, Iterable
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

import httpx

from .config import WebSettings
from .tls import httpx_verify
from .util import clean_child_env

# --- limits -------------------------------------------------------------------------------
MAX_EXTRACT_URLS = 5
MAX_PAGE_BYTES = 2_000_000
MAX_REDIRECTS = 5
MIN_CHAR_LIMIT = 1_000
MAX_CHAR_LIMIT = 100_000
MAX_TOTAL_CHARS = 60_000
MAX_SEARCH_LIMIT = 20
DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0 Safari/537.36"
)
BLOCKED_HOSTNAMES = {
    "metadata.google.internal",
    "metadata.goog",
    "metadata",
    "instance-data",
    "instance-data.ec2.internal",
}
# Cloud metadata addresses that stay blocked even when private URLs are allowed.
METADATA_IPS = {
    "169.254.169.254",
    "169.254.170.2",
    "169.254.169.253",
    "100.100.100.200",
    "fd00:ec2::254",
}


class WebError(Exception):
    """A user/model-facing web access failure (its message is returned as the tool error)."""


# ============================================================================================
# URL normalisation & SSRF guard
# ============================================================================================

_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")


def normalize_http_url(raw: str) -> str:
    """Return a clean http(s) URL (adds https:// to bare hosts, IDNA-encodes the host)."""
    s = str(raw or "").strip()
    if not s:
        raise WebError("empty URL")
    if not _SCHEME_RE.match(s):
        s = "https://" + s.lstrip("/")
    try:
        parts = urlsplit(s)
    except ValueError as exc:
        raise WebError(f"invalid URL: {raw}") from exc
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise WebError(f"only http(s) URLs are supported (got {scheme or 'no scheme'})")
    if parts.username is not None or parts.password is not None:
        raise WebError("URLs with embedded credentials are not allowed")
    host = parts.hostname
    if not host:
        raise WebError(f"invalid URL (no host): {raw}")
    try:
        ascii_host = host.encode("idna").decode("ascii") if any(ord(c) > 127 for c in host) else host
    except UnicodeError:
        ascii_host = host
    netloc = ascii_host.lower()
    if ":" in ascii_host and not ascii_host.startswith("["):  # bare IPv6 literal
        netloc = f"[{ascii_host}]"
    try:
        port = parts.port
    except ValueError as exc:
        raise WebError(f"invalid port in URL: {raw}") from exc
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{netloc}:{port}"
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=~-._")
    query = quote(parts.query, safe="=&%:@!$'()*+,;/?~-._")
    return urlunsplit((scheme, netloc, path, query, ""))


def _parse_ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        ip = ipaddress.ip_address(value.strip("[]"))
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _ip_is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def _resolve(host: str, port: int, resolver: Callable[[str, int], Iterable[str]] | None = None) -> list[str]:
    """DNS lookup → list of IP strings. ``resolver(host, port)`` can be injected in tests."""
    if resolver is not None:
        try:
            return [str(x) for x in resolver(host, port)]
        except WebError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise WebError(f"could not resolve host {host!r}: {exc}") from exc
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise WebError(f"could not resolve host {host!r}: {exc}") from exc
    return sorted({str(info[4][0]) for info in infos})


async def validate_public_url(
    url: str,
    *,
    allow_private: bool = False,
    resolver: Callable[[str, int], Iterable[str]] | None = None,
) -> str:
    """Normalise *url* and refuse private/internal targets (SSRF guard).

    Blocked regardless of *allow_private*: cloud metadata hostnames/IPs and non-http schemes.
    """
    norm = normalize_http_url(url)
    parts = urlsplit(norm)
    host = (parts.hostname or "").lower().rstrip(".")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if host in BLOCKED_HOSTNAMES:
        raise WebError(f"refusing to fetch {host} (cloud metadata endpoint)")
    literal = _parse_ip(host)
    if literal is not None:
        ips = [str(literal)]
    else:
        if host == "localhost" or host.endswith(".localhost"):
            if not allow_private:
                raise WebError(f"refusing to fetch a private/local address ({host}); set web.allow_private_urls to allow local pages")
            ips = ["127.0.0.1"]
        else:
            ips = await asyncio.to_thread(_resolve, host, port, resolver)
            if not ips:
                raise WebError(f"could not resolve host {host!r}")
    for raw_ip in ips:
        ip = _parse_ip(raw_ip)
        if ip is None:
            raise WebError(f"could not verify the address of {host!r}")
        if str(ip) in METADATA_IPS:
            raise WebError(f"refusing to fetch {host} (cloud metadata address {ip})")
        if not allow_private and not _ip_is_public(ip):
            raise WebError(
                f"refusing to fetch a private/internal address ({host} → {ip}); set web.allow_private_urls to allow local pages"
            )
    return norm


# ============================================================================================
# HTML → readable markdown (stdlib html.parser, small DOM, readability heuristics)
# ============================================================================================

VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
    "source", "track", "wbr",
}
SKIP_TAGS = {
    "script", "style", "noscript", "template", "svg", "canvas", "object", "embed", "iframe",
    "video", "audio", "source", "track", "nav", "footer", "aside", "form", "button", "input",
    "select", "textarea", "option", "optgroup", "dialog", "head", "title", "meta", "link",
    "base", "map", "area", "picture", "frame", "frameset",
}
MAX_HTML_DEPTH = 200  # bounds tree/recursion depth on maliciously nested pages
BLOCK_TAGS = {
    "address", "article", "aside", "blockquote", "body", "caption", "center", "dd", "details",
    "dialog", "dir", "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form",
    "h1", "h2", "h3", "h4", "h5", "h6", "header", "hgroup", "hr", "html", "legend", "li", "main",
    "menu", "nav", "ol", "p", "pre", "section", "summary", "table", "tbody", "td", "tfoot",
    "th", "thead", "tr", "ul",
}


class _Node:
    __slots__ = ("tag", "attrs", "children")

    def __init__(self, tag: str, attrs: dict[str, str], children: list[Any] | None = None):
        self.tag = tag
        self.attrs = attrs
        self.children: list[Any] = children if children is not None else []


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("#document", {})

    def _push(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if not self.stack or len(self.stack) > MAX_HTML_DEPTH:
            return
        node = _Node(tag, {str(k).lower(): ("" if v is None else str(v)) for k, v in attrs})
        self.stack[-1].children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def feed_html(self, html: str) -> _Node:
        self.stack: list[_Node] = [self.root]
        self.feed(html)
        self.close()
        return self.root

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        self._push(tag.lower(), attrs or [])

    def handle_startendtag(self, tag: str, attrs: Any) -> None:
        tag = tag.lower()
        if self.stack:
            node = _Node(tag, {str(k).lower(): ("" if v is None else str(v)) for k, v in (attrs or [])})
            self.stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data: str) -> None:
        if data and self.stack:
            self.stack[-1].children.append(data)


def _iter_nodes(root: _Node) -> Iterable[_Node]:
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        for child in reversed(node.children):
            if isinstance(child, _Node):
                stack.append(child)


def _ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "")


def _raw_text(node: Any) -> str:
    if isinstance(node, str):
        return node
    if node.tag in ("script", "style"):
        return ""
    return "".join(_raw_text(c) for c in node.children)


def _is_hidden(node: _Node) -> bool:
    a = node.attrs
    if "hidden" in a:
        return True
    if (a.get("aria-hidden") or "").strip().lower() == "true":
        return True
    style = (a.get("style") or "").replace(" ", "").lower()
    return "display:none" in style or "visibility:hidden" in style


def _abs_url(href: str, base: str | None) -> str:
    href = (href or "").strip()
    if not href or href.startswith("#"):
        return ""
    low = href.lower()
    if low.startswith(("javascript:", "data:", "mailto:", "tel:", "blob:")):
        return ""
    if href.startswith("//"):
        return "https:" + href
    try:
        absu = urljoin(base, href) if base else href
        parts = urlsplit(absu)
        if parts.scheme not in ("http", "https"):
            return ""
        if parts.username is not None or parts.password is not None:
            return ""
        return absu
    except ValueError:
        return ""


def _inline_children(node: _Node, base: str | None) -> str:
    return "".join(_inline(c, base) for c in node.children)


def _inline(node: Any, base: str | None) -> str:
    if isinstance(node, str):
        return re.sub(r"\s+", " ", node)
    if node.tag in SKIP_TAGS or _is_hidden(node):
        return ""
    tag = node.tag
    if tag == "br":
        return "\n"
    if tag == "img":
        alt = _ws(node.attrs.get("alt") or "").strip()
        src = _abs_url(node.attrs.get("src") or node.attrs.get("data-src") or "", base)
        return f"![{alt}]({src})" if src else ""
    if tag == "code":
        text = _ws(_raw_text(node)).strip()
        if not text:
            return ""
        return f"``{text}``" if "`" in text else f"`{text}`"
    inner = _inline_children(node, base)
    if tag in ("strong", "b"):
        stripped = inner.strip()
        return f"**{stripped}**" if stripped else inner
    if tag in ("em", "i"):
        stripped = inner.strip()
        return f"*{stripped}*" if stripped else inner
    if tag in ("del", "s", "strike"):
        stripped = inner.strip()
        return f"~~{stripped}~~" if stripped else inner
    if tag == "a":
        text = inner.strip()
        href = _abs_url(node.attrs.get("href") or "", base)
        if not href:
            return inner
        if not text:
            return f"<{href}>"
        return f"[{text}]({href})"
    if tag in BLOCK_TAGS and inner:
        return f" {inner.strip()} "
    return inner


def _collapse_paragraph(text: str) -> str:
    lines = [re.sub(r"[ \t]+", " ", part).strip() for part in (text or "").split("\n")]
    return "\n".join(line for line in lines if line)


def _list_lines(node: _Node, base: str | None, *, ordered: bool) -> list[str]:
    lines: list[str] = []
    idx = 0

    def flush_inline(buf: list[str], prefix: str, has_text: bool) -> bool:
        text = _collapse_paragraph("".join(buf)).strip()
        buf.clear()
        if not text:
            return has_text
        lines.append(((prefix + text) if not has_text else ("  " + text)).rstrip())
        return True

    for ch in node.children:
        if isinstance(ch, str) or _is_hidden(ch):
            continue
        if ch.tag in ("ul", "ol"):
            for line in _list_lines(ch, base, ordered=(ch.tag == "ol")):
                lines.append(("  " + line).rstrip() if line.strip() else "")
            continue
        if ch.tag != "li":
            continue
        idx += 1
        prefix = f"{idx}. " if ordered else "- "
        inline_buf: list[str] = []
        has_text = False
        for c in ch.children:
            if isinstance(c, str):
                inline_buf.append(re.sub(r"\s+", " ", c))
            elif c.tag in ("ul", "ol"):
                has_text = flush_inline(inline_buf, prefix, has_text)
                for line in _list_lines(c, base, ordered=(c.tag == "ol")):
                    lines.append(("  " + line).rstrip() if line.strip() else "")
            elif c.tag in BLOCK_TAGS:
                has_text = flush_inline(inline_buf, prefix, has_text)
                tmp: list[str] = []
                _block(c, tmp, base)
                for blk in tmp:
                    for line in blk.split("\n"):
                        lines.append(("  " + line).rstrip() if line.strip() else "")
            else:
                inline_buf.append(_inline(c, base))
        flush_inline(inline_buf, prefix, has_text)
    return lines


def _table_md(table: _Node, base: str | None) -> str:
    rows: list[_Node] = []

    def collect(node: _Node) -> None:
        for ch in node.children:
            if not isinstance(ch, _Node) or _is_hidden(ch):
                continue
            if ch.tag == "tr":
                rows.append(ch)
            elif ch.tag in ("thead", "tbody", "tfoot"):
                collect(ch)

    collect(table)
    lines: list[str] = []
    for ri, tr in enumerate(rows):
        cells: list[str] = []
        has_th = False
        for cell in tr.children:
            if not isinstance(cell, _Node) or cell.tag not in ("td", "th") or _is_hidden(cell):
                continue
            if cell.tag == "th":
                has_th = True
            txt = _ws(_inline_children(cell, base)).strip().replace("|", "\\|")
            cells.append(txt)
        if not cells:
            continue
        lines.append("| " + " | ".join(cells) + " |")
        if ri == 0 and has_th:
            lines.append("| " + " | ".join("---" for _ in cells) + " |")
    return "\n".join(lines)


def _blocks(node: _Node, out: list[str], base: str | None) -> None:
    buf: list[str] = []

    def flush() -> None:
        if not buf:
            return
        text = _collapse_paragraph("".join(buf))
        buf.clear()
        if text:
            out.append(text)

    for child in node.children:
        if isinstance(child, str):
            buf.append(re.sub(r"\s+", " ", child))
            continue
        if child.tag in SKIP_TAGS or _is_hidden(child):
            continue
        if child.tag == "br":
            buf.append(" ")
            continue
        if child.tag in BLOCK_TAGS:
            flush()
            _block(child, out, base)
        else:
            piece = _inline(child, base)
            if piece:
                buf.append(piece)
    flush()


def _block(node: _Node, out: list[str], base: str | None) -> None:
    tag = node.tag
    if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
        text = _collapse_paragraph(_inline_children(node, base)).strip()
        if text:
            out.append("#" * int(tag[1]) + " " + text.replace("\n", " "))
        return
    if tag == "p":
        text = _collapse_paragraph(_inline_children(node, base)).strip()
        if text:
            out.append(text)
        return
    if tag == "pre":
        raw = _raw_text(node).strip("\n")
        if raw.strip():
            lang = ""
            for ch in node.children:
                if isinstance(ch, _Node) and ch.tag == "code":
                    for cls in (ch.attrs.get("class") or "").split():
                        if cls.startswith(("language-", "lang-")):
                            lang = re.sub(r"[^A-Za-z0-9+#._-]", "", cls.split("-", 1)[1])[:20]
                            break
                    break
            out.append("```" + lang + "\n" + raw.rstrip() + "\n```")
        return
    if tag == "blockquote":
        inner: list[str] = []
        _blocks(node, inner, base)
        if inner:
            text = "\n\n".join(b for b in inner if b.strip())
            out.append("\n".join(("> " + line).rstrip() if line else ">" for line in text.split("\n")))
        return
    if tag in ("ul", "ol"):
        lines = _list_lines(node, base, ordered=(tag == "ol"))
        if lines:
            out.append("\n".join(lines))
        return
    if tag == "li":
        lines = _list_lines(node, base, ordered=False)
        if lines:
            out.append("\n".join(lines))
        return
    if tag == "table":
        md = _table_md(node, base)
        if md:
            out.append(md)
        return
    if tag == "hr":
        out.append("---")
        return
    if tag == "dl":
        lines = []
        for ch in node.children:
            if isinstance(ch, _Node) and ch.tag in ("dt", "dd") and not _is_hidden(ch):
                t = _collapse_paragraph(_inline_children(ch, base)).strip()
                if t:
                    lines.append(f"**{t}**" if ch.tag == "dt" else f"- {t}")
        if lines:
            out.append("\n".join(lines))
        return
    if tag == "summary":
        t = _collapse_paragraph(_inline_children(node, base)).strip()
        if t:
            out.append(f"**{t}**")
        return
    _blocks(node, out, base)


def html_to_markdown(html: str, base_url: str | None = None) -> tuple[str, str]:
    """Convert an HTML document to (title, readable markdown)."""
    root = _TreeBuilder().feed_html(html or "")
    title = ""
    body: _Node | None = None
    for node in _iter_nodes(root):
        if node.tag == "title" and not title:
            title = _ws(_raw_text(node)).strip()
        elif node.tag == "body" and body is None:
            body = node
    container: _Node = body or root
    # readability: prefer a substantial <article>, <main> or [role=main], else <body>
    for is_candidate in (
        lambda n: n.tag == "article",
        lambda n: n.tag == "main" or (n.attrs.get("role") or "").strip().lower() == "main",
    ):
        candidate = None
        for node in _iter_nodes(container):
            if is_candidate(node) and not _is_hidden(node) and len(_ws(_raw_text(node))) >= 200:
                candidate = node
                break
        if candidate is not None:
            container = candidate
            break
    out: list[str] = []
    _blocks(container, out, base_url)
    md = "\n\n".join(b.strip("\n") for b in out if b and b.strip())
    md = re.sub(r"\n{3,}", "\n\n", md)
    md = "\n".join(line.rstrip() for line in md.split("\n")).strip()
    if not title:
        for node in _iter_nodes(container):
            if node.tag == "h1":
                title = _ws(_raw_text(node)).strip()
                break
    return title[:300], md


# ============================================================================================
# Truncation
# ============================================================================================

def head_tail(text: str, limit: int) -> tuple[str, int, bool]:
    """Head+tail truncate *text* to ~*limit* chars; returns (shown, total_chars, truncated)."""
    total = len(text)
    if total <= limit:
        return text, total, False
    footer_reserve = 180
    budget = max(200, limit - footer_reserve)
    head = int(budget * 0.7)
    tail = budget - head
    shown = (
        text[:head].rstrip()
        + "\n…\n"
        + text[-tail:].lstrip()
        + f"\n\n…[truncated: showing {head}+{tail} of {total} chars — call web_extract with a larger char_limit (max {MAX_CHAR_LIMIT}) for more]"
    )
    return shown, total, True


# ============================================================================================
# Page extraction
# ============================================================================================

_CT_CHARSET_RE = re.compile(r"charset\s*=\s*\"?([A-Za-z0-9._-]+)", re.I)
_META_CHARSET_RE = re.compile(rb"<meta[^>]+charset\s*=\s*[\"']?([A-Za-z0-9._-]+)", re.I)


def _charset_from(content_type: str, raw: bytes) -> str:
    m = _CT_CHARSET_RE.search(content_type or "")
    if m:
        return m.group(1)
    m2 = _META_CHARSET_RE.search(raw[:4096])
    if m2:
        return m2.group(1).decode("ascii", "ignore")
    return "utf-8"


def _is_texty(ctype: str) -> bool:
    c = (ctype or "").lower()
    return (
        c.startswith("text/")
        or c in ("application/json", "application/xml", "application/xhtml+xml", "application/javascript")
        or c.endswith("+xml")
        or c.endswith("+json")
    )


def _looks_like_html(text: str) -> bool:
    head = text[:1024].lstrip().lower()
    return head.startswith(("<!doctype html", "<html", "<head", "<body")) or "<html" in head


def _response_peer_ip(resp: httpx.Response) -> str | None:
    """Address the client actually connected to (httpcore network_stream extension)."""
    stream = (getattr(resp, "extensions", None) or {}).get("network_stream")
    getter = getattr(stream, "get_extra_info", None)
    if getter is None:
        return None
    try:
        addr = getter("server_addr") or getter("peername")
    except Exception:  # noqa: BLE001 - transport without socket info
        return None
    if isinstance(addr, (tuple, list)) and addr:
        addr = addr[0]
    return str(addr) if addr else None


def _check_connected_peer(resp: httpx.Response, *, allow_private: bool) -> str | None:
    """Re-check the connected peer after DNS resolution (DNS-rebinding defence)."""
    raw = _response_peer_ip(resp)
    if not raw:
        return None
    ip = _parse_ip(raw)
    if ip is None:
        return f"refusing response from unverified address {raw!r}"
    if str(ip) in METADATA_IPS:
        return f"refusing response from cloud metadata address {ip}"
    if not allow_private and not _ip_is_public(ip):
        return f"refusing response from private/internal address ({ip}) — possible DNS rebinding"
    return None


async def extract_url(
    url: str,
    *,
    cfg: WebSettings,
    char_limit: int,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Callable[[str, int], Iterable[str]] | None = None,
) -> dict[str, Any]:
    """Fetch one URL and return a result entry (never raises for per-URL failures)."""
    raw_in = str(url or "").strip()
    try:
        current = await validate_public_url(raw_in, allow_private=cfg.allow_private_urls, resolver=resolver)
    except WebError as exc:
        return {"url": raw_in, "error": str(exc)}
    timeout = float(max(3, min(int(cfg.timeout_s or 20), 120)))
    headers = {
        "User-Agent": DEFAULT_UA,
        "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,application/json;q=0.8,*/*;q=0.5",
        "Accept-Language": "en-US,en;q=0.9",
    }
    status = 0
    content_type = ""
    raw = b""
    clipped = False
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout), follow_redirects=False, transport=transport, headers=headers, verify=httpx_verify()
        ) as client:
            for hop in range(MAX_REDIRECTS + 1):
                async with client.stream("GET", current) as resp:
                    peer_error = _check_connected_peer(resp, allow_private=cfg.allow_private_urls)
                    if peer_error:
                        return {"url": current, "error": peer_error}
                    status = resp.status_code
                    if status in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("location")
                        if not loc:
                            return {"url": current, "status": status, "error": "redirect without a Location header"}
                        if hop >= MAX_REDIRECTS:
                            return {"url": current, "error": f"too many redirects (more than {MAX_REDIRECTS})"}
                        nxt = urljoin(current, loc)
                        try:
                            current = await validate_public_url(nxt, allow_private=cfg.allow_private_urls, resolver=resolver)
                        except WebError as exc:
                            return {"url": raw_in, "error": f"redirect blocked: {exc}"}
                        continue
                    if status >= 400:
                        return {"url": current, "status": status, "error": f"HTTP {status} from {urlsplit(current).netloc}"}
                    ctype_header = resp.headers.get("content-type") or ""
                    content_type = ctype_header.split(";")[0].strip().lower()
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in resp.aiter_bytes():
                        if not chunk:
                            continue
                        room = MAX_PAGE_BYTES - total
                        if len(chunk) > room:
                            chunks.append(chunk[:room])
                            total += room
                            clipped = True
                            break
                        chunks.append(chunk)
                        total += len(chunk)
                    raw = b"".join(chunks)
                    charset = _charset_from(ctype_header, raw)
                    break
    except httpx.TimeoutException:
        return {"url": current, "error": f"request timed out after {int(timeout)}s"}
    except httpx.HTTPError as exc:
        return {"url": current, "error": f"request failed: {type(exc).__name__}: {str(exc)[:200]}"}
    except WebError as exc:
        return {"url": raw_in, "error": str(exc)}

    try:
        text = raw.decode(charset, errors="replace")
    except LookupError:
        text = raw.decode("utf-8", errors="replace")

    title = ""
    if content_type == "application/pdf" or raw[:5] == b"%PDF-":
        return {
            "url": current,
            "status": status,
            "error": "PDF documents are not supported by web_extract — download the file with the shell tool (curl -L -o file.pdf URL) and convert it locally",
        }
    if content_type in ("text/html", "application/xhtml+xml") or (not content_type and _looks_like_html(text)):
        title, content = html_to_markdown(text, base_url=current)
    elif _is_texty(content_type) or not content_type:
        content = text
    else:
        return {"url": current, "status": status, "error": f"unsupported content type: {content_type}"}

    full = (content or "").strip()
    if not full:
        return {"url": current, "status": status, "error": "no readable text found on the page"}
    if clipped:
        full += f"\n\n…[download clipped at {MAX_PAGE_BYTES // 1_000_000} MB]"
    shown, total_chars, truncated = head_tail(full, char_limit)
    entry: dict[str, Any] = {
        "url": current,
        "title": title,
        "content": shown,
        "chars": total_chars,
        "truncated": truncated,
    }
    if status and status != 200:
        entry["status"] = status
    return entry


def _clamp_chars(value: Any, default: int) -> int:
    try:
        n = int(value) if value is not None else int(default)
    except (TypeError, ValueError):
        n = int(default)
    return max(MIN_CHAR_LIMIT, min(MAX_CHAR_LIMIT, n))


async def web_extract(
    urls: Any,
    *,
    cfg: WebSettings,
    char_limit: Any = None,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Callable[[str, int], Iterable[str]] | None = None,
) -> dict[str, Any]:
    """Extract clean content for up to MAX_EXTRACT_URLS URLs → ``{"results": [...]}``."""
    items = [urls] if isinstance(urls, str) else list(urls or [])
    wanted: list[str] = []
    for u in items:
        s = str(u or "").strip() if not isinstance(u, (int, float)) else ""
        if s and s not in wanted:
            wanted.append(s)
    if not wanted:
        raise WebError("web_extract requires a non-empty `urls` list")
    dropped = len(wanted) - MAX_EXTRACT_URLS
    wanted = wanted[:MAX_EXTRACT_URLS]
    budget = _clamp_chars(char_limit, cfg.extract_max_chars)
    results: list[dict[str, Any]] = []
    used = 0
    for u in wanted:
        remaining = MAX_TOTAL_CHARS - used
        if remaining < 300:
            results.append({"url": u, "error": "output budget reached — extract fewer URLs or smaller pages"})
            continue
        per_page = min(budget, remaining)
        entry = await extract_url(u, cfg=cfg, char_limit=per_page, transport=transport, resolver=resolver)
        used += len(str(entry.get("content") or ""))
        results.append(entry)
    out: dict[str, Any] = {"results": results}
    if dropped > 0:
        out["dropped"] = dropped
    return out


# ============================================================================================
# Search
# ============================================================================================

def _squash(text: Any, limit: int) -> str:
    return _ws(str(text or "")).strip()[:limit]


def _clean_results(raw: Iterable[Any], limit: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or item.get("href") or item.get("link") or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            continue
        if url in seen:
            continue
        title = _squash(item.get("title"), 300)
        desc = _squash(item.get("description") or item.get("body") or item.get("snippet") or item.get("content"), 600)
        if not title and not desc:
            continue
        seen.add(url)
        out.append({"position": len(out) + 1, "title": title or url, "url": url[:2048], "description": desc})
        if len(out) >= limit:
            break
    return out


def _ddgs_available() -> bool:
    try:
        import importlib.util

        return importlib.util.find_spec("ddgs") is not None
    except Exception:  # noqa: BLE001
        return False


def _parse_worker_output(stdout: bytes) -> dict[str, Any]:
    text = (stdout or b"").decode("utf-8", errors="replace").strip()
    if not text:
        return {"ok": False, "error": "the search worker exited without output"}
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and "ok" in data:
            return data
    return {"ok": False, "error": f"the search worker returned unexpected output: {text[-200:]!r}"}


async def _run_ddgs_subprocess(query: str, limit: int, cfg: WebSettings) -> list[dict[str, Any]]:
    """Run the ddgs search in a disposable child process with a hard wall-clock cap."""
    if not _ddgs_available():
        raise WebError("the ddgs package is not installed — run `pip install ddgs` (or configure a SearXNG instance in Settings → Web access)")
    timeout_s = float(max(8, int(cfg.timeout_s or 20) + 10))
    req = {
        "query": query,
        "limit": limit,
        "backend": cfg.search_engines or "auto",
        "region": cfg.region or "us-en",
        "safesearch": cfg.safesearch or "moderate",
        "timeout": min(12, max(5, int(cfg.timeout_s or 20) - 2)),
    }
    env = clean_child_env()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(__import__("subprocess"), "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    # A PyInstaller binary has no `-m module` mode — it re-enters itself through the hidden
    # `web-worker` CLI subcommand instead.
    worker_argv = [sys.executable, "web-worker"] if getattr(sys, "frozen", False) else [sys.executable, "-m", "salfa.web_worker"]
    try:
        proc = await asyncio.create_subprocess_exec(
            *worker_argv,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            env=env, **kwargs,
        )
    except OSError as exc:
        raise WebError(f"could not start the web search worker: {exc}") from exc
    try:
        try:
            out, _ = await asyncio.wait_for(proc.communicate(json.dumps(req).encode("utf-8")), timeout=timeout_s)
        except asyncio.TimeoutError:
            _kill_proc(proc)
            raise WebError(f"web search timed out after {int(timeout_s)}s — the search engines may be slow or rate-limiting; try again later") from None
    finally:
        if proc.returncode is None:
            _kill_proc(proc)
    envelope = _parse_worker_output(out or b"")
    if not envelope.get("ok"):
        raise WebError(str(envelope.get("error") or "web search failed")[:400])
    raw = envelope.get("results")
    if not isinstance(raw, list):
        raise WebError("the search worker returned an invalid result list")
    return raw


def _kill_proc(proc: Any) -> None:
    try:
        if os.name != "nt":
            import signal

            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                proc.kill()
        else:
            proc.kill()
    except ProcessLookupError:
        pass


async def _searxng_search(
    base_url: str, query: str, limit: int, cfg: WebSettings, *, transport: httpx.AsyncBaseTransport | None = None
) -> list[dict[str, Any]]:
    base = base_url.rstrip("/")
    timeout = float(max(3, min(int(cfg.timeout_s or 20), 120)))
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout), transport=transport, verify=httpx_verify()) as client:
            resp = await client.get(
                f"{base}/search",
                params={"q": query, "format": "json", "pageno": 1},
                headers={"Accept": "application/json", "User-Agent": DEFAULT_UA},
            )
    except httpx.TimeoutException as exc:
        raise WebError(f"SearXNG at {base} timed out after {int(timeout)}s") from exc
    except httpx.HTTPError as exc:
        raise WebError(f"SearXNG request failed ({base}): {type(exc).__name__}: {str(exc)[:160]}") from exc
    if resp.status_code == 403:
        raise WebError(
            "SearXNG refused the request (HTTP 403) — enable the JSON output format on the instance "
            "(settings.yml: search.formats: [html, json]) and allow requests from this host"
        )
    if resp.status_code >= 400:
        raise WebError(f"SearXNG returned HTTP {resp.status_code} for {base}/search")
    try:
        data = resp.json()
    except ValueError as exc:
        raise WebError("SearXNG did not return JSON — enable format: json in its settings.yml") from exc
    rows = data.get("results") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return []
    try:
        rows = sorted(rows, key=lambda r: float(r.get("score") or 0), reverse=True)
    except (TypeError, ValueError, AttributeError):
        pass
    return [r for r in rows[: max(limit * 2, limit)] if isinstance(r, dict)]


async def web_search(
    query: str,
    *,
    limit: Any = None,
    cfg: WebSettings,
    transport: httpx.AsyncBaseTransport | None = None,
    ddgs_runner: Callable[[str, int, WebSettings], Any] | None = None,
) -> dict[str, Any]:
    """Free web search. Returns ``{"backend": ..., "engine": ..., "results": [{position,title,url,description}]}``."""
    q = _squash(query, 500)
    if not q:
        raise WebError("web_search needs a non-empty `query` string")
    try:
        n = int(limit) if limit is not None else int(cfg.max_results or 8)
    except (TypeError, ValueError):
        n = int(cfg.max_results or 8)
    n = max(1, min(MAX_SEARCH_LIMIT, n))
    mode = (cfg.search_backend or "auto").lower()
    errors: list[str] = []

    if mode in ("auto", "ddgs"):
        try:
            if ddgs_runner is not None:
                raw = await ddgs_runner(q, n, cfg)
            else:
                raw = await _run_ddgs_subprocess(q, n, cfg)
            results = _clean_results(raw or [], n)
            if results:
                backend_name = "ddgs"
                return {"backend": backend_name, "engine": cfg.search_engines or "auto", "results": results}
            errors.append("ddgs returned no results")
        except WebError as exc:
            errors.append(str(exc))
        except Exception as exc:  # noqa: BLE001 - a broken runner must not crash the tool
            errors.append(f"ddgs search failed: {type(exc).__name__}: {str(exc)[:200]}")
        if mode == "ddgs":
            raise WebError("Web search failed — " + "; ".join(errors))

    if mode in ("auto", "searxng"):
        url = (cfg.searxng_url or "").strip()
        if url:
            try:
                raw = await _searxng_search(url, q, n, cfg, transport=transport)
                results = _clean_results(raw, n)
                if results:
                    return {"backend": "searxng", "engine": url, "results": results}
                errors.append("SearXNG returned no results")
            except WebError as exc:
                errors.append(str(exc))
        else:
            errors.append("no SearXNG instance is configured (web.searxng_url)")
        if mode == "searxng":
            raise WebError("Web search failed — " + "; ".join(errors))

    raise WebError("Web search failed — " + "; ".join(errors))


__all__ = [
    "WebError",
    "web_search",
    "web_extract",
    "extract_url",
    "html_to_markdown",
    "head_tail",
    "normalize_http_url",
    "validate_public_url",
]
