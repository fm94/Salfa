"""Multi-root workspace: file tools and shell workdir reach every workspace folder."""

from __future__ import annotations

from pathlib import Path

from conftest import mock_runtime
from salfa.tools.executor import execute_builtin


async def test_file_tools_resolve_extra_workspace_folders(home: Path):
    rt = mock_runtime(home)
    extra = home.parent / "other-proj"
    (extra / "pkg").mkdir(parents=True)
    (extra / "pkg" / "mod.py").write_text("def extra_fn():\n    return 1\n")
    repo = home.parent / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("def main_fn():\n    return 2\n")
    task = rt.create_task(workdir=str(repo), extra_dirs=[{"name": "other", "path": str(extra)}])
    ctx = rt.tool_context(task)
    assert ctx.extra_roots == {"other": extra.resolve()}

    # absolute path inside the extra folder
    res = await execute_builtin(ctx, "read_file", {"path": str(extra / "pkg" / "mod.py")})
    assert res["ok"] and "def extra_fn" in res["content"]
    assert res["content"].startswith("Read file other/pkg/mod.py, lines 1-2 of 2")
    assert res["meta"]["path"] == "other/pkg/mod.py"

    # <folder-name>/… form (the path shape the model gets back from glob/grep)
    res = await execute_builtin(ctx, "read_file", {"path": "other/pkg/mod.py"})
    assert res["ok"] and "def extra_fn" in res["content"]

    # primary folder still wins when it really has such a path
    (repo / "other").mkdir()
    (repo / "other" / "local.txt").write_text("local-primary\n")
    res = await execute_builtin(ctx, "read_file", {"path": "other/local.txt"})
    assert res["ok"] and "local-primary" in res["content"]
    assert res["meta"]["path"] == "other/local.txt"

    # edit_file works in the extra folder and reports the folder-prefixed path
    res = await execute_builtin(ctx, "edit_file", {"path": "other/pkg/mod.py", "old_string": "return 1", "new_string": "return 42"})
    assert res["ok"] and res["meta"]["path"] == "other/pkg/mod.py" and "other/pkg/mod.py" in res["content"]
    assert "return 42" in (extra / "pkg" / "mod.py").read_text()

    # write_file creates new files in the extra folder (and its directories)
    res = await execute_builtin(ctx, "write_file", {"path": "other/pkg/new.txt", "content": "hello\n"})
    assert res["ok"] and res["meta"]["path"] == "other/pkg/new.txt"
    assert (extra / "pkg" / "new.txt").read_text() == "hello\n"

    # glob across the extra folder returns <name>-prefixed paths that read_file accepts
    # (absolute `path` is unambiguous even when the primary folder has a same-named directory)
    res = await execute_builtin(ctx, "glob", {"pattern": "**/*.py", "path": str(extra)})
    assert res["ok"] and "other/pkg/mod.py" in res["content"]

    # grep with an include filter strips the folder prefix when matching
    res = await execute_builtin(ctx, "grep", {"pattern": "extra_fn", "path": str(extra), "include": "pkg/*.py"})
    assert res["ok"] and res["meta"]["matches"] == 1 and "other/pkg/mod.py:" in res["content"]

    # grep across the whole workspace finds both roots
    res = await execute_builtin(ctx, "grep", {"pattern": "def (main_fn|extra_fn)"})
    assert res["ok"] and res["meta"]["files"] == 2
    assert "main.py:" in res["content"] and "other/pkg/mod.py:" in res["content"]

    # outside every root is still refused, with the allowed roots in the message
    res = await execute_builtin(ctx, "read_file", {"path": "/etc/hostname"})
    assert not res["ok"] and "escapes the workspace" in res["content"] and "allowed roots:" in res["content"] and str(extra.name) in res["content"]
    res = await execute_builtin(ctx, "glob", {"pattern": "*.py", "path": "other/../../"})
    assert not res["ok"] and "escapes" in res["content"]

    # shell workdir accepts the extra folder and still refuses escapes
    res = await execute_builtin(ctx, "shell", {"command": "pwd", "workdir": "other/pkg"})
    assert res["ok"] and str(extra.resolve() / "pkg") in res["content"]
    res = await execute_builtin(ctx, "shell", {"command": "pwd", "workdir": "../.."})
    assert not res["ok"] and "escapes" in res["content"]


async def test_prompt_location_and_agent_reads_extra_workspace_file(home: Path):
    rt = mock_runtime(home)
    extra = home.parent / "extra-proj"
    extra.mkdir()
    (extra / "README.txt").write_text("extra-root-marker\n")
    repo = home.parent / "primary"
    repo.mkdir()
    task = rt.create_task(workdir=str(repo), extra_dirs=[{"name": "extra", "path": str(extra)}])
    assert "extra: " + str(extra.resolve()) in task["system_prompt"]
    # mock:reads emits read_file with mock:reads path|path — the extra/<rel> form must work
    # through the real runtime path (approval-free read-only tool).
    ctx = rt.tool_context(task)
    res = await execute_builtin(ctx, "read_file", {"path": "extra/README.txt"})
    assert res["ok"] and "extra-root-marker" in res["content"]
