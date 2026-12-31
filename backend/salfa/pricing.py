"""Per-model pricing catalog (models.dev) for providers that don't report per-request cost.

GitHub Copilot reports the USD cost of every call on its responses
(``copilot_usage.total_nano_aiu``), so its cost is exact and comes straight from the API.
CommandCode does **not** put a cost on responses — its CLI estimates each request from the
model catalog on https://models.dev/api.json (provider key ``commandcode``), cached for 24 h.
Salfa does the same: a compact copy of the relevant providers' rates is cached in
``<home>/cache/models_dev.json`` and used when a model has no explicit ``pricing`` in
config.yaml. Prices are USD per million tokens.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .config import is_commandcode_provider
from .providers.base import ProviderConfig

if TYPE_CHECKING:  # httpx is imported lazily so an idle server does not load it at startup
    import httpx

logger = logging.getLogger("salfa.pricing")

MODELS_DEV_URL = "https://models.dev/api.json"
CATALOG_TTL_S = 86_400.0
# Salfa provider → models.dev provider key (only providers in scope; extend as needed).
CATALOG_PROVIDER_KEYS = {
    "commandcode": "commandcode",
    "copilot": "github-copilot",
}
RATE_KEYS = ("input", "output", "cache_read", "cache_write")


def catalog_provider_key(provider_id: str, cfg: ProviderConfig | None) -> str | None:
    """models.dev provider key for a Salfa provider config (CommandCode / GitHub Copilot)."""
    if provider_id in CATALOG_PROVIDER_KEYS:
        return CATALOG_PROVIDER_KEYS[provider_id]
    base = ((cfg.base_url if cfg else "") or "").lower()
    if is_commandcode_provider(provider_id, base):
        return "commandcode"
    if provider_id == "copilot" or "copilot" in base:
        return "github-copilot"
    return None


def compact_catalog(raw: dict[str, Any]) -> dict[str, dict[str, dict[str, float]]]:
    """Keep only the providers/models we price, with plain rate numbers (USD / 1M tokens)."""
    out: dict[str, dict[str, dict[str, float]]] = {}
    for key in sorted(set(CATALOG_PROVIDER_KEYS.values())):
        prov = raw.get(key)
        if not isinstance(prov, dict):
            continue
        models = prov.get("models")
        if not isinstance(models, dict):
            continue
        kept: dict[str, dict[str, float]] = {}
        for model_id, model in models.items():
            cost = model.get("cost") if isinstance(model, dict) else None
            if not isinstance(cost, dict):
                continue
            rates = {
                k: float(cost[k])
                for k in RATE_KEYS
                if isinstance(cost.get(k), (int, float)) and not isinstance(cost.get(k), bool)
            }
            if "input" in rates or "output" in rates:
                kept[str(model_id)] = rates
        if kept:
            out[key] = kept
    return out


def to_salfa_pricing(rates: dict[str, float]) -> dict[str, float]:
    """models.dev cost rates → Salfa model ``pricing`` (per million tokens)."""
    pricing: dict[str, float] = {}
    if "input" in rates:
        pricing["input_per_m"] = rates["input"]
    if "output" in rates:
        pricing["output_per_m"] = rates["output"]
    if "cache_read" in rates:
        pricing["cached_input_per_m"] = rates["cache_read"]
    if "cache_write" in rates:
        pricing["cache_write_per_m"] = rates["cache_write"]
    return pricing


class PricingCatalog:
    """Cached compact view of models.dev pricing for the providers we support."""

    def __init__(self, path: Path, *, ttl_s: float = CATALOG_TTL_S) -> None:
        self.path = path
        self.ttl_s = ttl_s
        self._providers: dict[str, dict[str, dict[str, float]]] | None = None
        self._fetched_at: float = 0.0
        self._loaded = False
        self._lock = asyncio.Lock()
        self._last_attempt = 0.0

    # --- cache file --------------------------------------------------------
    def load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            providers = data.get("providers") if isinstance(data, dict) else None
            fetched = data.get("fetched_at") if isinstance(data, dict) else None
            if isinstance(providers, dict):
                self._providers = providers
                self._fetched_at = float(fetched or 0.0)
        except FileNotFoundError:
            pass
        except Exception as exc:  # noqa: BLE001
            logger.debug("pricing catalog cache unreadable: %s", exc)

    def stale(self, now: float | None = None) -> bool:
        self.load()
        if self._providers is None:
            return True
        return (now if now is not None else time.time()) - self._fetched_at >= self.ttl_s

    def save(self, providers: dict[str, dict[str, dict[str, float]]], *, now: float | None = None) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        payload = {"fetched_at": now if now is not None else time.time(), "providers": providers}
        tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        tmp.replace(self.path)
        self._providers = providers
        self._fetched_at = payload["fetched_at"]

    # --- lookups -----------------------------------------------------------
    def lookup(self, provider_key: str, model_id: str) -> dict[str, float] | None:
        self.load()
        rates = ((self._providers or {}).get(provider_key) or {}).get(model_id)
        return to_salfa_pricing(rates) if isinstance(rates, dict) and rates else None

    def pricing_for(self, provider_id: str, cfg: ProviderConfig | None, model_id: str) -> dict[str, float] | None:
        key = catalog_provider_key(provider_id, cfg)
        if not key or not model_id:
            return None
        return self.lookup(key, model_id)

    # --- refresh -----------------------------------------------------------
    async def refresh(self, *, client: httpx.AsyncClient | None = None) -> bool:
        """Fetch models.dev and rewrite the compact cache. Never raises; keeps the old cache on failure."""
        import httpx

        from .tls import httpx_verify

        try:
            if client is None:
                async with httpx.AsyncClient(timeout=20.0, verify=httpx_verify()) as c:
                    resp = await c.get(MODELS_DEV_URL, headers={"Accept": "application/json"})
            else:
                resp = await client.get(MODELS_DEV_URL, headers={"Accept": "application/json"})
            if resp.status_code != 200:
                logger.debug("pricing catalog fetch failed: HTTP %s", resp.status_code)
                return False
            raw = resp.json()
            if not isinstance(raw, dict):
                return False
            providers = compact_catalog(raw)
            if not providers:
                return False
            self.save(providers)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.debug("pricing catalog refresh failed: %s", exc)
            return False

    async def ensure_fresh(self) -> None:
        """Refresh once when stale; concurrent/near-simultaneous callers coalesce."""
        async with self._lock:
            if not self.stale():
                return
            now = time.time()
            if now - self._last_attempt < 60.0:  # don't hammer models.dev after a failure
                return
            self._last_attempt = now
            await self.refresh()
