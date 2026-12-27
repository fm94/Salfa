"""Auxiliary model routing: title, compaction, reflection (each overridable in settings)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .config import SettingsManager
from .providers.base import ChatRequest, ProviderConfig, ProviderError
from .providers.registry import get_client

AUX_PURPOSES = ("title", "compaction", "reflection")


@dataclass
class AuxTarget:
    purpose: str
    provider_id: str
    model_id: str
    provider: ProviderConfig
    model: dict[str, Any]
    effort: str | None


def resolve_aux(settings: SettingsManager, purpose: str, task: dict[str, Any] | None = None) -> AuxTarget | None:
    """Resolve which provider/model an auxiliary purpose should use.

    An explicit ``auxiliary.<purpose>.provider/model`` wins; otherwise the task's own
    provider/model is used (Hermes-style "follow main" default).
    """
    st = settings.settings
    aux = getattr(st.auxiliary, purpose, None)
    if aux is None or not aux.enabled:
        return None
    if aux.provider and aux.model:
        cfg = settings.get_provider_config(aux.provider)
        if cfg is not None:
            model = cfg.model(aux.model)
            if model is not None:
                return AuxTarget(purpose, aux.provider, aux.model, cfg, model, aux.reasoning_effort)
    if task and task.get("provider_id") and task.get("model"):
        cfg = settings.get_provider_config(task["provider_id"])
        if cfg is not None:
            model = cfg.model(task["model"])
            if model is not None:
                effort = aux.reasoning_effort if aux.reasoning_effort is not None else task.get("reasoning_effort")
                return AuxTarget(purpose, task["provider_id"], task["model"], cfg, model, effort)
    return None


async def aux_complete(
    settings: SettingsManager,
    purpose: str,
    task: dict[str, Any] | None,
    *,
    system: str,
    user_text: str,
    max_tokens: int | None = None,
    capture: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run one auxiliary completion. Raises ProviderError when unavailable/failed."""
    target = resolve_aux(settings, purpose, task)
    if target is None:
        raise ProviderError(f"No model is configured for auxiliary task '{purpose}'.", code="no_model")
    if capture is not None:
        capture["provider_id"] = target.provider_id
        capture["model"] = target.model_id
    client = get_client(target.provider)
    req = ChatRequest(
        system=system,
        messages=[{"role": "user", "content": user_text}],
        tools=[],
        effort=target.effort,
        max_tokens=max_tokens if max_tokens is not None else min(int(target.model.get("max_tokens") or 4096), 8192),
        purpose=purpose,
    )
    out = await client.complete(target.model, req, capture=capture)
    out["provider_id"] = target.provider_id
    out["model_id"] = target.model_id
    return out
