"""Settings, secrets, and presets."""

from __future__ import annotations

from pathlib import Path

import pytest

from salfa.config import SettingsError, SettingsManager
from salfa.paths import Paths
from salfa.presets import PRESETS, PRESETS_BY_ID

import yaml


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


def test_presets_include_commandcode_with_zdr_and_no_deepseek_endpoint():
    ids = {p["id"] for p in PRESETS}
    assert {"commandcode", "openrouter", "anthropic", "openai", "ollama", "custom"} <= ids
    # The standalone DeepSeek endpoint preset was removed (DeepSeek models stay available
    # through CommandCode or a Custom OpenAI-compatible provider).
    assert "deepseek" not in ids
    cc = PRESETS_BY_ID["commandcode"]
    assert cc["base_url"] == "https://api.commandcode.ai/provider/v1"
    assert any(m["id"] == "deepseek/deepseek-v4.1-flash" for m in cc["models"])
    # ZDR is on by default for CommandCode: the x-cmd-zdr: 1 header ships with the preset.
    assert cc["extra_headers"] == {"x-cmd-zdr": "1"}


def test_load_migrates_commandcode_zdr_header_once(home: Path):
    paths = Paths(home=home).ensure()
    paths.config.write_text(
        "providers:\n"
        "  commandcode:\n"
        "    name: CommandCode\n"
        "    type: openai_chat\n"
        "    base_url: https://api.commandcode.ai/provider/v1\n"
        "    models: [{id: deepseek/deepseek-v4.1-flash}]\n"
        "  cc-alt:\n"
        "    name: CC alt\n"
        "    type: openai_chat\n"
        "    base_url: https://gateway.commandcode.ai/v1\n"
        "    models: [{id: m1}]\n"
        "  cc-existing:\n"
        "    name: CC existing\n"
        "    type: openai_chat\n"
        "    base_url: https://api.commandcode.ai/provider/v1\n"
        "    extra_headers: {X-CMD-ZDR: '0'}\n"
        "    models: [{id: m1}]\n"
        "  other:\n"
        "    name: Other\n"
        "    type: openai_chat\n"
        "    base_url: https://api.example.com/v1\n"
        "    models: [{id: m1}]\n",
        encoding="utf-8",
    )
    sm = SettingsManager(paths)
    sm.load()
    assert sm.settings.providers["commandcode"].extra_headers == {"x-cmd-zdr": "1"}
    # any *.commandcode.ai URL counts, not only the preset id
    assert sm.settings.providers["cc-alt"].extra_headers == {"x-cmd-zdr": "1"}
    # an explicitly configured header (even a different case/value) is left untouched
    assert sm.settings.providers["cc-existing"].extra_headers == {"X-CMD-ZDR": "0"}
    assert sm.settings.providers["other"].extra_headers == {}
    assert "commandcode-zdr" in sm.settings.migrations
    raw = yaml.safe_load(paths.config.read_text(encoding="utf-8"))
    assert raw["providers"]["commandcode"]["extra_headers"]["x-cmd-zdr"] == "1"
    # one-shot: removing the header afterwards is respected on the next load
    sm.settings.providers["commandcode"].extra_headers = {}
    sm.save()
    sm2 = SettingsManager(paths)
    sm2.load()
    assert "x-cmd-zdr" not in (sm2.settings.providers["commandcode"].extra_headers or {})


def test_token_is_stable(home: Path):
    paths = Paths(home=home).ensure()
    sm = SettingsManager(paths)
    t1 = sm.token()
    assert len(t1) > 20
    assert sm.token() == t1


def test_default_status_bar_has_cache_state_after_cache(home: Path):
    paths = Paths(home=home).ensure()
    sm = SettingsManager(paths)
    sm.load()
    bar = sm.settings.ui.status_bar
    assert "cache_state" in bar
    assert bar.index("cache_state") == bar.index("cache") + 1


def test_cache_state_segment_migration_adds_once_and_respects_removal(home: Path):
    from salfa.config import MIGRATION_CACHE_STATE_SEGMENT

    paths = Paths(home=home).ensure()
    paths.config.write_text(
        yaml.safe_dump({
            "migrations": ["commandcode-zdr"],
            "ui": {"status_bar": ["status", "model", "cache", "cost", "latency"]},
        }),
        encoding="utf-8",
    )
    sm = SettingsManager(paths)
    sm.load()
    assert sm.settings.ui.status_bar == ["status", "branches", "model", "cache", "cache_state", "cost", "latency"]
    assert MIGRATION_CACHE_STATE_SEGMENT in sm.settings.migrations
    # one-shot: removing the segment afterwards is respected on the next load
    sm.settings.ui.status_bar = ["status", "model", "cache", "cost"]
    sm.save()
    sm2 = SettingsManager(paths)
    sm2.load()
    assert sm2.settings.ui.status_bar == ["status", "model", "cache", "cost"]


def test_cache_state_migration_skips_bars_without_cache_segment(home: Path):
    paths = Paths(home=home).ensure()
    paths.config.write_text(
        yaml.safe_dump({"migrations": ["commandcode-zdr"], "ui": {"status_bar": ["status", "tokens"]}}),
        encoding="utf-8",
    )
    sm = SettingsManager(paths)
    sm.load()
    assert sm.settings.ui.status_bar == ["status", "branches", "tokens"]
    assert "cache-state-segment" in sm.settings.migrations


def test_status_bar_backend_segment_is_dropped(home: Path):
    from salfa.config import MIGRATION_DROP_STATUSBAR_BACKEND

    paths = Paths(home=home).ensure()
    paths.config.write_text(
        yaml.safe_dump({
            "migrations": ["cache-state-segment", "commandcode-zdr"],
            "ui": {"status_bar": ["status", "model", "backend", "cost"]},
        }),
        encoding="utf-8",
    )
    sm = SettingsManager(paths)
    sm.load()
    assert sm.settings.ui.status_bar == ["status", "branches", "model", "cost"]
    assert MIGRATION_DROP_STATUSBAR_BACKEND in sm.settings.migrations
    assert "backend" not in sm.settings.model_dump()["ui"]["status_bar"]
