"""Settings, secrets, and presets."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from salfa.config import SettingsError, SettingsManager
from salfa.paths import Paths
from salfa.presets import PRESETS, PRESETS_BY_ID


def test_defaults_and_roundtrip(home: Path):
    paths = Paths(home=home).ensure()
    sm = SettingsManager(paths)
    sm.load()
    assert sm.settings.agent.approval_mode == "auto"
    assert sm.settings.learning.mode == "auto"
    assert sm.settings.memory.memory_char_limit == 2200
    assert paths.config.exists()
    assert sm.settings.model.provider is None


def test_patch_replaces_provider_map_and_keeps_other_settings(home: Path):
    paths = Paths(home=home).ensure()
    sm = SettingsManager(paths)
    sm.load()
    sm.load()
    sm.patch({"providers": {"p1": {"name": "P1", "type": "mock", "models": [{"id": "m1"}]}}, "agent": {"max_steps": 7}})
    assert list(sm.settings.providers) == ["p1"]
    assert sm.settings.agent.max_steps == 7
    # replacing providers removes missing entries entirely
    sm.patch({"providers": {"p2": {"name": "P2", "type": "mock", "models": [{"id": "m2"}]}}})
    assert list(sm.settings.providers) == ["p2"]
    assert sm.settings.agent.max_steps == 7
    # nested patch merges
    sm.patch({"agent": {"compaction": {"auto_threshold": 0.5}}})
    assert sm.settings.agent.compaction.auto_threshold == 0.5
    assert sm.settings.agent.compaction.keep_recent_tokens == 100_000


def test_literal_api_key_is_moved_to_env_and_masked(home: Path):
    paths = Paths(home=home).ensure()
    sm = SettingsManager(paths)
    sm.load()
    sm.patch({"providers": {"acme": {"name": "Acme", "type": "openai_chat", "base_url": "https://x/v1", "api_key": "sk-secret-123456789", "models": [{"id": "m"}]}}})
    assert sm.settings.providers["acme"].api_key == "${SALFA_ACME_API_KEY}"
    env_text = paths.env_file.read_text()
    assert "SALFA_ACME_API_KEY=sk-secret-123456789" in env_text
    exported = sm.export()
    assert exported["providers"]["acme"]["api_key"] == ""
    assert exported["providers"]["acme"]["api_key_set"] is True
    assert exported["providers"]["acme"]["api_key_hint"] == "6789"
    assert "sk-secret" not in str(exported)


def test_patch_with_masked_provider_keeps_existing_key(home: Path):
    paths = Paths(home=home).ensure()
    sm = SettingsManager(paths)
    sm.load()
    sm.patch({"providers": {"acme": {"name": "Acme", "type": "openai_chat", "api_key": "sk-1111111111", "models": [{"id": "m"}]}}})
    exported = sm.export()
    # GUI round-trip: send exported providers back with a change
    providers = exported["providers"]
    providers["acme"]["name"] = "Acme 2"
    sm.patch({"providers": providers})
    assert sm.settings.providers["acme"].name == "Acme 2"
    assert sm.resolve_secret(sm.settings.providers["acme"].api_key) == "sk-1111111111"


def test_invalid_settings_raise(home: Path):
    paths = Paths(home=home).ensure()
    sm = SettingsManager(paths)
    sm.load()
    with pytest.raises(SettingsError):
        sm.patch({"agent": {"approval_mode": "bogus"}})


def test_default_model_prefers_settings_then_first_usable(home: Path):
    paths = Paths(home=home).ensure()
    sm = SettingsManager(paths)
    sm.load()
    sm.patch({"providers": {"p": {"name": "P", "type": "mock", "models": [{"id": "m1"}, {"id": "m2"}]}}})
    assert sm.default_model() == ("p", "m1")
    sm.patch({"model": {"provider": "p", "model": "m2"}})
    assert sm.default_model() == ("p", "m2")


def test_presets_include_commandcode_and_deepseek():
    ids = {p["id"] for p in PRESETS}
    assert {"commandcode", "deepseek", "openrouter", "anthropic", "openai", "ollama", "custom"} <= ids
    cc = PRESETS_BY_ID["commandcode"]
    assert cc["base_url"] == "https://api.commandcode.ai/provider/v1"
    assert any(m["id"] == "deepseek/deepseek-v4.1-flash" for m in cc["models"])
    assert PRESETS_BY_ID["deepseek"]["models"][0]["context_window"] == 1_000_000


def test_token_is_stable(home: Path):
    paths = Paths(home=home).ensure()
    sm = SettingsManager(paths)
    t1 = sm.token()
    assert len(t1) > 20
    assert sm.token() == t1
