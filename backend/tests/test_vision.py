"""Vision analysis tool: image loading/encoding and runtime integration."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import mock_runtime, wait_idle
from salfa.auxiliary import VISION_SYSTEM_PROMPT
from salfa.tools.schemas import BUILTIN_TOOL_NAMES, SAFE_TOOLS, SUBAGENT_EXCLUDED_TOOLS, tools_for_subagent
from salfa.tools.vision import VisionImageError, decode_ppm, encode_png, fit_rgb, load_image_for_vision

PNG_1X1 = encode_png(1, 1, bytes([255, 0, 0]))
PPM_P6 = b"P6\n2 2\n255\n" + bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 255])
PPM_P3 = b"P3\n# comment\n1 2\n255\n255 0 0 0 255 0\n"


def test_vision_default_system_prompt_is_concise():
    assert "at most three short sentences" in VISION_SYSTEM_PROMPT
    assert "do not transcribe unrelated text" in VISION_SYSTEM_PROMPT.lower()


def test_png_encoder_and_ppm_decoders():
    assert PNG_1X1.startswith(b"\x89PNG\r\n\x1a\n")
    w, h, rgb = decode_ppm(PPM_P6)
    assert (w, h) == (2, 2) and len(rgb) == 12 and rgb[:3] == bytes([255, 0, 0])
    w, h, rgb = decode_ppm(PPM_P3)
    assert (w, h) == (1, 2) and rgb == bytes([255, 0, 0, 0, 255, 0])
    with pytest.raises(VisionImageError):
        decode_ppm(b"P6\n2 2\n255\n" + b"\x00\x00")
    with pytest.raises(VisionImageError):
        decode_ppm(b"P9\n1 1\n255\n")
    # fit_rgb only downscales oversized rasters
    assert fit_rgb(2, 2, rgb) == (2, 2, rgb)
    w, h, small = fit_rgb(3000, 2000, b"\x00" * (3000 * 2000 * 3))
    assert w <= 1280 and h <= 1280 and len(small) == w * h * 3


def test_load_image_for_vision_formats_and_errors(tmp_path: Path):
    png = tmp_path / "x.png"
    png.write_bytes(PNG_1X1)
    payload = load_image_for_vision(png)
    assert payload.mime == "image/png" and (payload.width, payload.height) == (1, 1)
    assert payload.data_url.startswith("data:image/png;base64,")

    ppm = tmp_path / "screen.ppm"
    ppm.write_bytes(PPM_P6)
    payload = load_image_for_vision(ppm)
    assert payload.mime == "image/png" and (payload.width, payload.height) == (2, 2)
    assert payload.data_url.startswith("data:image/png;base64,")

    bad = tmp_path / "notes.txt"
    bad.write_text("not an image")
    with pytest.raises(VisionImageError, match="unsupported image format"):
        load_image_for_vision(bad)
    empty = tmp_path / "empty.png"
    empty.write_bytes(b"")
    with pytest.raises(VisionImageError, match="empty"):
        load_image_for_vision(empty)
    with pytest.raises(VisionImageError, match="not found"):
        load_image_for_vision(tmp_path / "missing.png")
    with pytest.raises(VisionImageError, match="directory"):
        load_image_for_vision(tmp_path)


def test_vision_tool_schema_and_subagent_exclusion():
    assert "vision_analyze" in BUILTIN_TOOL_NAMES and "vision_analyze" in SAFE_TOOLS
    assert "vision_analyze" in SUBAGENT_EXCLUDED_TOOLS
    rt_agent = type("A", (), {"allows_tool": lambda self, name: True})()
    assert "vision_analyze" not in {t["function"]["name"] for t in tools_for_subagent(rt_agent)}


async def test_vision_tool_runtime_roundtrip_and_usage(home: Path, repo: Path):
    rt = mock_runtime(home, auxiliary={"title": {"enabled": False}})
    task = rt.create_task(workdir=str(repo), title="vision")
    tid = task["id"]
    (repo / "screen.ppm").write_bytes(PPM_P6)
    await rt.send_message(tid, "mock:vision screen.ppm :: What text is visible?")
    await wait_idle(rt, tid)
    tool_msgs = [m for m in rt.db.list_messages(tid, active_only=True) if m["role"] == "tool"]
    assert tool_msgs and "Mock vision analysis (image received)" in tool_msgs[-1]["content"]
    assert "Image analysis of screen.ppm" in tool_msgs[-1]["content"]
    assert tool_msgs[-1]["meta"].get("vision") is True
    rows = []
    try:
        import sqlite3
        con = sqlite3.connect(rt.paths.db)
        rows = con.execute("SELECT purpose, input_tokens, output_tokens FROM usage_log WHERE task_id=?", (tid,)).fetchall()
        con.close()
    except Exception:  # noqa: BLE001
        rows = []
    assert any(r[0] == "vision" for r in rows)


async def test_vision_tool_errors_are_reported(home: Path, repo: Path):
    rt = mock_runtime(home, auxiliary={"title": {"enabled": False}})
    task = rt.create_task(workdir=str(repo), title="vision-errors")
    tid = task["id"]
    (repo / "not-image.txt").write_text("hello")
    await rt.send_message(tid, "mock:vision not-image.txt")
    await wait_idle(rt, tid)
    tool_msgs = [m for m in rt.db.list_messages(tid, active_only=True) if m["role"] == "tool"]
    assert "unsupported image format" in tool_msgs[-1]["content"]

    await rt.send_message(tid, "mock:vision ../escape.png")
    await wait_idle(rt, tid)
    tool_msgs = [m for m in rt.db.list_messages(tid, active_only=True) if m["role"] == "tool"]
    assert "escapes" in tool_msgs[-1]["content"]
