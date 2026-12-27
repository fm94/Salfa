"""Tool-layer upgrades: output contract, edit fuzzy tiers, read paging, grep/glob, arg repair."""

from __future__ import annotations

import json
from pathlib import Path

from conftest import mock_runtime
from salfa.tools.executor import execute_builtin
from salfa.tools.output import MAX_BYTES, MAX_LINES, limit_output
from salfa.tools.repair import repair_tool_call
from salfa.tools.schemas import READ_ONLY_TOOLS, SAFE_TOOLS


# --------------------------------------------------------------------------- output contract

def test_limit_output_keeps_head_and_tail_with_note_and_spill(tmp_path: Path):
    lines = [f"line {i:04d} " + "x" * 40 for i in range(1, 4001)]
    text = "\n".join(lines)
    res = limit_output(text, spill_dir=tmp_path / "spill", label="shell")
    assert res.truncated and res.saved_path and Path(res.saved_path).is_file()
    assert Path(res.saved_path).read_text() == text  # full output preserved
    assert "line 0001" in res.text and "line 4000" in res.text  # head and tail both survive
    assert "line 2000" not in res.text
    assert "output truncated" in res.text and "full output saved to" in res.text
    assert "lines" in res.text and "of 4000 cut" in res.text
    assert len(res.text.encode()) < len(text.encode())
    # within limits → unchanged, no spill
    small = limit_output("hello\nworld")
    assert small.text == "hello\nworld" and not small.truncated and small.saved_path is None


def test_limit_output_char_split_when_line_count_is_fine():
    text = "a" * 100_000  # one giant line
    res = limit_output(text, max_bytes=10_000)
    assert res.truncated and "output truncated" in res.text
    assert res.text.startswith("a" * 100) and res.text.endswith("a" * 100)
    assert "chars cut" in res.text


# --------------------------------------------------------------------------- shell

async def test_shell_workdir_noninteractive_env_and_truncation_spill(home: Path, repo: Path):
    rt = mock_runtime(home)
    (repo / "sub").mkdir()
    task = rt.create_task(workdir=str(repo))
    ctx = rt.tool_context(task)
    res = await execute_builtin(ctx, "shell", {"command": "pwd", "workdir": "sub"})
    assert res["ok"] and res["meta"]["exit_code"] == 0
    assert str((repo / "sub").resolve()) in res["content"]
    res = await execute_builtin(ctx, "shell", {"command": "echo $PAGER/$GIT_PAGER/$TQDM_DISABLE/$GIT_TERMINAL_PROMPT"})
    assert "cat/cat/1/0" in res["content"]
    # escaping the workspace through workdir is refused
    res = await execute_builtin(ctx, "shell", {"command": "pwd", "workdir": "../.."})
    assert not res["ok"] and "escapes" in res["content"]

    # a big output is capped head+tail and the full text is spilled under the task's cache dir
    big = await execute_builtin(ctx, "shell", {"command": "seq 1 4000"})
    assert big["ok"] and big["meta"]["truncated"] is True and big["meta"]["output_path"]
    saved = Path(big["meta"]["output_path"])
    assert saved.is_file() and saved.read_text().strip().endswith("4000")
    assert "1\n2\n3" in big["content"] and "3999\n4000" in big["content"]
    assert "[... output truncated" in big["content"]
    # empty output is explicit
    res = await execute_builtin(ctx, "shell", {"command": "true"})
    assert "(no output)" in res["content"] and res["meta"]["exit_code"] == 0


# --------------------------------------------------------------------------- read_file

async def test_read_file_header_paging_aliases_and_hints(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    ctx = rt.tool_context(task)
    (repo / "many.txt").write_text("\n".join(f"row {i}" for i in range(1, 251)))
    res = await execute_builtin(ctx, "read_file", {"path": "many.txt"})
    assert res["ok"] and res["content"].startswith("Read file many.txt, lines 1-250 of 250")
    assert "1\trow 1" in res["content"]
    # OpenCode-style aliases + paging footer
    res = await execute_builtin(ctx, "read_file", {"path": "many.txt", "offset": 201, "limit": 20})
    assert "lines 201-220 of 250" in res["content"] and "201\trow 201" in res["content"]
    assert "Continue reading with start_line: 221" in res["content"]
    assert res["meta"]["next_line"] == 221 and res["meta"]["truncated"] is True
    # offset past the end → tail of the file with a note (never an empty reply)
    res = await execute_builtin(ctx, "read_file", {"path": "many.txt", "offset": 9999})
    assert res["ok"] and "past the end" in res["content"] and "250\trow 250" in res["content"]
    # negative offset → last lines
    res = await execute_builtin(ctx, "read_file", {"path": "many.txt", "offset": -3})
    assert "248\trow 248" in res["content"] and "250\trow 250" in res["content"]
    # read page is capped at 50 KiB / 2000 lines
    (repo / "wide.txt").write_text("\n".join("w" * 100 for _ in range(3000)))
    res = await execute_builtin(ctx, "read_file", {"path": "wide.txt"})
    assert res["meta"]["truncated"] is True and len(res["content"].encode()) <= MAX_BYTES + 2000
    assert "Continue reading with start_line:" in res["content"]
    # an oversized single line is excerpted, not dumped
    (repo / "one.txt").write_text("z" * (MAX_BYTES + 5000) + "\nok\n")
    res = await execute_builtin(ctx, "read_file", {"path": "one.txt"})
    assert "only its first 2000 characters are shown" in res["content"] and "2\tok" in res["content"]
    # missing path suggests close matches
    res = await execute_builtin(ctx, "read_file", {"path": "many.tx"})
    assert not res["ok"] and "not found" in res["content"] and "Did you mean" in res["content"] and "many.txt" in res["content"]


# --------------------------------------------------------------------------- edit_file

async def test_edit_file_fuzzy_tiers_already_applied_and_hints(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    ctx = rt.tool_context(task)

    # CRLF file edited with LF old_string: CRLF endings survive
    (repo / "win.txt").write_bytes(b"first line\r\nsecond line\r\nthird line\r\n")
    res = await execute_builtin(ctx, "edit_file", {"path": "win.txt", "old_string": "first line\nsecond line", "new_string": "first line\nsecond line edited"})
    assert res["ok"] and res["meta"]["tier"] == "crlf" and "normalizing line endings" in res["content"]
    assert (repo / "win.txt").read_bytes() == b"first line\r\nsecond line edited\r\nthird line\r\n"

    # typographic quotes in the file, ASCII in old_string
    (repo / "typo.txt").write_text("say \u201chello\u201d \u2014 done\n")
    res = await execute_builtin(ctx, "edit_file", {"path": "typo.txt", "old_string": 'say "hello" - done', "new_string": 'say "bye" - done'})
    assert res["ok"] and res["meta"]["tier"] == "unicode" and 'say "bye" - done' in (repo / "typo.txt").read_text()

    # trailing whitespace differences → line tier
    (repo / "ws.txt").write_text("def f():\n    return 1   \n    x = 2\n")
    res = await execute_builtin(ctx, "edit_file", {"path": "ws.txt", "old_string": "    return 1\n    x = 2", "new_string": "    return 2\n    x = 2"})
    assert res["ok"] and res["meta"]["tier"] == "lines" and "    return 2\n" in (repo / "ws.txt").read_text()

    # read_file gutter prefixes pasted into old_string are stripped
    (repo / "gut.txt").write_text("alpha\nbeta\ngamma\n")
    res = await execute_builtin(ctx, "edit_file", {"path": "gut.txt", "old_string": "1\talpha\n2\tbeta", "new_string": "alpha\nBETA"})
    assert res["ok"] and res["meta"]["tier"].startswith("gutter+") and (repo / "gut.txt").read_text() == "alpha\nBETA\ngamma\n"

    # re-sending an already-applied edit is a friendly no-op, not an error
    res = await execute_builtin(ctx, "edit_file", {"path": "gut.txt", "old_string": "1\talpha\n2\tbeta", "new_string": "alpha\nBETA"})
    assert res["ok"] and res["meta"].get("already_applied") is True and "already present" in res["content"]

    # a real miss returns the closest lines so the model can fix the edit without a full re-read
    (repo / "hint.txt").write_text("def calculate_total(items):\n    total = 0\n    for item in items:\n        total += item.price\n    return total\n")
    res = await execute_builtin(ctx, "edit_file", {"path": "hint.txt", "old_string": "def calculate_total(items):\n    total = 0\n    for x in items:\n        total += x.price", "new_string": "def calculate_total(items):\n    return sum(i.price for i in items)"})
    assert not res["ok"] and "not found" in res["content"] and "Closest lines in the file:" in res["content"]
    assert "total += item.price" in res["content"]

    # ambiguity names the occurrences (line numbers) and still says N times
    (repo / "dup.txt").write_text("a b a\n")
    res = await execute_builtin(ctx, "edit_file", {"path": "dup.txt", "old_string": "a", "new_string": "c"})
    assert not res["ok"] and "appears 2 times" in res["content"] and "L1:" in res["content"] and "replace_all" in res["content"]

    # empty old_string gets the teaching message
    res = await execute_builtin(ctx, "edit_file", {"path": "dup.txt", "old_string": "", "new_string": "x"})
    assert not res["ok"] and "use write_file instead" in res["content"] and "Do not re-send" in res["content"]


# --------------------------------------------------------------------------- grep / glob

async def test_grep_and_glob_tools(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    ctx = rt.tool_context(task)
    (repo / "pkg").mkdir()
    (repo / "pkg" / "a.py").write_text("def compute(x):\n    # TODO: speed up\n    return x * 2\n")
    (repo / "pkg" / "b.ts").write_text("const compute = (x: number) => x * 2; // compute\n")
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "skip.py").write_text("def compute(x): return x\n")
    (repo / "bin.dat").write_bytes(b"\x00compute\x00")

    res = await execute_builtin(ctx, "grep", {"pattern": r"def\s+compute"})
    assert res["ok"] and res["meta"]["matches"] == 1
    assert res["content"].startswith("Found 1 match")
    assert "pkg/a.py:\n  Line 1: def compute(x):" in res["content"]
    assert "node_modules" not in res["content"] and "bin.dat" not in res["content"]

    res = await execute_builtin(ctx, "grep", {"pattern": "TODO", "include": "*.py"})
    assert res["meta"]["matches"] == 1 and "Line 2" in res["content"]
    res = await execute_builtin(ctx, "grep", {"pattern": "compute", "include": "*.{ts,tsx}"})
    assert res["meta"]["matches"] == 1 and "pkg/b.ts" in res["content"]
    # literal + case-insensitive + limit + no matches + bad regex
    res = await execute_builtin(ctx, "grep", {"pattern": "COMPUTE", "literal": True, "case_sensitive": False})
    assert res["meta"]["matches"] == 2
    res = await execute_builtin(ctx, "grep", {"pattern": "compute", "limit": 1})
    assert res["meta"]["truncated"] is True and "truncated" in res["content"]
    res = await execute_builtin(ctx, "grep", {"pattern": "no-such-string-xyz"})
    assert res["ok"] and res["content"] == "No matches found"
    res = await execute_builtin(ctx, "grep", {"pattern": "("})
    assert not res["ok"] and "Invalid regex" in res["content"]

    res = await execute_builtin(ctx, "glob", {"pattern": "**/*.py"})
    assert res["ok"] and res["meta"]["files"] == 1 and res["content"].strip() == "pkg/a.py"
    res = await execute_builtin(ctx, "glob", {"pattern": "*.ts", "path": "pkg"})
    assert res["content"].strip() == "pkg/b.ts"  # paths are workdir-relative so read_file works directly
    res = await execute_builtin(ctx, "glob", {"pattern": "**/*.rs"})
    assert res["content"] == "No files found"
    assert {"grep", "glob"} <= READ_ONLY_TOOLS and {"grep", "glob"} <= SAFE_TOOLS


# --------------------------------------------------------------------------- argument repair

def test_repair_tool_call_aliases_coercions_and_closed_schema():
    name, args, notes = repair_tool_call("bash", {"command": "ls", "cwd": "src", "timeout": "5000"})
    assert name == "shell" and args == {"command": "ls", "workdir": "src", "timeout_ms": 5000}
    assert notes and 'There is no "bash" tool' in notes[0]

    name, args, _ = repair_tool_call("edit", {"file_path": "a.py", "oldString": "a", "newString": "b", "replaceAll": "false"})
    assert name == "edit_file" and args == {"path": "a.py", "old_string": "a", "new_string": "b", "replace_all": False}

    name, args, _ = repair_tool_call("grep", {"pattern": "x", "limit": "5", "case_sensitive": "false", "bogus": 1})
    assert name == "grep" and args == {"pattern": "x", "limit": 5, "case_sensitive": False}

    name, args, _ = repair_tool_call("web_extract", {"urls": "https://example.com", "char_limit": None})
    assert name == "web_extract" and args == {"urls": ["https://example.com"]}

    name, args, _ = repair_tool_call("read_file", {"path": "a.py", "start_line": "10", "end_line": "20"})
    assert args == {"path": "a.py", "start_line": 10, "end_line": 20}

    # unknown tool names pass through untouched (the runtime rejects them with a clear message)
    name, args, notes = repair_tool_call("nope", {"a": 1})
    assert name == "nope" and args == {"a": 1} and notes == []


def test_limit_output_defaults_match_documented_contract():
    assert MAX_LINES == 2000 and MAX_BYTES == 50 * 1024
