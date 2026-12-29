"""MCP integration: a real stdio server spawned by the official SDK client."""

from __future__ import annotations

import asyncio
import sys
import textwrap
from pathlib import Path

from conftest import mock_runtime, wait_until

SERVER_SOURCE = textwrap.dedent(
    '''
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations

    mcp = MCPServer("demo")

    @mcp.tool()
    def add(a: int, b: int) -> int:
        """Add two numbers together."""
        return a + b

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    def lookup(key: str) -> str:
        """Read a value by key (read-only)."""
        return "value:" + key

    if __name__ == "__main__":
        mcp.run()
    '''
)


def _server_script(tmp_path: Path) -> Path:
    script = tmp_path / "demo_mcp_server.py"
    script.write_text(SERVER_SOURCE)
    return script


async def _runtime_with_mcp(home: Path, tmp_path: Path):
    rt = mock_runtime(home)
    script = _server_script(tmp_path)
    rt.sm.patch({"mcp_servers": {"demo": {"name": "Demo", "transport": "stdio", "command": sys.executable, "args": [str(script)], "timeout_s": 30}}})
    return rt


async def test_mcp_discover_and_call_readonly_tool(home: Path, tmp_path: Path, monkeypatch):
    rt = await _runtime_with_mcp(home, tmp_path)
    cfg = rt.settings.mcp_servers["demo"]
    entry = await rt.mcp.discover("demo", cfg, force=True)
    assert entry["ok"] is True, entry.get("error")
    tools = {t["name"]: t for t in entry["tools"]}
    assert {"add", "lookup"} <= set(tools)
    # The server's readOnlyHint is displayed information only and never bypasses approval.
    assert tools["lookup"]["read_only"] is False and tools["add"]["read_only"] is False
    assert "Add two numbers" in tools["add"]["description"]

    task = rt.create_task(workdir=str(tmp_path), approval_mode="auto")
    catalog = await rt.tool_catalog(rt.agent_for(task))
    names = {t["name"] for t in catalog}
    assert {"mcp.demo.add", "mcp.demo.lookup"} <= names

    # even a tool that claims readOnlyHint=True asks for approval in Auto mode
    lookup_call = asyncio.create_task(rt.call_extra_tool(task, "mcp.demo.lookup", {"key": "abc"}))
    approval = await wait_until(lambda: (rt.db.pending_approvals(task["id"]) or [None])[0])
    assert approval["tool"] == "mcp.demo.lookup"
    rt.resolve_approval(approval["id"], "allow")
    res = await lookup_call
    assert res["ok"] is True and "value:abc" in res["content"]
    assert rt.db.pending_approvals(task["id"]) == []

    # mutating tool → approval gate, then executes
    call = asyncio.create_task(rt.call_extra_tool(task, "mcp.demo.add", {"a": 2, "b": 3}))
    approval = await wait_until(lambda: (rt.db.pending_approvals(task["id"]) or [None])[0])
    assert approval["tool"] == "mcp.demo.add"
    rt.resolve_approval(approval["id"], "allow")
    res = await call
    assert res["ok"] is True and res["content"].strip() == "5"


async def test_mcp_yolo_mode_skips_approval(home: Path, tmp_path: Path):
    rt = await _runtime_with_mcp(home, tmp_path)
    task = rt.create_task(workdir=str(tmp_path), approval_mode="yolo")
    res = await rt.call_extra_tool(task, "mcp.demo.add", {"a": 40, "b": 2})
    assert res["ok"] is True and res["content"].strip() == "42"


async def test_mcp_unknown_server_and_tool_errors(home: Path, tmp_path: Path):
    rt = await _runtime_with_mcp(home, tmp_path)
    task = rt.create_task(workdir=str(tmp_path), approval_mode="yolo")
    res = await rt.call_extra_tool(task, "mcp.ghost.tool", {})
    assert not res["ok"] and "not configured" in res["content"]
    res = await rt.call_extra_tool(task, "mcp.demo.nope", {})
    assert not res["ok"]


async def test_mcp_discovery_failure_is_reported(home: Path):
    rt = mock_runtime(home)
    rt.sm.patch({"mcp_servers": {"broken": {"name": "Broken", "transport": "stdio", "command": "definitely-not-a-real-binary-xyz", "timeout_s": 10}}})
    cfg = rt.settings.mcp_servers["broken"]
    entry = await rt.mcp.discover("broken", cfg, force=True)
    assert entry["ok"] is False and entry["error"]
    assert entry["tools"] == []


def test_mcp_sdk_is_imported_lazily():
    """Server startup must not pay the ~450 ms / ~20 MB import cost of the MCP SDK."""
    import subprocess
    import sys

    code = (
        "import sys; import salfa.server.app; "
        "bad = [m for m in ('mcp', 'mcp_types') if m in sys.modules]; "
        "print(','.join(bad)); sys.exit(1 if bad else 0)"
    )
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, "mcp imported at startup: " + res.stdout + res.stderr
