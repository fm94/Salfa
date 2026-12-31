"""Free web access: URL safety, HTML extraction, search backends, tool wiring, prompt gating."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from conftest import mock_runtime
from salfa.agent.context import task_tools
from salfa.agent.prompt import build_system_prompt, build_epoch_payload
from salfa.approval import needs_approval
from salfa.config import SettingsManager, WebSettings
from salfa.paths import Paths
from salfa.tools.executor import execute_builtin
from salfa.tools.schemas import BUILTIN_TOOLS, READ_ONLY_TOOLS, SAFE_TOOLS, tools_for_task
from salfa.web import (
    WebError,
    _check_connected_peer,
    _clean_results,
    _parse_worker_output,
    extract_url,
    head_tail,
    html_to_markdown,
    normalize_http_url,
    validate_public_url,
    web_extract,
    web_search,
)

PUBLIC = {"93.184.216.34", "93.184.216.35"}


def public_resolver(host: str, port: int) -> list[str]:
    return sorted(PUBLIC)


def cfg(**kw: Any) -> WebSettings:
    # build through Pydantic so defaults/validation apply
    return WebSettings(**kw)


# ============================================================================
# URL safety
# ============================================================================


def test_normalize_http_url():
    assert normalize_http_url("example.com") == "https://example.com/"
    assert normalize_http_url("https://Example.COM/a b?q=1#frag") == "https://example.com/a%20b?q=1"
    assert normalize_http_url("http://example.com:8080/x") == "http://example.com:8080/x"
    assert normalize_http_url("https://example.com:443/x") == "https://example.com/x"
    for bad in ("ftp://example.com/file", "file:///etc/passwd", "javascript:alert(1)", "", "https://"):
        with pytest.raises(WebError):
            normalize_http_url(bad)
    with pytest.raises(WebError, match="credentials"):
        normalize_http_url("https://user:pass@example.com/")


@pytest.mark.asyncio
async def test_validate_public_url_blocks_private_and_metadata():
    assert await validate_public_url("https://example.com/page", resolver=public_resolver) == "https://example.com/page"
    # literal private IPs are refused without DNS
    for bad in ("http://127.0.0.1/", "http://10.0.0.5/admin", "http://192.168.1.1/", "http://[::1]/", "http://0.0.0.0/", "http://[::ffff:127.0.0.1]/"):
        with pytest.raises(WebError, match="private/internal|refusing"):
            await validate_public_url(bad, resolver=public_resolver)
    # hostnames resolving to private ranges
    with pytest.raises(WebError, match="private/internal"):
        await validate_public_url("https://intranet.local/", resolver=lambda h, p: ["10.1.2.3"])
    # metadata endpoint is blocked even with allow_private
    with pytest.raises(WebError, match="metadata"):
        await validate_public_url("http://169.254.169.254/latest/meta-data/", allow_private=True, resolver=public_resolver)
    with pytest.raises(WebError, match="metadata"):
        await validate_public_url("http://metadata.google.internal/", allow_private=True, resolver=public_resolver)
    # localhost blocked by default, allowed with allow_private (still not DNS-resolved)
    with pytest.raises(WebError, match="private/local"):
        await validate_public_url("http://localhost:8000/docs", resolver=public_resolver)
    assert await validate_public_url("http://localhost:8000/docs", allow_private=True, resolver=public_resolver) == "http://localhost:8000/docs"
    # unresolvable host
    with pytest.raises(WebError, match="could not resolve"):
        await validate_public_url("https://nope.invalid/", resolver=lambda h, p: [])


# ============================================================================
# HTML → markdown
# ============================================================================


HTML_FIXTURE = """<!doctype html>
<html><head><title>Example Docs &amp; Guide</title>
<style>.x{color:red}</style><script>var secret = "no";</script></head>
<body>
<nav><a href="/home">Home</a> <a href="/docs">Docs</a></nav>
<article>
  <h1>Async Guide</h1>
  <p>Welcome to the <strong>async</strong> guide — read <a href="/start">getting started</a> first.
  Also see <a href="#local">this section</a> and <a href="javascript:void(0)">dead link</a>.</p>
  <h2>Steps</h2>
  <ol>
    <li>Install the <code>salfa</code> package</li>
    <li>Run the <em>server</em>
      <ul><li>nested <b>item</b></li><li>second</li></ul>
    </li>
  </ol>
  <pre><code class="language-python">def hello():
    return "world"
</code></pre>
  <blockquote><p>Quotes matter.</p></blockquote>
  <table><thead><tr><th>Name</th><th>Value</th></tr></thead>
  <tbody><tr><td>a</td><td>1</td></tr><tr><td>b</td><td>2</td></tr></tbody></table>
  <p>Picture: <img src="/img/pic.png" alt="A picture"> and a <a href="https://other.example/x">full link</a>.</p>
  <div hidden>secret hidden text</div>
  <p style="display: none">also hidden</p>
  <hr>
  <footer>footer junk</footer>
</article>
<footer>site footer</footer>
</body></html>"""

SHORT_ARTICLE_HTML = """<html><head><title>Tiny</title></head><body>
<article><p>tiny</p></article>
<main><p>This main content is definitely long enough to be preferred over the body fallback when the article is short. Extra words here make it exceed two hundred characters for the readability heuristic to pick it. Done.</p></main>
</body></html>"""


def test_html_to_markdown_structure():
    title, md = html_to_markdown(HTML_FIXTURE, base_url="https://example.com/docs/guide")
    assert title == "Example Docs & Guide"
    # script/style/nav/footer/hidden content dropped
    for junk in ("var secret", "color:red", "Home", "site footer", "footer junk", "secret hidden", "also hidden"):
        assert junk not in md
    assert "# Async Guide" in md
    assert "**async**" in md
    assert "[getting started](https://example.com/start)" in md
    # in-page anchor and javascript links degrade to plain text
    assert "this section" in md and "#local" not in md
    assert "dead link" in md and "javascript" not in md
    assert "## Steps" in md
    assert "1. Install the `salfa` package" in md
    assert "2. Run the *server*" in md
    assert "  - nested **item**" in md and "  - second" in md
    assert "```python\ndef hello():\n    return \"world\"\n```" in md
    assert "> Quotes matter." in md
    assert "| Name | Value |" in md and "| --- | --- |" in md and "| a | 1 |" in md
    assert "![A picture](https://example.com/img/pic.png)" in md
    assert "[full link](https://other.example/x)" in md
    assert "\n\n---" in md  # the <hr> rule survives, trailing footer junk does not
    # no leftover tags
    assert "<p>" not in md and "<strong>" not in md


def test_html_to_markdown_prefers_substantial_article_or_main():
    title, md = html_to_markdown(SHORT_ARTICLE_HTML, base_url=None)
    assert title == "Tiny"
    assert "This main content" in md
    assert "tiny" not in md


@pytest.mark.asyncio
async def test_extract_html_page_with_mock_transport():
    page = b"""<html><head><title>Page</title></head><body><main>
    <h1>Hello</h1><p>Body text of the page with enough words.</p></main></body></html>"""

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://example.com/page"
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=page)

    entry = await extract_url("example.com/page", cfg=cfg(), char_limit=5000, transport=httpx.MockTransport(handler), resolver=public_resolver)
    assert entry["url"] == "https://example.com/page"
    assert entry["title"] == "Page"
    assert "# Hello" in entry["content"] and "Body text of the page" in entry["content"]
    assert entry["truncated"] is False and entry["chars"] == len(entry["content"].rstrip())


@pytest.mark.asyncio
async def test_extract_follows_public_redirects_and_blocks_private_ones():
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://example.com/start":
            return httpx.Response(301, headers={"location": "https://example.com/final"})
        return httpx.Response(200, headers={"content-type": "text/plain"}, content=b"final text body")

    tr = httpx.MockTransport(handler)
    entry = await extract_url("https://example.com/start", cfg=cfg(), char_limit=5000, transport=tr, resolver=public_resolver)
    assert entry["url"] == "https://example.com/final" and "final text body" in entry["content"]

    def redirect_private(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://10.0.0.7/internal"})

    entry = await extract_url("https://example.com/start", cfg=cfg(), char_limit=5000, transport=httpx.MockTransport(redirect_private), resolver=public_resolver)
    assert "error" in entry and "redirect blocked" in entry["error"]

    # redirect to a hostname that resolves privately
    def redirect_host(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://intranet.example/secret"})

    entry = await extract_url(
        "https://example.com/start", cfg=cfg(), char_limit=5000, transport=httpx.MockTransport(redirect_host),
        resolver=lambda h, p: ["10.0.0.9"] if h == "intranet.example" else sorted(PUBLIC),
    )
    assert "error" in entry and "redirect blocked" in entry["error"]


@pytest.mark.asyncio
async def test_extract_errors_types_and_truncation():
    big = ("word " * 4000).encode()

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/json":
            return httpx.Response(200, headers={"content-type": "application/json"}, content=b'{"ok": true, "n": 3}')
        if path == "/pdf":
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF-1.7 fake")
        if path == "/missing":
            return httpx.Response(404, headers={"content-type": "text/html"}, content=b"nope")
        if path == "/image":
            return httpx.Response(200, headers={"content-type": "image/png"}, content=b"\x89PNG\r\n")
        if path == "/big":
            return httpx.Response(200, headers={"content-type": "text/plain"}, content=big)
        return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html><body><p>only whitespace</p></body></html>")

    tr = httpx.MockTransport(handler)
    c = cfg()

    entry = await extract_url("https://example.com/json", cfg=c, char_limit=5000, transport=tr, resolver=public_resolver)
    assert json.loads(entry["content"]) == {"ok": True, "n": 3}

    entry = await extract_url("https://example.com/pdf", cfg=c, char_limit=5000, transport=tr, resolver=public_resolver)
    assert "PDF" in entry["error"]

    entry = await extract_url("https://example.com/missing", cfg=c, char_limit=5000, transport=tr, resolver=public_resolver)
    assert entry["status"] == 404 and "HTTP 404" in entry["error"]

    entry = await extract_url("https://example.com/image", cfg=c, char_limit=5000, transport=tr, resolver=public_resolver)
    assert "unsupported content type" in entry["error"]

    entry = await extract_url("https://example.com/big", cfg=c, char_limit=2000, transport=tr, resolver=public_resolver)
    assert entry["truncated"] is True and len(entry["content"]) < 2600 and entry["chars"] == len(big.decode().strip())

    entry = await extract_url("http://127.0.0.1/secret", cfg=c, char_limit=5000, transport=tr, resolver=public_resolver)
    assert "error" in entry and "private/internal" in entry["error"]


@pytest.mark.asyncio
async def test_web_extract_limits_urls_and_total_budget():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/plain"}, content=("x" * 3000).encode())

    tr = httpx.MockTransport(handler)
    urls = [f"https://example.com/p{i}" for i in range(8)]
    out = await web_extract(urls, cfg=cfg(), char_limit=2000, transport=tr, resolver=public_resolver)
    results = out["results"]
    assert len(results) == 5 and out["dropped"] == 3
    assert all(r["truncated"] for r in results)
    total = sum(len(r["content"]) for r in results)
    assert total <= 60_000


def test_head_tail_truncation():
    text = "A" * 1000 + "B" * 1000
    shown, total, truncated = head_tail(text, 600)
    assert truncated is True and total == 2000
    assert shown.startswith("A" * 100) and ("B" * 100) in shown
    assert shown.endswith("for more]")
    assert "truncated: showing" in shown and "char_limit" in shown
    assert len(shown) < 800
    same, t2, tr2 = head_tail("short", 600)
    assert same == "short" and t2 == 5 and tr2 is False


# ============================================================================
# Search
# ============================================================================


def test_clean_results_filters_and_limits():
    raw = [
        {"title": "One", "href": "https://a.example/1", "body": "first snippet"},
        {"title": "dup", "href": "https://a.example/1", "body": "duplicate url"},
        {"title": "rel", "href": "/go/v1/abc", "body": "relative stub"},
        {"title": "Two", "url": "http://b.example/2", "description": "second"},
        {"title": "", "body": ""},
        "garbage",
        {"title": "Three", "href": "https://c.example/3", "body": "third"},
    ]
    out = _clean_results(raw, 2)
    assert [r["url"] for r in out] == ["https://a.example/1", "http://b.example/2"]
    assert out[0] == {"position": 1, "title": "One", "url": "https://a.example/1", "description": "first snippet"}


@pytest.mark.asyncio
async def test_web_search_ddgs_runner_and_normalisation():
    calls = []

    async def runner(query: str, limit: int, c: WebSettings):
        calls.append((query, limit, c.region))
        return [
            {"title": "Docs", "href": "https://docs.example/x", "body": "Some   snippet\nwith newline"},
            {"title": "Rel", "href": "/relative", "body": "dropped"},
        ]

    out = await web_search("  python   asyncio  ", limit=50, cfg=cfg(), ddgs_runner=runner)
    assert out["backend"] == "ddgs"
    assert calls == [("python asyncio", 20, "us-en")]  # query squashed, limit clamped to 20
    assert out["results"] == [
        {"position": 1, "title": "Docs", "url": "https://docs.example/x", "description": "Some snippet with newline"}
    ]
    # default limit comes from settings
    out = await web_search("x", cfg=cfg(max_results=3), ddgs_runner=runner)
    assert calls[-1][1] == 3
    with pytest.raises(WebError, match="non-empty"):
        await web_search("   ", cfg=cfg(), ddgs_runner=runner)


@pytest.mark.asyncio
async def test_web_search_searxng_and_auto_fallback():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "searx.local"
        assert request.url.params["format"] == "json"
        assert request.url.params["q"] == "asyncio docs"
        return httpx.Response(200, json={
            "results": [
                {"title": "Low", "url": "https://low.example/", "content": "low score", "score": 0.2},
                {"title": "High", "url": "https://high.example/", "content": "high score", "score": 3.5},
                {"title": "Mid", "url": "https://mid.example/", "content": "mid", "score": 1.1},
            ]
        })

    tr = httpx.MockTransport(handler)
    out = await web_search("asyncio docs", limit=2, cfg=cfg(search_backend="searxng", searxng_url="http://searx.local/"), transport=tr)
    assert out["backend"] == "searxng"
    assert [r["url"] for r in out["results"]] == ["https://high.example/", "https://mid.example/"]
    assert out["results"][0]["description"] == "high score"

    # auto: ddgs fails → searxng answers
    async def failing_runner(q, n, c):
        raise WebError("ddgs returned no results")

    out = await web_search(
        "asyncio docs", limit=2,
        cfg=cfg(search_backend="auto", searxng_url="http://searx.local/"),
        transport=tr, ddgs_runner=failing_runner,
    )
    assert out["backend"] == "searxng"

    # auto: ddgs answers → searxng not consulted
    async def good_runner(q, n, c):
        return [{"title": "T", "url": "https://ddg.example/", "description": "d"}]

    out = await web_search("q", cfg=cfg(search_backend="auto", searxng_url="http://searx.local/"), transport=tr, ddgs_runner=good_runner)
    assert out["backend"] == "ddgs"

    # searxng is required when selected explicitly and no URL is configured
    with pytest.raises(WebError, match="no SearXNG instance"):
        await web_search("q", cfg=cfg(search_backend="searxng", searxng_url=""), transport=tr)


@pytest.mark.asyncio
async def test_searxng_403_hint_and_missing_json():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/forbidden/search":
            return httpx.Response(403, content=b"Forbidden")
        return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html>not json</html>")

    tr = httpx.MockTransport(handler)
    with pytest.raises(WebError, match="JSON output format"):
        await web_search("q", cfg=cfg(search_backend="searxng", searxng_url="http://searx.local/forbidden"), transport=tr)
    with pytest.raises(WebError, match="did not return JSON"):
        await web_search("q", cfg=cfg(search_backend="searxng", searxng_url="http://searx.local/html"), transport=tr)


def test_parse_worker_output():
    ok = _parse_worker_output(b'noise line\n{"ok": true, "results": [{"title": "x", "url": "https://e.example", "description": "d"}]}\n')
    assert ok["ok"] is True and ok["results"][0]["url"] == "https://e.example"
    assert _parse_worker_output(b"")["ok"] is False
    assert "unexpected" in _parse_worker_output(b"plain text")["error"]


# ============================================================================
# Tool wiring, gating, prompt
# ============================================================================


def _patch_web(monkeypatch: pytest.MonkeyPatch, *, search_result: dict | None = None, extract_result: dict | None = None, error: str | None = None):
    import salfa.web as web_mod

    async def fake_search(query: str, *, limit=None, cfg: WebSettings):
        if error:
            raise WebError(error)
        return search_result or {"backend": "ddgs", "engine": "auto", "results": [
            {"position": 1, "title": "T", "url": "https://e.example/", "description": "d"}
        ]}

    async def fake_extract(urls, *, cfg: WebSettings, char_limit=None):
        if error:
            raise WebError(error)
        return extract_result or {"results": [{"url": "https://e.example/", "title": "T", "content": "hello", "chars": 5, "truncated": False}]}

    # executor imports web search/extract lazily on each tool call, so patch the source module
    monkeypatch.setattr(web_mod, "web_search", fake_search)
    monkeypatch.setattr(web_mod, "web_extract", fake_extract)


@pytest.mark.asyncio
async def test_web_tools_executor_output(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    ctx = rt.tool_context(task)
    _patch_web(monkeypatch)

    res = await execute_builtin(ctx, "web_search", {"query": "python asyncio"})
    assert res["ok"] and res["meta"]["results"] == 1 and res["meta"]["backend"] == "ddgs"
    payload = json.loads(res["content"])
    assert payload["query"] == "python asyncio" and payload["results"][0]["url"] == "https://e.example/"

    res = await execute_builtin(ctx, "web_search", {"query": "   "})
    assert not res["ok"] and "non-empty" in res["content"]

    res = await execute_builtin(ctx, "web_extract", {"urls": "https://e.example/"})
    assert res["ok"] and res["meta"] == {"urls": 1, "ok": 1, "errors": 0}
    assert json.loads(res["content"])["results"][0]["content"] == "hello"

    res = await execute_builtin(ctx, "web_extract", {"urls": []})
    assert not res["ok"] and "non-empty `urls`" in res["content"]

    # all URLs failed → ok=False but the JSON payload lists the errors
    _patch_web(monkeypatch, extract_result={"results": [{"url": "https://x.example/", "error": "HTTP 500 from x.example"}]})
    res = await execute_builtin(ctx, "web_extract", {"urls": ["https://x.example/"]})
    assert res["ok"] is False and res["meta"]["errors"] == 1
    assert "HTTP 500" in res["content"]

    _patch_web(monkeypatch, error="web search timed out after 30s")
    res = await execute_builtin(ctx, "web_search", {"query": "x"})
    assert not res["ok"] and "timed out" in res["content"]


@pytest.mark.asyncio
async def test_web_tools_disabled_in_settings(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch):
    rt = mock_runtime(home, web={"enabled": False})
    task = rt.create_task(workdir=str(repo))
    ctx = rt.tool_context(task)
    _patch_web(monkeypatch)
    res = await execute_builtin(ctx, "web_search", {"query": "anything"})
    assert not res["ok"] and "Web access is disabled" in res["content"]
    res = await execute_builtin(ctx, "web_extract", {"urls": ["https://e.example/"]})
    assert not res["ok"] and "Web access is disabled" in res["content"]


@pytest.mark.asyncio
async def test_web_tools_are_safe_read_only_and_gated_by_setting(home: Path, repo: Path):
    assert {"web_search", "web_extract"} <= SAFE_TOOLS
    assert {"web_search", "web_extract"} <= READ_ONLY_TOOLS
    assert {t["function"]["name"] for t in BUILTIN_TOOLS} >= {"web_search", "web_extract"}

    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    agent = rt.agent_for(task)
    names = {t["function"]["name"] for t in task_tools(task, agent, rt.settings)}
    assert {"web_search", "web_extract"} <= names
    # gated by settings.web.enabled
    assert not {"web_search", "web_extract"} & {t["function"]["name"] for t in tools_for_task(agent, web_enabled=False)}
    # quick chats get the web tools only (and none while web access is disabled)
    assert [t["function"]["name"] for t in task_tools({**task, "kind": "quick"}, agent, rt.settings)] == ["web_search", "web_extract"]
    rt.settings.web.enabled = False
    assert task_tools({**task, "kind": "quick"}, agent, rt.settings) == []
    rt.settings.web.enabled = True
    # approval: web tools never ask in any mode
    for mode in ("ask", "auto", "yolo"):
        assert needs_approval(rt.settings, mode, "web_search", {"query": "x"}, read_only=True) is False
        assert needs_approval(rt.settings, mode, "web_extract", {"urls": ["https://e.example/"]}, read_only=True) is False
    # an agent tool allowlist can exclude them
    from salfa.agents import Agent

    no_web = Agent(id="x", name="X", tools=[n for n in ["shell", "read_file", "write_file", "edit_file", "ask_user", "memory", "skill_view"]])
    assert not {"web_search", "web_extract"} & {t["function"]["name"] for t in tools_for_task(no_web)}


def test_web_prompt_rule_and_epoch_hash(home: Path, repo: Path):
    paths = Paths(home=home).ensure()
    sm = SettingsManager(paths)
    sm.load()
    rt = mock_runtime(home)
    agent = rt.resolve_agent("default")
    assert agent is not None

    enabled = build_system_prompt(
        agent=agent, settings=rt.settings, workdir=repo, standards_text="", memory_snapshot={"memory": "", "user": ""},
        skill_index=[], approval_mode="auto", has_git=False,
    )
    assert "`web_search`" in enabled and "`web_extract`" in enabled

    rt.settings.web.enabled = False
    disabled = build_system_prompt(
        agent=agent, settings=rt.settings, workdir=repo, standards_text="", memory_snapshot={"memory": "", "user": ""},
        skill_index=[], approval_mode="auto", has_git=False,
    )
    assert "`web_search`" not in disabled

    payload_on = build_epoch_payload(
        agent=agent, settings=rt.settings, paths=paths, skills=rt.skills, memory_snapshot={"memory": "", "user": ""},
        workdir=repo, approval_mode="auto", has_git=False,
    )
    rt.settings.web.enabled = True
    payload_off = build_epoch_payload(
        agent=agent, settings=rt.settings, paths=paths, skills=rt.skills, memory_snapshot={"memory": "", "user": ""},
        workdir=repo, approval_mode="auto", has_git=False,
    )
    assert payload_on["tool_count"] == 11 and payload_off["tool_count"] == 13
    assert payload_on["tools_hash"] != payload_off["tools_hash"]
    assert "`web_search`" in payload_off["system_prompt"] and "`web_search`" not in payload_on["system_prompt"]


def test_connected_peer_validation_blocks_private_and_metadata():
    class Stream:
        def __init__(self, addr):
            self.addr = addr

        def get_extra_info(self, key):
            return self.addr if key == "server_addr" else None

    def resp(addr):
        return httpx.Response(200, extensions={"network_stream": Stream(addr)})

    err = _check_connected_peer(resp(("127.0.0.1", 80)), allow_private=False)
    assert err and "private/internal" in err and "DNS rebinding" in err
    assert _check_connected_peer(resp(("127.0.0.1", 80)), allow_private=True) is None
    err = _check_connected_peer(resp(("169.254.169.254", 80)), allow_private=True)
    assert err and "metadata" in err
    assert _check_connected_peer(resp(("93.184.216.34", 443)), allow_private=False) is None
    assert _check_connected_peer(httpx.Response(200), allow_private=False) is None


def test_html_to_markdown_bounds_deep_nesting():
    title, md = html_to_markdown("<div>" * 5000 + "deep text" + "</div>" * 5000)
    assert title == "" and "deep text" in md
