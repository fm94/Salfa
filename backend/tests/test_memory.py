"""Memory store: add/replace/remove, budgets, history."""

from __future__ import annotations

from pathlib import Path

from salfa.db import Database
from salfa.memory.store import MemoryError_, MemoryStore


def make_store(tmp_path: Path, memory: int = 300, user: int = 200) -> MemoryStore:
    db = Database(tmp_path / "state.db")
    return MemoryStore(tmp_path / "memory", limits={"memory": memory, "user": user}, db=db)


def test_add_dedupe_and_remove(tmp_path: Path):
    store = make_store(tmp_path)
    r = store.apply_ops([{"action": "add", "target": "memory", "content": "uses pytest"}, {"action": "add", "target": "memory", "content": "uses pytest"}])
    assert r["errors"] == []
    assert len(store.entries("memory")) == 1
    store.apply_ops([{"action": "add", "target": "memory", "content": "Node 26 on PATH"}])
    assert store.entries("memory") == ["uses pytest", "Node 26 on PATH"]
    assert "§" in store.read("memory")
    r = store.apply_ops([{"action": "remove", "target": "memory", "old_text": "pytest"}])
    assert r["errors"] == []
    assert store.entries("memory") == ["Node 26 on PATH"]


def test_replace_patches_within_entry(tmp_path: Path):
    store = make_store(tmp_path)
    store.write_raw("memory", "build with npm run build\n§\ntests with vitest")
    r = store.apply_ops([{"action": "replace", "target": "memory", "old_text": "npm run build", "content": "npm run build:prod"}])
    assert r["errors"] == []
    assert "build with npm run build:prod" in store.read("memory")


def test_ambiguous_match_is_rejected(tmp_path: Path):
    store = make_store(tmp_path)
    store.write_raw("memory", "alpha one\n§\nalpha two")
    r = store.apply_ops([{"action": "remove", "target": "memory", "old_text": "alpha"}])
    assert r["applied"] == [] and r["errors"]
    assert len(store.entries("memory")) == 2


def test_char_budget_enforced(tmp_path: Path):
    store = make_store(tmp_path, memory=40)
    r = store.apply_ops([{"action": "add", "target": "memory", "content": "x" * 50}])
    assert r["applied"] == [] and "full" in r["errors"][0]
    assert store.read("memory") == ""


def test_history_records_changes_and_restore(tmp_path: Path):
    store = make_store(tmp_path)
    store.apply_ops([{"action": "add", "target": "user", "content": "likes dark mode"}])
    store.apply_ops([{"action": "add", "target": "user", "content": "speaks German"}])
    hist = store.history("user")
    assert len(hist) == 2
    assert hist[0]["content"].strip() == "likes dark mode"  # newest first: snapshot before adding 2nd
    store.restore_history(hist[0]["id"])
    assert store.entries("user") == ["likes dark mode"]


def test_unknown_target_and_bad_action(tmp_path: Path):
    store = make_store(tmp_path)
    r = store.apply_ops([{"action": "add", "target": "nope", "content": "x"}, {"action": "frobnicate", "target": "memory"}])
    assert len(r["errors"]) == 2
