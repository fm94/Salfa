"""Cost tracking: provider-reported USD cost parsing, model pricing, models.dev catalog pricing."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from conftest import build_runtime, wait_until
from salfa.pricing import (
    PricingCatalog,
    catalog_provider_key,
    compact_catalog,
    to_salfa_pricing,
)
from salfa.providers.base import (
    ChatRequest,
    ProviderConfig,
    copilot_cost_usd,
    extract_copilot_cost,
    normalize_openai_usage,
    reported_cost_usd,
)
from salfa.providers.openai_compat import OpenAICompatClient


def test_usage_cost_extraction():
    assert reported_cost_usd({"prompt_tokens": 1, "cost": 0.0123}) == pytest.approx(0.0123)
    assert reported_cost_usd({"total_cost": 1.5}) == pytest.approx(1.5)
    assert reported_cost_usd({"cost_usd": 0.2}) == pytest.approx(0.2)
    assert reported_cost_usd({"cost_details": {"upstream_inference_cost": 0.03}}) == pytest.approx(0.03)
    assert reported_cost_usd({"prompt_tokens": 5}) is None
    assert reported_cost_usd(None) is None
    u = normalize_openai_usage({"prompt_tokens": 10, "completion_tokens": 2, "cost": 0.5})
    assert u["cost_usd"] == pytest.approx(0.5) and u["input_tokens"] == 10
    # no cost field → no extra key (historical usage shape unchanged)
    assert "cost_usd" not in normalize_openai_usage({"prompt_tokens": 10})


def test_copilot_cost_conversion_and_extraction():
    # 1 AIU = US$0.01; nano AIU = 1e-9 AIU → 1e11 nano AIU per USD
    assert copilot_cost_usd(22_225_000) == pytest.approx(0.00022225)
    assert extract_copilot_cost({"copilot_usage": {"total_nano_aiu": 24_117_500}}) == pytest.approx(0.000241175)
    assert extract_copilot_cost({"usage": {"copilot_usage": {"total_nano_aiu": 100_000_000_000}}}) == pytest.approx(1.0)
    assert extract_copilot_cost({"usage": {"prompt_tokens": 1}}) is None
    assert extract_copilot_cost({"copilot_usage": {"total_nano_aiu": "nope"}}) is None
    assert extract_copilot_cost(None) is None


def _sse(events: list[dict | str]) -> bytes:
    lines = []
    for ev in events:
        lines.append("data: " + (ev if isinstance(ev, str) else json.dumps(ev)))
        lines.append("")
    return ("\n".join(lines) + "\n").encode()


def _cfg() -> ProviderConfig:
    return ProviderConfig(
        id="cc", name="CommandCode", type="openai_chat",
        base_url="https://api.commandcode.ai/provider/v1", api_key="k",
        models=[{"id": "m", "context_window": 1000, "max_tokens": 100, "reasoning_mode": "none"}],
    )


def _req() -> ChatRequest:
    return ChatRequest(system="S", messages=[{"role": "user", "content": "hi"}], tools=[])


async def _done_usage(chunks: list[dict]) -> dict:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_sse([*chunks, "[DONE]"]), headers={"content-type": "text/event-stream"})

    client = OpenAICompatClient(_cfg(), transport=httpx.MockTransport(handler))
    events = [ev async for ev in client.stream_chat({"id": "m", "reasoning_mode": "none"}, _req())]
    return [e for e in events if e["type"] == "done"][0]["usage"]


async def test_openai_client_keeps_gateway_reported_cost():
    usage = await _done_usage([
        {"choices": [{"delta": {"content": "ok"}}]},
        {"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 5, "cost": 0.0021}},
    ])
    assert usage["input_tokens"] == 100 and usage["output_tokens"] == 5
    assert usage["cost_usd"] == pytest.approx(0.0021)


async def test_openai_client_reads_copilot_usage_total_nano_aiu():
    usage = await _done_usage([
        {"choices": [{"delta": {"content": "ok"}}]},
        {"choices": [], "usage": {"prompt_tokens": 200, "completion_tokens": 7}, "copilot_usage": {"total_nano_aiu": 30_000_000}},
    ])
    # 30M nano AIU = 0.03 AIU = $0.0003 (realistic size: 24.1M nano AIU ≈ 0.024 AIU)
    assert usage["cost_usd"] == pytest.approx(0.0003)
    assert usage["input_tokens"] == 200


async def test_record_usage_prefers_provider_reported_cost_over_pricing(home):
    rt = build_runtime(home)
    task = rt.create_task(kind="quick")
    model = {"pricing": {"input_per_m": 100.0, "output_per_m": 100.0}}
    rt.record_usage(task, {"input_tokens": 1000, "cached_tokens": 0, "output_tokens": 100, "reasoning_tokens": 0, "cost_usd": 0.042}, latency_ms=10, model=model)
    t = rt.db.get_task(task["id"])
    assert t["cost_usd"] == pytest.approx(0.042)  # not the $0.11 pricing would give
    assert t["last_usage"]["cost_source"] == "provider"
    assert t["last_usage"]["cost_usd"] == pytest.approx(0.042)


async def test_record_usage_estimates_from_pricing_without_reported_cost(home):
    rt = build_runtime(home)
    task = rt.create_task(kind="quick")
    model = {"pricing": {"input_per_m": 2.0, "cached_input_per_m": 0.5, "output_per_m": 4.0}}
    rt.record_usage(task, {"input_tokens": 1_500_000, "cached_tokens": 500_000, "output_tokens": 100_000, "reasoning_tokens": 0}, latency_ms=1, model=model)
    t = rt.db.get_task(task["id"])
    assert t["cost_usd"] == pytest.approx(1.0 * 2.0 + 0.5 * 0.5 + 0.1 * 4.0)
    assert t["last_usage"]["cost_source"] == "pricing"


def test_compact_catalog_keeps_only_supported_providers_with_rates():
    raw = {
        "commandcode": {"models": {
            "deepseek/deepseek-v4.1-flash": {"cost": {"input": 0.15, "output": 0.6, "cache_read": 0.003}},
            "no-price": {"name": "x"},
        }},
        "github-copilot": {"models": {"gpt-x": {"cost": {"input": 1, "output": 5, "cache_read": 0.05, "cache_write": 1.25}}}},
        "openai": {"models": {"gpt": {"cost": {"input": 2, "output": 8}}}},
    }
    cat = compact_catalog(raw)
    assert set(cat) == {"commandcode", "github-copilot"}
    assert cat["commandcode"]["deepseek/deepseek-v4.1-flash"] == {"input": 0.15, "output": 0.6, "cache_read": 0.003}
    assert "no-price" not in cat["commandcode"]
    assert "openai" not in cat
    assert to_salfa_pricing(cat["github-copilot"]["gpt-x"]) == {
        "input_per_m": 1.0, "output_per_m": 5.0, "cached_input_per_m": 0.05, "cache_write_per_m": 1.25,
    }


def test_pricing_catalog_save_lookup_ttl_and_provider_keys(tmp_path):
    path = tmp_path / "models_dev.json"
    cat = PricingCatalog(path)
    assert cat.stale() is True
    assert cat.pricing_for("commandcode", None, "m") is None
    cat.save({"commandcode": {"deepseek/deepseek-v4.1-flash": {"input": 0.15, "output": 0.6, "cache_read": 0.003}}}, now=1000.0)

    again = PricingCatalog(path, ttl_s=100.0)
    assert again.stale(now=1050.0) is False
    assert again.stale(now=1200.0) is True
    assert again.lookup("commandcode", "deepseek/deepseek-v4.1-flash") == {
        "input_per_m": 0.15, "output_per_m": 0.6, "cached_input_per_m": 0.003,
    }
    # model without cache_read → only input/output keys (compute_cost falls back to input for cache)
    cat.save({"commandcode": {"m": {"input": 0.5, "output": 1.5}}}, now=1000.0)
    assert PricingCatalog(path).lookup("commandcode", "m") == {"input_per_m": 0.5, "output_per_m": 1.5}

    def prov(pid: str, url: str) -> ProviderConfig:
        return ProviderConfig(id=pid, name=pid, type="openai_chat", base_url=url, api_key="k", models=[])

    assert catalog_provider_key("commandcode", prov("commandcode", "https://api.commandcode.ai/provider/v1")) == "commandcode"
    assert catalog_provider_key("my-cc", prov("my-cc", "https://api.commandcode.ai/provider/v1")) == "commandcode"
    assert catalog_provider_key("copilot", prov("copilot", "https://api.githubcopilot.com")) == "github-copilot"
    assert catalog_provider_key("openai", prov("openai", "https://api.openai.com/v1")) is None


async def test_pricing_catalog_refresh_fetches_models_dev_and_compacts(tmp_path, monkeypatch: pytest.MonkeyPatch):
    seen: dict = {}
    raw = {"commandcode": {"models": {"m": {"cost": {"input": 0.5, "output": 1.5}}}}, "github-copilot": {"models": {}}}

    class FakeResp:
        status_code = 200

        def json(self):
            return raw

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, headers=None):
            seen["url"] = url
            return FakeResp()

    monkeypatch.setattr("salfa.pricing.httpx.AsyncClient", FakeClient)
    cat = PricingCatalog(tmp_path / "models_dev.json")
    assert await cat.refresh() is True
    assert seen["url"] == "https://models.dev/api.json"
    data = json.loads((tmp_path / "models_dev.json").read_text(encoding="utf-8"))
    assert data["providers"]["commandcode"]["m"] == {"input": 0.5, "output": 1.5}
    assert cat.stale() is False
    # a fresh cache is not fetched again
    seen.clear()
    await cat.ensure_fresh()
    assert seen == {}


async def test_pricing_catalog_refresh_failure_keeps_old_cache(tmp_path, monkeypatch: pytest.MonkeyPatch):
    path = tmp_path / "models_dev.json"
    PricingCatalog(path).save({"commandcode": {"m": {"input": 1.0, "output": 2.0}}}, now=0.0)

    class BoomClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            raise httpx.ConnectError("offline")

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr("salfa.pricing.httpx.AsyncClient", BoomClient)
    cat = PricingCatalog(path)
    assert cat.stale() is True
    assert await cat.refresh() is False
    assert cat.lookup("commandcode", "m") == {"input_per_m": 1.0, "output_per_m": 2.0}


async def test_record_usage_uses_catalog_pricing_for_commandcode(home):
    rt = build_runtime(home)
    rt.sm.patch({"providers": {
        "commandcode": {
            "name": "CommandCode", "type": "openai_chat",
            "base_url": "https://api.commandcode.ai/provider/v1", "api_key": "k",
            "models": [{"id": "deepseek/deepseek-v4.1-flash"}],
        },
    }})
    rt.pricing_catalog.save({"commandcode": {"deepseek/deepseek-v4.1-flash": {"input": 0.15, "output": 0.6, "cache_read": 0.003}}})
    task = rt.create_task(kind="quick", provider_id="commandcode", model="deepseek/deepseek-v4.1-flash")
    model = {"id": "deepseek/deepseek-v4.1-flash"}  # no explicit pricing in config.yaml
    rt.record_usage(task, {"input_tokens": 1_000_000, "cached_tokens": 500_000, "output_tokens": 100_000, "reasoning_tokens": 0}, latency_ms=5, model=model)
    t = rt.db.get_task(task["id"])
    assert t["cost_usd"] == pytest.approx(0.5 * 0.15 + 0.5 * 0.003 + 0.1 * 0.6)
    assert t["last_usage"]["cost_source"] == "catalog"
    # provider-reported cost still wins over the catalog
    task = rt.db.get_task(task["id"])
    rt.record_usage(task, {"input_tokens": 100, "cached_tokens": 0, "output_tokens": 10, "reasoning_tokens": 0, "cost_usd": 0.02}, latency_ms=5, model=model)
    t = rt.db.get_task(task["id"])
    assert t["cost_usd"] == pytest.approx(0.5 * 0.15 + 0.5 * 0.003 + 0.1 * 0.6 + 0.02)
    assert t["last_usage"]["cost_source"] == "provider"


async def test_ensure_pricing_catalog_skips_models_with_explicit_pricing_or_other_providers(home):
    rt = build_runtime(home)
    rt.sm.patch({"providers": {
        "commandcode": {
            "name": "CommandCode", "type": "openai_chat",
            "base_url": "https://api.commandcode.ai/provider/v1", "api_key": "k",
            "models": [
                {"id": "plain"},
                {"id": "priced", "pricing": {"input_per_m": 1.0, "output_per_m": 2.0}},
            ],
        },
    }})
    calls: list[str] = []
    async def spy(*a, **kw):
        calls.append("refresh")
        rt.pricing_catalog.save({"commandcode": {"plain": {"input": 1.0, "output": 2.0}}})
        return True

    rt.pricing_catalog.refresh = spy  # type: ignore[method-assign]
    # non-catalog provider (mock) → no refresh
    rt.ensure_pricing_catalog({"provider_id": "mock", "model": "mock-1"})
    # model with explicit pricing in config.yaml → no refresh
    rt.ensure_pricing_catalog({"provider_id": "commandcode", "model": "priced"})
    assert not rt._bg and calls == []
    # CommandCode model without pricing on a stale cache → background refresh
    rt.ensure_pricing_catalog({"provider_id": "commandcode", "model": "plain"})
    assert len(rt._bg) == 1
    await asyncio.gather(*list(rt._bg))
    assert calls == ["refresh"]
    # the catalog is now fresh → a second call schedules nothing new
    rt.ensure_pricing_catalog({"provider_id": "commandcode", "model": "plain"})
    await asyncio.sleep(0)
    assert calls == ["refresh"]


async def test_quick_chat_created_without_title_gets_auto_title(home):
    rt = build_runtime(home)
    task = rt.create_task(kind="quick")
    assert task["title"] == "Quick chat" and task["title_source"] == "auto"
    await rt.send_message(task["id"], "hello quick world")
    updated = await wait_until(lambda: (rt.db.get_task(task["id"]) or {}).get("title") == "Mock: hello quick world")
    assert updated is True
    t = rt.db.get_task(task["id"])
    assert t["title_source"] == "auto"
