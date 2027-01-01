"""Provider layer: wire conversion, DeepSeek quirks, SSE parsing, error classes."""

from __future__ import annotations

import json

import httpx
import pytest

from conftest import sse_bytes as _sse
from salfa.providers.anthropic import AnthropicClient, build_body as anthropic_body, to_anthropic_messages
from salfa.providers.base import (
    ChatRequest,
    ProviderConfig,
    ProviderError,
    compute_cost,
    normalize_openai_usage,
    resolve_reasoning_mode,
)
from salfa.providers.openai_compat import (
    MAX_REASONING_REPLAY_CHARS,
    OpenAICompatClient,
    build_body,
    clip_reasoning_for_replay,
    effort_for,
    to_wire_messages,
)


def make_cfg(**kw) -> ProviderConfig:
    models = [{"id": "deepseek-flash", "context_window": 1_000_000, "max_tokens": 65_536, "reasoning_mode": "deepseek"}]
    base = dict(id="p", name="TestProvider", type="openai_chat", base_url="https://api.example.com/v1", api_key="k", models=models)
    base.update(kw)
    return ProviderConfig(**base)


def req(**kw) -> ChatRequest:
    base = dict(
        system="SYS",
        messages=[
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "", "reasoning": "thinking...", "tool_calls": [{"id": "c1", "name": "shell", "arguments": '{"command":"ls"}'}]},
            {"role": "tool", "content": "file.txt", "tool_call_id": "c1", "tool_name": "shell"},
            {"role": "assistant", "content": "done"},
        ],
        tools=[{"type": "function", "function": {"name": "shell", "description": "run", "parameters": {"type": "object", "properties": {}}}}],
    )
    base.update(kw)
    return ChatRequest(**base)


def test_reasoning_mode_resolution():
    assert resolve_reasoning_mode("openai_chat", "deepseek/deepseek-v4.1-flash", "auto") == "deepseek"
    assert resolve_reasoning_mode("openai_chat", "deepseek-flash", "auto") == "deepseek"
    assert resolve_reasoning_mode("openai_chat", "gpt-5.4", "auto") == "openai"
    assert resolve_reasoning_mode("openai_chat", "llama-3", "auto") == "none"
    assert resolve_reasoning_mode("anthropic", "claude", "deepseek") == "deepseek"
    assert resolve_reasoning_mode("mock", "anything", "auto") == "none"


def test_wire_messages_echo_reasoning_only_with_tools():
    msgs = to_wire_messages(req(), reasoning_passthrough=True)
    assert msgs[0] == {"role": "system", "content": "SYS"}
    asst = msgs[2]
    assert asst["role"] == "assistant" and asst["content"] == ""
    assert asst["tool_calls"][0]["function"]["name"] == "shell"
    assert asst["tool_calls"][0]["function"]["arguments"] == '{"command":"ls"}'
    assert asst["reasoning_content"] == "thinking..."
    assert msgs[3] == {"role": "tool", "tool_call_id": "c1", "content": "file.txt"}
    # no tools in request → reasoning is not echoed
    no_tools = to_wire_messages(req(tools=[]), reasoning_passthrough=True)
    assert "reasoning_content" not in no_tools[2]
    # non-deepseek passthrough disabled
    assert "reasoning_content" not in to_wire_messages(req(), reasoning_passthrough=False)[2]
    # replayed reasoning is never empty (DeepSeek v4 rejects empty reasoning_content)
    missing = to_wire_messages(req(messages=[{"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "shell", "arguments": "{}"}]}]), reasoning_passthrough=True)
    assert missing[-1]["reasoning_content"] == " "


def test_wire_messages_clip_long_reasoning_for_replay():
    long_reasoning = "PLAN-HEAD-" + ("reasoning " * 1000) + "-CONCLUSION-TAIL"
    msgs = to_wire_messages(
        req(messages=[{"role": "assistant", "content": "", "reasoning": long_reasoning, "tool_calls": [{"id": "c1", "name": "shell", "arguments": "{}"}]}]),
        reasoning_passthrough=True,
    )
    wire_reasoning = msgs[-1]["reasoning_content"]
    assert len(wire_reasoning) <= MAX_REASONING_REPLAY_CHARS + len("\n…[reasoning truncated]…\n")
    assert wire_reasoning.startswith("PLAN-HEAD-")
    assert wire_reasoning.endswith("-CONCLUSION-TAIL")
    assert "…[reasoning truncated]…" in wire_reasoning
    # deterministic / prefix-cache stable: same stored text -> identical wire bytes
    assert clip_reasoning_for_replay(long_reasoning) == wire_reasoning
    # original message dict is untouched (full reasoning remains available for UI/storage)
    original = req(messages=[{"role": "assistant", "content": "", "reasoning": long_reasoning, "tool_calls": [{"id": "c1", "name": "shell", "arguments": "{}"}]}])
    to_wire_messages(original, reasoning_passthrough=True)
    assert original.messages[0]["reasoning"] == long_reasoning
    # short reasoning is preserved verbatim
    assert clip_reasoning_for_replay("short thought") == "short thought"


def test_build_body_deepseek_effort_and_temperature():
    cfg = make_cfg(extra_body={"user": "salfa"})
    model = {"id": "deepseek-flash", "max_tokens": 65_536, "reasoning_mode": "deepseek"}
    body = build_body(cfg, model, req(effort="high", temperature=0.2))
    assert body["model"] == "deepseek-flash"
    assert body["stream"] is True and body["stream_options"] == {"include_usage": True}
    assert body["reasoning_effort"] == "high"
    assert body["max_tokens"] == 65_536
    assert "temperature" not in body  # thinking mode ignores temperature
    assert body["user"] == "salfa"
    # off → thinking disabled via extra body
    off = build_body(cfg, model, req(effort="off"))
    assert off["thinking"] == {"type": "disabled"} and "reasoning_effort" not in off
    # medium maps to high for deepseek; max passes through
    assert build_body(cfg, model, req(effort="medium"))["reasoning_effort"] == "high"
    assert build_body(cfg, model, req(effort="max"))["reasoning_effort"] == "max"
    # non-reasoning model keeps temperature and sends no reasoning params
    plain = build_body(make_cfg(), {"id": "llama", "reasoning_mode": "none"}, req(effort="high", temperature=0.2))
    assert plain["temperature"] == 0.2 and "reasoning_effort" not in plain


def test_build_body_custom_max_tokens_param():
    cfg = make_cfg(max_tokens_param="max_completion_tokens")
    model = {"id": "gpt-5.4", "max_tokens": 1000, "reasoning_mode": "openai"}
    body = build_body(cfg, model, req(effort="max"))
    assert body["max_completion_tokens"] == 1000 and "max_tokens" not in body
    assert body["reasoning_effort"] == "high"


def test_effort_for_unknown():
    assert effort_for("none", "high") == {}
    assert effort_for("openai", "off") == {}
    assert effort_for("openai", "low") == {"reasoning_effort": "low"}


def test_normalize_usage_and_cost():
    u = normalize_openai_usage({"prompt_tokens": 1000, "completion_tokens": 100, "prompt_cache_hit_tokens": 900, "prompt_cache_miss_tokens": 100})
    assert u == {"input_tokens": 1000, "cached_tokens": 900, "output_tokens": 100, "reasoning_tokens": 0}
    u2 = normalize_openai_usage({"prompt_tokens": 500, "completion_tokens": 10, "prompt_tokens_details": {"cached_tokens": 400}, "completion_tokens_details": {"reasoning_tokens": 7}})
    assert u2["cached_tokens"] == 400 and u2["reasoning_tokens"] == 7
    model = {"pricing": {"input_per_m": 0.3, "cached_input_per_m": 0.006, "output_per_m": 1.2}}
    cost = compute_cost(model, {"input_tokens": 1_000_000, "cached_tokens": 999_000, "output_tokens": 100_000})
    assert cost == pytest.approx(0.001 * 0.3 + 0.999 * 0.006 + 0.1 * 1.2)
    assert compute_cost(None, u) == 0.0


async def test_openai_compat_stream_parses_reasoning_tool_calls_usage():
    chunks = [
        {"choices": [{"delta": {"reasoning_content": "Let me "}}]},
        {"choices": [{"delta": {"reasoning_content": "think."}}]},
        {"choices": [{"delta": {"content": "Hel"}}]},
        {"choices": [{"delta": {"content": "lo"}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_a", "function": {"name": "shell", "arguments": "{\"command\":"}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "\"ls\"}"}}]}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"prompt_tokens": 1200, "completion_tokens": 30, "prompt_cache_hit_tokens": 1100, "prompt_cache_miss_tokens": 100}},
        "[DONE]",
    ]
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, content=_sse(chunks), headers={"content-type": "text/event-stream"})

    client = OpenAICompatClient(make_cfg(), transport=httpx.MockTransport(handler))
    model = {"id": "deepseek-flash", "max_tokens": 4096, "reasoning_mode": "deepseek"}
    events = [ev async for ev in client.stream_chat(model, req(effort="low"))]
    text = "".join(e["text"] for e in events if e["type"] == "text")
    reasoning = "".join(e["text"] for e in events if e["type"] == "reasoning")
    done = [e for e in events if e["type"] == "done"][0]
    assert captured["url"] == "https://api.example.com/v1/chat/completions"
    assert captured["auth"] == "Bearer k"
    assert captured["body"]["reasoning_effort"] == "low"
    assert text == "Hello" and reasoning == "Let me think."
    assert done["finish_reason"] == "tool_calls"
    assert done["tool_calls"] == [{"id": "call_a", "name": "shell", "arguments": '{"command":"ls"}'}]
    assert done["usage"] == {"input_tokens": 1200, "cached_tokens": 1100, "output_tokens": 30, "reasoning_tokens": 0}


async def test_openai_compat_error_statuses():
    def handler_401(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "bad key"}})

    client = OpenAICompatClient(make_cfg(), transport=httpx.MockTransport(handler_401))
    with pytest.raises(ProviderError) as ei:
        [ev async for ev in client.stream_chat({"id": "m", "reasoning_mode": "none"}, req())]
    assert ei.value.code == "auth" and "Authentication failed" in ei.value.message

    def handler_ctx(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"message": "This model's maximum context length is 128000 tokens"}})

    client = OpenAICompatClient(make_cfg(), transport=httpx.MockTransport(handler_ctx))
    with pytest.raises(ProviderError) as ei:
        [ev async for ev in client.stream_chat({"id": "m", "reasoning_mode": "none"}, req())]
    assert ei.value.code == "context_length"

    def handler_429(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"message": "slow down"}})

    client = OpenAICompatClient(make_cfg(), transport=httpx.MockTransport(handler_429))
    with pytest.raises(ProviderError) as ei:
        [ev async for ev in client.stream_chat({"id": "m", "reasoning_mode": "none"}, req())]
    assert ei.value.code == "rate_limit" and ei.value.retryable


def test_anthropic_message_conversion_and_cache_markers():
    body = anthropic_body({"id": "claude", "max_tokens": 8192}, req())
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert body["tools"][-1]["cache_control"] == {"type": "ephemeral"}
    roles = [m["role"] for m in body["messages"]]
    # user, assistant(tool_use), user(tool_result), assistant(text)
    assert roles == ["user", "assistant", "user", "assistant"]
    assert body["messages"][1]["content"][0]["type"] == "tool_use"
    assert body["messages"][1]["content"][0]["input"] == {"command": "ls"}
    assert body["messages"][2]["content"][0]["type"] == "tool_result"
    assert body["messages"][-1]["content"][-1]["cache_control"] == {"type": "ephemeral"}
    assert len(to_anthropic_messages(req())) == 4


async def test_anthropic_stream_parses_events():
    events = [
        {"type": "message_start", "message": {"usage": {"input_tokens": 10, "cache_read_input_tokens": 500, "cache_creation_input_tokens": 24}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hi "}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "there"}},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "tu_1", "name": "shell"}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "{\"command\":\"pwd\"}"}},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 44}},
        {"type": "message_stop"},
    ]
    payload = "\n".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n" for e in events).encode()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("x-api-key") == "k"
        return httpx.Response(200, content=payload, headers={"content-type": "text/event-stream"})

    cfg = ProviderConfig(id="a", name="Anthropic", type="anthropic", base_url="https://api.anthropic.com", api_key="k", models=[])
    client = AnthropicClient(cfg, transport=httpx.MockTransport(handler))
    got = [ev async for ev in client.stream_chat({"id": "claude", "max_tokens": 100}, req(tools=[]))]
    done = [e for e in got if e["type"] == "done"][0]
    assert "".join(e["text"] for e in got if e["type"] == "text") == "Hi there"
    assert done["tool_calls"] == [{"id": "tu_1", "name": "shell", "arguments": '{"command":"pwd"}'}]
    assert done["finish_reason"] == "tool_calls"
    assert done["usage"] == {"input_tokens": 534, "cached_tokens": 500, "output_tokens": 44, "reasoning_tokens": 0}
