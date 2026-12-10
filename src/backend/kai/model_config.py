"""Role -> (provider, model) configuration, persisted locally in SQLite (`setting` table).

Roles are resolved at CALL time, so changing a model in the UI applies immediately, no restart.
"""
import asyncio
import logging
import re

import httpx

from . import aio
from .config import Config
from .llm import acall
from .local_provider import LocalProvider, get_local_runtime
from .providers import OllamaProvider, OpenAICompatProvider
from .store import Store

log = logging.getLogger("kai.model_config")

ROLES = {
    "router": "Decides whether each chat message is chat, a web search, or a task",
    "chat": "Answers normal conversation",
    "search": "Writes answers from web search results",
    "task_qa": "Answers questions about a specific task",
    "soft_step": "Runs simple text-only task steps",
    "agent_step": "Chooses which tool to call next",
    "vision": "Reads screenshots and images",
    "summary": "Writes the final reply when a task finishes",
    "embeddings": "Vectors for skill / semantic search",
}
# `chat_step` (chat tool-calling, _chat_agent.py) and `agent_step` (browser tool-calling,
# browser/agent.py) both route to the dedicated `agent_step` role (C-B1): picking a tool call is a
# different competence from writing prose, and deserves its own tunable model in Settings instead of
# sharing one with plain chat/summarization. `step` (orchestrator's plain-text soft task steps,
# __main__.py) is a genuinely different, non-tool-calling kind and keeps its own `soft_step` role.
KIND_TO_ROLE = {"route": "router", "chat": "chat", "answer": "search", "task_qa": "task_qa",
                "step": "soft_step", "summary": "summary", "chat_step": "agent_step",
                "agent_step": "agent_step", "assess": "chat", "query_writer": "router", "web_answer": "search",
                "contextualize": "router", "understand": "router",
                "title": "router"}   # PCH-06: chat titles - a few words, the small local model
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


class ModelConfig:
    def __init__(self, store: Store, cfg: Config, provider_factory=None, client: httpx.AsyncClient | None = None):
        self.st, self.cfg, self._factory, self._client = store, cfg, provider_factory, client
        self.on_roles_changed = None  # set by services: frees models no role uses any more
        self._cache: dict = {}
        self._sup = aio.TaskSupervisor("model-config")

    # -------------------------------------------------------------- endpoints
    def _endpoints_raw(self) -> dict:
        return self.st.get_setting("endpoints", {}) or {}

    def endpoints(self) -> list[dict]:
        """Safe view: never includes the API key."""
        return [{"name": n, "base_url": e["base_url"], "has_key": bool(e.get("api_key"))}
                for n, e in sorted(self._endpoints_raw().items())]

    def add_endpoint(self, name: str, base_url: str, api_key: str | None = None):
        if not _NAME.match(name or "") or name in ("ollama", "local"):
            raise ValueError("endpoint name must be lowercase letters, digits, - or _ and not 'ollama' or 'local'")
        if not re.match(r"^https?://", base_url or ""):
            raise ValueError("endpoint URL must start with http:// or https://")
        eps = self._endpoints_raw()
        old = eps.get(name, {})
        eps[name] = {"base_url": base_url.rstrip("/"), "api_key": api_key if api_key is not None else old.get("api_key")}
        self.st.set_setting("endpoints", eps)
        self._cache.pop(name, None)

    def remove_endpoint(self, name: str):
        eps = self._endpoints_raw()
        eps.pop(name, None)
        self.st.set_setting("endpoints", eps)
        self._cache.pop(name, None)
        roles = self.st.get_setting("roles", {}) or {}
        for role in [r for r, v in roles.items() if v.get("provider") == name]:
            roles.pop(role)  # falls back to the default model
        self.st.set_setting("roles", roles)

    # -------------------------------------------------------------- providers
    def provider(self, pid: str):
        if self._factory:
            return self._factory(pid)
        if pid in self._cache:
            return self._cache[pid]
        if pid == "ollama":
            p = OllamaProvider(self.cfg.ollama_host, client=self._client)
        elif pid == "local":
            rt = get_local_runtime(self.cfg)                  # shared per process: never two llama-servers
            p = LocalProvider(rt.models, rt.server, rt.installer)
        else:
            ep = self._endpoints_raw().get(pid)
            if not ep:
                raise ValueError(f"unknown provider: {pid}")
            p = OpenAICompatProvider(pid, ep["base_url"], api_key=ep.get("api_key"), client=self._client)
        self._cache[pid] = p
        return p

    def provider_ids(self) -> list[str]:
        return ["ollama", "local", *sorted(self._endpoints_raw())]

    # ------------------------------------------------------------------ roles
    def _default(self, role):
        if role == "embeddings":
            return {"provider": "ollama", "model": self.cfg.embed_model}
        chosen = self.st.get_setting("models.default_local") or {}
        if chosen.get("model"):
            return {"provider": chosen.get("provider", "ollama"), "model": chosen["model"]}
        return {"provider": "ollama", "model": self.cfg.local_model}

    def default_local(self) -> dict:
        return self._default("chat")

    def set_default_local(self, provider: str, model: str):
        """The simple-settings choice: ONE local model for every job. Per-job overrides (except embeddings and vision,
        which need specific kinds of model) are cleared; they stay available under Advanced."""
        if provider not in self.provider_ids():
            raise ValueError(f"unknown provider: {provider}")
        if not (model or "").strip():
            raise ValueError("model is required")
        self.st.set_setting("models.default_local", {"provider": provider, "model": model.strip()})
        saved = self.st.get_setting("roles", {}) or {}
        for role in [r for r in saved if r not in ("embeddings", "vision")]:
            saved.pop(role)
        self.st.set_setting("roles", saved)
        self._roles_changed()

    def roles(self) -> dict:
        saved = self.st.get_setting("roles", {}) or {}
        return {r: saved.get(r) or self._default(r) for r in ROLES}

    def set_role(self, role: str, provider: str, model: str):
        if role not in ROLES:
            raise ValueError(f"unknown role: {role}")
        if provider not in self.provider_ids():
            raise ValueError(f"unknown provider: {provider}")
        if not (model or "").strip():
            raise ValueError("model is required")
        saved = self.st.get_setting("roles", {}) or {}
        saved[role] = {"provider": provider, "model": model.strip()}
        self.st.set_setting("roles", saved)
        self._roles_changed()

    def reset_role(self, role: str):
        saved = self.st.get_setting("roles", {}) or {}
        saved.pop(role, None)
        self.st.set_setting("roles", saved)
        self._roles_changed()

    def _roles_changed(self):
        """Free models no role uses any more. Runs in the background so the (sync) request never waits on the engines."""
        cb = self.on_roles_changed
        if not cb:
            return

        async def go():
            try:
                await acall(cb)
            except Exception:  # noqa: BLE001 - housekeeping must never fail a settings change
                log.warning("freeing unused models failed", exc_info=True)

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            loop = aio._APP_LOOP
            if loop is not None and loop.is_running():      # sync request thread: hand over to the app loop
                asyncio.run_coroutine_threadsafe(go(), loop).add_done_callback(lambda f: f.cancelled() or f.exception())
            else:                                           # CLI / no app loop: run to completion
                aio.run_sync(go())
        else:
            self._sup.spawn(go(), "free-models")

    @staticmethod
    def same_model(a: str, b: str) -> bool:
        """'nomic-embed-text' and 'nomic-embed-text:latest' are the same Ollama model."""
        norm = lambda n: n[:-7] if n.endswith(":latest") else n  # noqa: E731
        return norm(a) == norm(b)

    def roles_using(self, provider: str, model: str) -> list[str]:
        return [r for r, v in self.roles().items() if v["provider"] == provider and self.same_model(v["model"], model)]

    def resolve(self, kind: str):
        v = self.roles()[KIND_TO_ROLE.get(kind, "chat")]
        return self.provider(v["provider"]), v["model"]
