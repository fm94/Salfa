"""Built-in provider presets — one click to add a provider (key still required)."""

from __future__ import annotations

from typing import Any

PRESETS: list[dict[str, Any]] = [
    {
        "id": "commandcode",
        "name": "CommandCode",
        "type": "openai_chat",
        "base_url": "https://api.commandcode.ai/provider/v1",
        "api_key_env": "COMMANDCODE_API_KEY",
        "description": "CommandCode gateway (OpenAI-compatible). DeepSeek V4.1 Flash lives here.",
        "docs": "https://commandcode.ai",
        "models": [
            {"id": "deepseek/deepseek-v4.1-flash", "context_window": 1_000_000, "max_tokens": 65_536, "reasoning": "auto"},
        ],
    },
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "type": "openai_chat",
        "base_url": "https://api.deepseek.com",
        "api_key_env": "DEEPSEEK_API_KEY",
        "description": "DeepSeek platform API. `deepseek-flash` is V4.1-Flash: 1M context, automatic prefix cache.",
        "docs": "https://platform.deepseek.com",
        "models": [
            {
                "id": "deepseek-flash",
                "context_window": 1_000_000,
                "max_tokens": 65_536,
                "reasoning": "deepseek",
                "pricing": {"input_per_m": 0.3, "cached_input_per_m": 0.006, "output_per_m": 1.2},
            },
        ],
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "type": "openai_chat",
        "base_url": "https://openrouter.ai/api/v1",
        "api_key_env": "OPENROUTER_API_KEY",
        "description": "One key for hundreds of models (OpenAI-compatible).",
        "docs": "https://openrouter.ai/keys",
        "models": [],
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "type": "openai_chat",
        "base_url": "https://api.openai.com/v1",
        "api_key_env": "OPENAI_API_KEY",
        "description": "OpenAI API.",
        "docs": "https://platform.openai.com/api-keys",
        "models": [{"id": "gpt-5.4", "context_window": 400_000, "max_tokens": 64_000, "reasoning": "openai"}],
        "max_tokens_param": "max_completion_tokens",
    },
    {
        "id": "anthropic",
        "name": "Anthropic",
        "type": "anthropic",
        "base_url": "https://api.anthropic.com",
        "api_key_env": "ANTHROPIC_API_KEY",
        "description": "Claude models via the native Anthropic Messages API (prompt-cache markers supported).",
        "docs": "https://console.anthropic.com/settings/keys",
        "models": [{"id": "claude-opus-4.6", "context_window": 200_000, "max_tokens": 32_000, "reasoning": "none"}],
    },
    {
        "id": "gemini",
        "name": "Google Gemini",
        "type": "openai_chat",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "api_key_env": "GEMINI_API_KEY",
        "description": "Gemini through its OpenAI-compatible endpoint.",
        "docs": "https://aistudio.google.com/apikey",
        "models": [{"id": "gemini-3.5-flash", "context_window": 1_000_000, "max_tokens": 65_536, "reasoning": "none"}],
    },
    {
        "id": "ollama",
        "name": "Ollama (local)",
        "type": "openai_chat",
        "base_url": "http://127.0.0.1:11434/v1",
        "api_key_env": "",
        "description": "Local models served by Ollama.",
        "docs": "https://ollama.com",
        "models": [],
    },
    {
        "id": "lmstudio",
        "name": "LM Studio (local)",
        "type": "openai_chat",
        "base_url": "http://127.0.0.1:1234/v1",
        "api_key_env": "",
        "description": "Local models served by LM Studio.",
        "docs": "https://lmstudio.ai",
        "models": [],
    },
    {
        "id": "custom",
        "name": "Custom (OpenAI-compatible)",
        "type": "openai_chat",
        "base_url": "",
        "api_key_env": "",
        "description": "Any OpenAI-compatible endpoint: base URL, key and model ids.",
        "docs": "",
        "models": [],
    },
]

PRESETS_BY_ID = {p["id"]: p for p in PRESETS}
