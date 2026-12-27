"""Workspace tools: Files-tab editing, project text search, quick-open index, model discovery."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import mock_runtime
from salfa.providers.base import ProviderConfig
from salfa.providers.registry import discover_models, infer_reasoning
from test_api import H, make_client


def _write_tree(repo: Path) -> None:
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src" / "main.py").write_text(
        "def hello():\n    return 'Hello World'\n\ndef world():\n    return hello() + ' world'\n", encoding="utf-8"
    )
    (repo / "notes.md").write_text("hello notes\nmore notes\n", encoding="utf-8")
    (repo / "bin.dat").write_bytes(b"\x00\x01hello")


def test_write_workfile_creates_updates_and_confines(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    res = rt.write_workfile(task, "nested/new.txt", "hello\n")
    assert res["size"] == 6 and (repo / "nested" / "new.txt").read_text() == "hello\n"
    rt.write_workfile(task, "nested/new.txt", "changed\n")
    assert (repo / "nested" / "new.txt").read_text() == "changed\n"
    changes = rt.tracker.changes(rt.db.get_task(task["id"]))
    assert any(f["path"] == "nested/new.txt" and f["status"] == "A" for f in changes["files"])
    with pytest.raises(ValueError):
        rt.write_workfile(task, "../escape.txt", "nope")
    (repo / "src").mkdir()
    with pytest.raises(ValueError):
        rt.write_workfile(task, "src", "not a file")
    with pytest.raises(ValueError):
        rt.write_workfile(task, "", "no path")
    assert not (repo.parent / "escape.txt").exists()


def test_search_text_grouped_and_options(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    _write_tree(repo)

    res = rt.search_text(task, "hello")
    paths = {f["path"]: f["matches"] for f in res["files"]}
    assert "src/main.py" in paths and "notes.md" in paths and "bin.dat" not in paths
    first = paths["src/main.py"][0]
    assert first["line"] == 1 and "def hello" in first["text"]
    assert res["total"] == sum(len(v) for v in paths.values())

    assert rt.search_text(task, "HELLO WORLD", case_sensitive=True)["total"] == 0
    assert rt.search_text(task, "HELLO WORLD", case_sensitive=False)["total"] == 1

    assert rt.search_text(task, "hell", whole_word=True)["total"] == 0
    assert rt.search_text(task, "hell")["total"] >= 3

    regex_res = rt.search_text(task, r"def\s+\w+", regex=True)
    assert regex_res["total"] >= 2
    with pytest.raises(ValueError):
        rt.search_text(task, "([", regex=True)

    limited = rt.search_text(task, "hello", max_results=1)
    assert limited["truncated"] is True and limited["total"] == 1
    assert rt.search_text(task, "   ")["total"] == 0


def test_list_files_skips_noise(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    _write_tree(repo)
    (repo / "node_modules" / "pkg").mkdir(parents=True)
    (repo / "node_modules" / "pkg" / "index.js").write_text("x")
    res = rt.list_files(task)
    assert "src/main.py" in res["files"] and "notes.md" in res["files"]
    assert not any("node_modules" in f or f.startswith(".git/") for f in res["files"])


async def test_workspace_api(home: Path, repo: Path):
    rt = mock_runtime(home)
    task = rt.create_task(workdir=str(repo))
    _write_tree(repo)
    async with make_client(rt) as c:
        r = await c.put(f"/api/tasks/{task['id']}/file", headers=H, json={"path": "notes.md", "content": "edited hello\n"})
        assert r.status_code == 200 and r.json()["ok"] is True
        assert (repo / "notes.md").read_text() == "edited hello\n"

        r = await c.put(f"/api/tasks/{task['id']}/file", headers=H, json={"path": "../x.txt", "content": "x"})
        assert r.status_code == 400
        r = await c.put(f"/api/tasks/{task['id']}/file", headers=H, json={"path": "notes.md"})
        assert r.status_code == 400

        r = await c.get(f"/api/tasks/{task['id']}/search", headers=H, params={"q": "hello"})
        data = r.json()
        assert r.status_code == 200 and any(f["path"] == "notes.md" for f in data["files"])
        r = await c.get(f"/api/tasks/{task['id']}/search", headers=H, params={"q": "([", "regex": "true"})
        assert r.status_code == 400

        r = await c.get(f"/api/tasks/{task['id']}/file-index", headers=H)
        assert "src/main.py" in r.json()["files"]

        r = await c.get(f"/api/tasks/{task['id']}/search", headers=H, params={"q": "edited hello"})
        assert r.json()["total"] == 1


async def test_discover_models_endpoint(home: Path):
    rt = mock_runtime(home)
    async with make_client(rt) as c:
        r = await c.post(
            "/api/providers/discover", headers=H,
            json={"type": "mock", "models": [{"id": "mock-big", "context_window": 500000, "max_tokens": 1000}]},
        )
        assert r.status_code == 200
        assert r.json()["models"] == [
            {"id": "mock-big", "reasoning": "none", "context_window": 500000, "max_tokens": 1000, "known": True}
        ]
        # saved provider falls back to its configured models when nothing is sent
        r = await c.post("/api/providers/discover", headers=H, json={"type": "mock", "provider_id": "mock"})
        assert r.status_code == 200 and r.json()["models"][0]["id"] == "mock-1"
        # real providers need a base URL
        r = await c.post("/api/providers/discover", headers=H, json={"type": "openai_chat", "base_url": ""})
        assert r.status_code == 400


async def test_discover_models_enriches_reasoning(monkeypatch: pytest.MonkeyPatch):
    import salfa.providers.registry as reg

    cfg = ProviderConfig(id="x", name="x", type="openai_chat", base_url="https://example.invalid", models=[])

    async def fake_fetch(_cfg):
        return ["deepseek/deepseek-v4.1-flash", "gpt-5.4", "claude-opus-4.6", "some-model"]

    monkeypatch.setattr(reg, "fetch_models", fake_fetch)
    models = await discover_models(cfg, existing=[{"id": "gpt-5.4", "context_window": 111, "max_tokens": 22}])
    by = {m["id"]: m for m in models}
    assert by["deepseek/deepseek-v4.1-flash"]["reasoning"] == "deepseek"
    assert by["deepseek/deepseek-v4.1-flash"]["context_window"] == 1_000_000
    assert by["gpt-5.4"]["reasoning"] == "openai" and by["gpt-5.4"]["context_window"] == 111 and by["gpt-5.4"]["max_tokens"] == 22
    assert by["claude-opus-4.6"]["reasoning"] == "none" and by["claude-opus-4.6"]["context_window"] == 200_000
    assert by["some-model"]["context_window"] == 128_000 and by["some-model"]["known"] is False
    assert infer_reasoning("mock", "anything") == "none"
