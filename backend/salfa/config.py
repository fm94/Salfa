"""Salfa settings: typed schema, YAML persistence, secret handling.

Settings live in ``<SALFA_HOME>/config.yaml`` (no secrets) and API keys live in
``<SALFA_HOME>/.env`` referenced as ``${VAR}`` from the provider entry.
"""

from __future__ import annotations

import copy
import os
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .paths import Paths
from .util import (
    atomic_write_text,
    env_ref,
    new_id,
    parse_env_ref,
    read_env_file,
    write_env_var,
)

if TYPE_CHECKING:
    from .providers.base import ProviderConfig


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


# ---------------------------------------------------------------------------
# Models & providers
# ---------------------------------------------------------------------------

class Pricing(_Model):
    input_per_m: float = 0.0
    cached_input_per_m: float = 0.0
    output_per_m: float = 0.0


class ModelSpec(_Model):
    id: str
    context_window: int = 128_000
    max_tokens: int = 32_000
    reasoning: Literal["auto", "deepseek", "openai", "none"] = "auto"
    # Copilot models advertise which endpoint family serves them ("chat", "responses"
    # or "messages"); stored at discovery time so requests use the right route.
    api: str = ""
    pricing: Pricing | None = None


class ProviderSettings(_Model):
    name: str = ""
    type: Literal["openai_chat", "anthropic", "mock", "copilot"] = "openai_chat"
    base_url: str = ""
    api_key: str = ""  # literal, "${ENV_VAR}", or empty
    models: list[ModelSpec] = Field(default_factory=list)
    extra_headers: dict[str, str] = Field(default_factory=dict)
    extra_body: dict[str, Any] = Field(default_factory=dict)
    timeout_s: float = 600.0
    max_tokens_param: str = "max_tokens"
    enabled: bool = True


class AuxTask(_Model):
    """Per-purpose model override. ``provider``/``model`` None = follow the task's model."""

    enabled: bool = True
    provider: str | None = None
    model: str | None = None
    reasoning_effort: str | None = None  # None = provider default


class AuxSettings(_Model):
    title: AuxTask = Field(default_factory=lambda: AuxTask(reasoning_effort="off"))
    compaction: AuxTask = Field(default_factory=lambda: AuxTask(reasoning_effort="low"))
    reflection: AuxTask = Field(default_factory=lambda: AuxTask(reasoning_effort="low"))
    vision: AuxTask = Field(default_factory=lambda: AuxTask(reasoning_effort="low"))


# ---------------------------------------------------------------------------
# Agent defaults
# ---------------------------------------------------------------------------

class CompactionSettings(_Model):
    enabled: bool = True
    auto_threshold: float = 0.85
    keep_recent_tokens: int = 100_000
    summary_max_tokens: int = 4000


class ShellSettings(_Model):
    timeout_s: int = 120
    max_output_chars: int = 30_000


class WebSettings(_Model):
    """Free web access tools: web_search (ddgs / SearXNG) and web_extract (httpx + readable markdown)."""

    enabled: bool = True
    search_backend: Literal["auto", "ddgs", "searxng"] = "auto"  # auto = ddgs, fall back to SearXNG if configured
    searxng_url: str = ""                      # e.g. http://localhost:8080 (its JSON API must be enabled)
    search_engines: str = "auto"               # ddgs backend: "auto" or comma list (brave, duckduckgo, startpage, yahoo, mojeek, wikipedia)
    region: str = "us-en"                      # ddgs region (e.g. de-de, uk-en)
    safesearch: Literal["on", "moderate", "off"] = "moderate"
    max_results: int = 8                       # default web_search result count (clamped 1..20)
    timeout_s: int = 20                        # per HTTP request / search budget
    extract_max_chars: int = 15_000            # default per-page char budget for web_extract
    allow_private_urls: bool = False           # SSRF guard off for localhost/LAN pages (metadata endpoints stay blocked)


class AgentSettings(_Model):
    max_steps: int = 100
    reasoning_effort: str | None = None  # off|low|high|max|None(provider default)
    approval_mode: Literal["ask", "auto", "yolo"] = "auto"
    send_mode: Literal["queue", "steer"] = "queue"
    # After editing code, a turn that ends without a fresh passing test/build/lint run gets one
    # reminder to verify before finishing (see TaskSession._maybe_verify_nudge).
    verify_nudge: bool = True
    compaction: CompactionSettings = Field(default_factory=CompactionSettings)
    shell: ShellSettings = Field(default_factory=ShellSettings)


class SubagentsSettings(_Model):
    """Subagent delegation: fresh isolated conversations with bounded parallel fan-out."""

    enabled: bool = True
    max_parallel: int = Field(default=3, ge=1, le=10)  # concurrent subagents per task step (max 10)


class ApprovalRule(_Model):
    tool: str
    prefix: str | None = None  # e.g. shell command prefix "npm test"
    exact: bool = False  # "Always allow" on a shell command stores the exact command, not a widening prefix


class ApprovalsSettings(_Model):
    rules: list[ApprovalRule] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Learning, memory, skills, standards
# ---------------------------------------------------------------------------

class LearningSettings(_Model):
    # Learning/reflection only runs when the user asks (task header button / `salfa learn`).
    # mode controls what that explicit run does with its proposals.
    mode: Literal["auto", "suggest", "off"] = "auto"
    max_writes_per_task: int = 8


class MemorySettings(_Model):
    enabled: bool = True
    memory_char_limit: int = 2200
    user_char_limit: int = 1375
    refresh: Literal["next_task", "new_epoch"] = "next_task"


class SkillsSettings(_Model):
    enabled: bool = True
    disabled: list[str] = Field(default_factory=list)
    max_index_items: int = 40
    index_desc_limit: int = 160


class StandardsSettings(_Model):
    enabled: bool = True
    files: list[str] = Field(default_factory=lambda: ["AGENTS.md", "CLAUDE.md", "GEMINI.md", ".cursorrules", "SOUL.md"])
    max_chars_per_file: int = 12_000
    max_total_chars: int = 30_000


QUICK_CHAT_PROMPT_DEFAULT = (
    "You are Salfa in quick-chat mode: a concise, helpful assistant. "
    "You have no files and no project workspace in this conversation, but you can search the web with the `web_search` tool "
    "and read pages with `web_extract` (free, no API keys) — use them when the answer depends on current or external information "
    "and mention the URLs you relied on. Answer directly from the conversation and your knowledge otherwise. "
    "Say so plainly if something needs a real project task (with files and tools) to be done."
)
# The pre-web-tools default; configs still carrying it verbatim are upgraded on load.
OLD_QUICK_CHAT_PROMPT = (
    "You are Salfa in quick-chat mode: a concise, helpful assistant. "
    "You have no tools, no files and no project workspace in this conversation — answer directly from the conversation and your knowledge. "
    "Say so plainly if something needs a real project task (with files and tools) to be done."
)


class ContextSettings(_Model):
    """What gets injected into a task's system prompt (Settings → Context)."""

    identity: bool = True            # "You are Salfa, an agentic assistant…"
    agent_profile: bool = True       # agent name / description / soul
    rules: bool = True               # operating rules block
    environment: bool = True         # OS, shell, date/time, git branch
    location: bool = True            # working directory + workspace folders + host
    standards: bool = True           # AGENTS.md / CLAUDE.md … (still gated by standards.enabled)
    memory: bool = True              # working memory + user profile snapshot
    skills: bool = True              # skill index (still gated by skills.enabled)
    custom_instructions: str = ""    # free text appended to every task's system prompt
    quick_chat_prompt: str = QUICK_CHAT_PROMPT_DEFAULT


# ---------------------------------------------------------------------------
# Debug (request/response capture for the Debug tab)
# ---------------------------------------------------------------------------


class DebugSettings(_Model):
    """Capture every model request and its raw response so they can be inspected in the GUI."""

    enabled: bool = False
    max_entries: int = 30       # kept per task (oldest pruned)
    max_chars: int = 400_000    # cap per stored request/response JSON payload


class STTSettings(_Model):
    """Local dictation in the composer (TinyASR English model, runs in the UI worker)."""

    enabled: bool = True
    language: Literal["en"] = "en"  # English only for now


# ---------------------------------------------------------------------------
# MCP servers
# ---------------------------------------------------------------------------

class MCPServerSettings(_Model):
    name: str = ""
    enabled: bool = True
    transport: Literal["stdio", "http"] = "stdio"
    command: str = ""
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: str = ""
    headers: dict[str, str] = Field(default_factory=dict)
    timeout_s: int = 60


# ---------------------------------------------------------------------------
# UI + server
# ---------------------------------------------------------------------------

DEFAULT_STATUS_ITEMS = ["status", "branches", "model", "context", "tokens", "cache", "cache_state", "cost", "latency"]


class UISettings(_Model):
    theme: Literal["dark", "light"] = "dark"
    accent: str = "indigo"
    density: Literal["comfortable", "compact"] = "comfortable"
    status_bar: list[str] = Field(default_factory=lambda: list(DEFAULT_STATUS_ITEMS))
    # Chat transcript verbosity: everything (answers + thinking + tool calls), thinking
    # (answers + collapsed thinking, tool calls hidden) or answer (final answers only).
    chat_detail: Literal["everything", "thinking", "answer"] = "everything"


class ServerSettings(_Model):
    host: str = "127.0.0.1"
    port: int = 8788
    # When bound to a non-loopback host and the machine is on a tailnet with HTTPS Certificates
    # enabled, automatically publish the trusted https://<node>.<tailnet>.ts.net address through
    # Tailscale Serve (no per-device certificate setup). Plain HTTP remains the default listener.
    tailscale_serve: bool = True


class UpdateSettings(_Model):
    """Self-update: git pull for checkouts, GitHub Releases for binaries / wheel installs."""

    enabled: bool = True
    repository: str = "fm94/Salfa"  # GitHub <owner>/<repo> used for release-based updates
    repo_dir: str = ""  # empty = auto-detect the checkout Salfa is running from
    remote: str = "origin"
    branch: str = ""  # empty = current branch
    install_command: str = ""  # empty = auto (editable install of backend/)
    build_command: str = ""  # empty = auto (npm install && npm run build in frontend/)
    restart: bool = True  # restart the backend after a successful update
    auto_check: bool = True  # check for updates in the background at most once a day
    last_update_at: float | None = None


class ModelDefaults(_Model):
    provider: str | None = None
    model: str | None = None


class Settings(_Model):
    server: ServerSettings = Field(default_factory=ServerSettings)
    model: ModelDefaults = Field(default_factory=ModelDefaults)
    auxiliary: AuxSettings = Field(default_factory=AuxSettings)
    providers: dict[str, ProviderSettings] = Field(default_factory=dict)
    agent: AgentSettings = Field(default_factory=AgentSettings)
    subagents: SubagentsSettings = Field(default_factory=SubagentsSettings)
    approvals: ApprovalsSettings = Field(default_factory=ApprovalsSettings)
    learning: LearningSettings = Field(default_factory=LearningSettings)
    memory: MemorySettings = Field(default_factory=MemorySettings)
    skills: SkillsSettings = Field(default_factory=SkillsSettings)
    standards: StandardsSettings = Field(default_factory=StandardsSettings)
    context: ContextSettings = Field(default_factory=ContextSettings)
    web: WebSettings = Field(default_factory=WebSettings)
    debug: DebugSettings = Field(default_factory=DebugSettings)
    stt: STTSettings = Field(default_factory=STTSettings)
    mcp_servers: dict[str, MCPServerSettings] = Field(default_factory=dict)
    ui: UISettings = Field(default_factory=UISettings)
    update: UpdateSettings = Field(default_factory=UpdateSettings)
    migrations: list[str] = Field(default_factory=list)  # one-shot config migrations already applied


# CommandCode's Provider API enforces zero data retention (no prompt/completion storage,
# no training) when a request carries `x-cmd-zdr: 1`. Requests then route only to
# ZDR-capable upstreams (or fail with 422 cmd_zdr_no_providers). The preset sets the header
# by default and existing CommandCode providers receive it once via the migration below.
ZDR_HEADER = "x-cmd-zdr"
ZDR_HEADER_VALUE = "1"
MIGRATION_COMMANDCODE_ZDR = "commandcode-zdr"
# Adds the `cache_state` (cold / hot) segment right after `cache` to existing status bars.
MIGRATION_CACHE_STATE_SEGMENT = "cache-state-segment"
# The backend switcher moved to the sidebar chip only; drop the status-bar segment everywhere.
MIGRATION_DROP_STATUSBAR_BACKEND = "drop-statusbar-backend"
# Adds the workspace branch dropdown after the status segment for existing status bars.
MIGRATION_BRANCHES_SEGMENT = "branches-status-segment"
# Reflection is manual-only now (button / CLI); existing trigger settings are dropped.
MIGRATION_LEARNING_MANUAL_ONLY = "learning-manual-only"


def is_commandcode_provider(provider_id: str, base_url: str | None) -> bool:
    """True for CommandCode's gateway: preset id ``commandcode`` or any *.commandcode.ai URL."""
    if (provider_id or "").strip().lower() == "commandcode":
        return True
    try:
        host = (urlparse(base_url or "").hostname or "").lower()
    except ValueError:
        return False
    return host == "commandcode.ai" or host.endswith(".commandcode.ai")


# ---------------------------------------------------------------------------
# Deep merge
# ---------------------------------------------------------------------------

def deep_merge(base: Any, patch: Any) -> Any:
    if isinstance(base, dict) and isinstance(patch, dict):
        out = dict(base)
        for k, v in patch.items():
            out[k] = deep_merge(base.get(k), v) if k in base else v
        return out
    return copy.deepcopy(patch)


# Keys whose values are collections of independent entities: replace wholesale.
_REPLACE_KEYS = {"providers", "mcp_servers"}


class SettingsError(Exception):
    pass


class SettingsManager:
    def __init__(self, paths: Paths):
        self.paths = paths
        self.settings: Settings = Settings()
        self._env_cache: dict[str, str] = {}

    # --- lifecycle -------------------------------------------------------
    def load(self) -> Settings:
        paths = self.paths.ensure()
        self._env_cache = read_env_file(paths.env_file)
        # Secrets loaded from .env are resolved on demand (resolve_secret / sm.env) and are NOT
        # copied into os.environ: child processes (shell, MCP servers, custom tools, web worker)
        # must not inherit every provider key just by being spawned by Salfa.
        if paths.env_file.exists():
            try:
                os.chmod(paths.env_file, 0o600)
            except OSError:
                pass
        if paths.config.exists():
            legacy_chat_key = False
            try:
                raw = yaml.safe_load(paths.config.read_text(encoding="utf-8")) or {}
            except yaml.YAMLError as exc:  # pragma: no cover - corrupted file path
                raise SettingsError(f"config.yaml is not valid YAML: {exc}") from exc
            if isinstance(raw, dict) and "chat" in raw:
                # Complex chats were removed; drop the obsolete `chat` section on next save.
                raw.pop("chat", None)
                legacy_chat_key = True
            try:
                self.settings = Settings.model_validate(raw)
            except ValidationError as exc:
                raise SettingsError(f"config.yaml is invalid: {exc}") from exc
        else:
            self.settings = Settings()
            self.save()
            legacy_chat_key = False
        # Upgrade configs that still hold the pre-web-tools quick-chat prompt verbatim.
        changed = legacy_chat_key
        if str(self.settings.context.quick_chat_prompt or "").strip() == OLD_QUICK_CHAT_PROMPT:
            self.settings.context.quick_chat_prompt = QUICK_CHAT_PROMPT_DEFAULT
            changed = True
        if self._migrate():
            changed = True
        if changed:
            self.save()
        return self.settings

    def _migrate(self) -> bool:
        """Apply one-shot migrations to an existing config. Returns True when it changed."""
        done = set(self.settings.migrations or [])
        changed = False
        if MIGRATION_CACHE_STATE_SEGMENT not in done:
            bar = list(self.settings.ui.status_bar or [])
            if "cache" in bar and "cache_state" not in bar:
                bar.insert(bar.index("cache") + 1, "cache_state")
                self.settings.ui.status_bar = bar
            self.settings.migrations = [*self.settings.migrations, MIGRATION_CACHE_STATE_SEGMENT]
            changed = True
        if MIGRATION_DROP_STATUSBAR_BACKEND not in done:
            bar = [seg for seg in (self.settings.ui.status_bar or []) if seg != "backend"]
            self.settings.ui.status_bar = bar
            self.settings.migrations = [*self.settings.migrations, MIGRATION_DROP_STATUSBAR_BACKEND]
            changed = True
        if MIGRATION_BRANCHES_SEGMENT not in done:
            bar = list(self.settings.ui.status_bar or [])
            if "branches" not in bar:
                if "status" in bar:
                    bar.insert(bar.index("status") + 1, "branches")
                else:
                    bar.insert(0, "branches")
                self.settings.ui.status_bar = bar
            self.settings.migrations = [*self.settings.migrations, MIGRATION_BRANCHES_SEGMENT]
            changed = True
        if MIGRATION_LEARNING_MANUAL_ONLY not in done:
            # The old `learning.trigger` field is ignored by the schema; saving the migrated
            # config removes it. Reflection is only ever triggered explicitly now.
            self.settings.migrations = [*self.settings.migrations, MIGRATION_LEARNING_MANUAL_ONLY]
            changed = True
        if MIGRATION_COMMANDCODE_ZDR not in done:
            for pid, prov in self.settings.providers.items():
                if not is_commandcode_provider(pid, prov.base_url):
                    continue
                headers = dict(prov.extra_headers or {})
                if any(k.lower() == ZDR_HEADER for k in headers):
                    continue
                headers[ZDR_HEADER] = ZDR_HEADER_VALUE
                prov.extra_headers = headers
                changed = True
            self.settings.migrations = [*self.settings.migrations, MIGRATION_COMMANDCODE_ZDR]
            changed = True
        return changed

    def save(self) -> None:
        data = self.settings.model_dump(mode="json")
        text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False)
        header = "# Salfa settings. Secrets belong in .env (referenced as ${VAR}).\n"
        atomic_write_text(self.paths.config, header + text)

    # --- secrets ---------------------------------------------------------
    def env(self) -> dict[str, str]:
        # The .env file is authoritative so a freshly saved secret wins over a stale process env.
        return {**{k: v for k, v in os.environ.items() if k in self._env_cache}, **read_env_file(self.paths.env_file)}

    def resolve_secret(self, value: str | None) -> str:
        """Resolve a config value that may be a literal or ``${VAR}`` reference."""
        if not value:
            return ""
        var = parse_env_ref(value)
        if not var:
            return value
        # re-read .env so keys saved through the GUI apply immediately
        env_file = read_env_file(self.paths.env_file)
        if var in env_file:
            return env_file[var]
        return os.environ.get(var, "")

    def _store_secret(self, env_var: str, value: str) -> None:
        write_env_var(self.paths.env_file, env_var, value)
        self._env_cache[env_var] = value

    # --- patching --------------------------------------------------------
    def patch(self, patch: dict[str, Any]) -> Settings:
        """Apply a partial update (as sent by the GUI) and persist it."""
        patch = _prepare_patch(patch)
        current = self.settings.model_dump(mode="json")
        merged = dict(current)
        for key, value in patch.items():
            if key in _REPLACE_KEYS:
                merged[key] = value
            else:
                merged[key] = deep_merge(current.get(key), value) if key in current else value
        # Providers sent by the GUI omit the secret field when it is unchanged — carry it over.
        if isinstance(merged.get("providers"), dict):
            for pid, prov in merged["providers"].items():
                if isinstance(prov, dict) and "api_key" not in prov:
                    old = current.get("providers", {}).get(pid) or {}
                    prov["api_key"] = old.get("api_key", "")
        try:
            new_settings = Settings.model_validate(merged)
        except ValidationError as exc:
            raise SettingsError(str(exc)) from exc

        # Persist any new literal provider API keys into .env
        for pid, prov in new_settings.providers.items():
            raw_key = prov.api_key or ""
            if raw_key and not parse_env_ref(raw_key):
                env_var = f"SALFA_{_env_slug(pid)}_API_KEY"
                self._store_secret(env_var, raw_key)
                prov.api_key = env_ref(env_var)
        self.settings = new_settings
        self.save()
        return self.settings

    # --- export for the GUI ----------------------------------------------
    def export(self) -> dict[str, Any]:
        data = self.settings.model_dump(mode="json")
        for _pid, prov in data.get("providers", {}).items():
            raw = prov.get("api_key") or ""
            var = parse_env_ref(raw)
            secret = self.resolve_secret(raw)
            prov["api_key"] = ""
            prov["api_key_set"] = bool(secret)
            prov["api_key_env"] = var or ""
            prov["api_key_hint"] = (secret[-4:] if secret and len(secret) >= 8 else "")
        data["home"] = str(self.paths.home)
        return data

    # --- helpers ---------------------------------------------------------
    def provider(self, provider_id: str) -> ProviderSettings | None:
        return self.settings.providers.get(provider_id)

    def get_provider_config(self, provider_id: str) -> ProviderConfig | None:
        """Resolve a provider (with secrets) into a runtime config object."""
        from .providers.base import ProviderConfig, resolve_reasoning_mode  # local import: avoid cycle

        ps = self.settings.providers.get(provider_id)
        if not ps:
            return None
        models = []
        for m in ps.models:
            models.append(
                {
                    **m.model_dump(mode="json"),
                    "reasoning_mode": resolve_reasoning_mode(ps.type, m.id, m.reasoning),
                }
            )
        cfg = ProviderConfig(
            id=provider_id or "unknown",
            name=ps.name or provider_id,
            type=ps.type,
            base_url=ps.base_url,
            api_key=self.resolve_secret(ps.api_key),
            models=models,
            extra_headers=dict(ps.extra_headers),
            extra_body=dict(ps.extra_body),
            timeout_s=ps.timeout_s,
            max_tokens_param=ps.max_tokens_param,
            enabled=ps.enabled,
        )
        return cfg

    def default_model(self) -> tuple[str | None, str | None]:
        """Preferred default (provider, model): settings.model, else first usable."""
        s = self.settings
        if s.model.provider and s.model.model:
            prov = s.providers.get(s.model.provider)
            if prov and any(m.id == s.model.model for m in prov.models):
                return s.model.provider, s.model.model
        for pid, prov in s.providers.items():
            if prov.enabled and prov.models:
                return pid, prov.models[0].id
        return s.model.provider, s.model.model

    # --- auth token ------------------------------------------------------
    def token(self) -> str:
        import secrets

        path = self.paths.token_file
        try:
            token = path.read_text(encoding="utf-8").strip()
            if token:
                return token
        except OSError:
            pass
        token = secrets.token_urlsafe(32)
        atomic_write_text(path, token + "\n")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return token


def _env_slug(provider_id: str) -> str:
    import re

    return re.sub(r"[^A-Za-z0-9]+", "_", provider_id).strip("_").upper() or "PROVIDER"


def _prepare_patch(patch: dict[str, Any]) -> dict[str, Any]:
    """Normalise a GUI patch: drop read-only export fields, keep secrets intact."""
    patch = copy.deepcopy(patch or {})
    for key in ("home",):
        patch.pop(key, None)
    providers = patch.get("providers")
    if isinstance(providers, dict):
        for pid, prov in providers.items():
            if not isinstance(prov, dict):
                raise SettingsError(f"provider {pid!r} must be an object")
            hint_fields = ("api_key_set", "api_key_env", "api_key_hint")
            for f in hint_fields:
                prov.pop(f, None)
            # Empty api_key from the GUI means "unchanged" (GET never returns secrets).
            # The sentinel "__clear__" removes the stored key (e.g. Copilot sign-out).
            if prov.get("api_key") == "__clear__":
                prov["api_key"] = ""
            elif prov.get("api_key") in ("", None) and "api_key" in prov:
                prov.pop("api_key")
            prov.setdefault("name", pid)
    return patch


__all__ = [
    "AgentSettings",
    "ApprovalRule",
    "ApprovalsSettings",
    "AuxSettings",
    "AuxTask",
    "CompactionSettings",
    "ContextSettings",
    "LearningSettings",
    "MCPServerSettings",
    "MemorySettings",
    "ModelSpec",
    "Pricing",
    "ProviderSettings",
    "Settings",
    "SettingsError",
    "SettingsManager",
    "ShellSettings",
    "SkillsSettings",
    "StandardsSettings",
    "UISettings",
    "deep_merge",
    "new_id",
]
