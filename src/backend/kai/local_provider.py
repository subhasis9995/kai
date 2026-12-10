"""Provider `local`: run GGUF files directly with a managed llama.cpp server, no Ollama.

Same interface as OllamaProvider, so roles, fit, Test, Delete and Unload work unchanged. One shared runtime per
app home (models dir + runtime installer + llama-server manager) so the web app never starts two servers.
Async-native; public methods are `@aio.dual` / `@aio.dual_stream` for not-yet-migrated sync callers."""
from dataclasses import dataclass
from pathlib import Path

import httpx

from . import aio, net
from .config import Config
from .downloader import DownloadError
from .hardware import detect_hardware
from .llama_server import LlamaServer
from .llamacpp import RuntimeInstaller
from .llm import aiter_any, aw
from .local_models import LocalModels
from .paths import state_dir
from .providers import ModelInfo, OpenAICompatProvider, ProviderError

_ERRORS = (RuntimeError, ValueError, FileNotFoundError, LookupError, DownloadError, OSError)


@dataclass
class LocalRuntime:
    models: LocalModels
    installer: RuntimeInstaller
    server: LlamaServer


_RUNTIMES: dict[str, LocalRuntime] = {}


def get_local_runtime(cfg: Config) -> LocalRuntime:
    key = str(Path(cfg.home).resolve())
    if key not in _RUNTIMES:
        home = state_dir(cfg.home)
        models = LocalModels(home / "models")   # no client: downloads use their own redirect-following client
        installer = RuntimeInstaller(home / "runtime", None, hw_fn=detect_hardware)
        server = LlamaServer(installer.binary_path, models, home / "data" / "llama-server.log")
        _RUNTIMES[key] = LocalRuntime(models, installer, server)
    return _RUNTIMES[key]


class LocalProvider:
    id = "local"
    kind = "local"

    def __init__(self, models: LocalModels, server: LlamaServer, installer: RuntimeInstaller,
                 client: httpx.AsyncClient | None = None):
        self.models, self.server, self.installer = models, server, installer
        self._client = client

    @property
    def client(self) -> httpx.AsyncClient:
        return self._client or net.client()

    @staticmethod
    def _err(e: Exception) -> ProviderError:
        """Engine / model-library failure -> ProviderError; keeps the retryable flag of typed errors."""
        return ProviderError(str(e), retryable=bool(getattr(e, "retryable", False)), cause=e)

    # ---------------------------------------------------------------- status
    @aio.dual
    async def health(self) -> dict:
        st = self.installer.status()
        if not st["installed"]:
            return {"ok": False, "detail": "llama.cpp runtime not installed (Models -> Direct engine)"}
        return {"ok": True, "detail": f"llama.cpp {st['tag']} ({st['variant']})"}

    @aio.dual
    async def list_models(self) -> list[ModelInfo]:
        running = (await aw(self.server.status())).get("model")
        return [ModelInfo(name=m["name"], size_bytes=m["size_bytes"], quant=m["quant"], provider=self.id,
                          loaded=m["name"] == running) for m in self.models.list()]

    @aio.dual
    async def show(self, model: str) -> dict:
        return {"capabilities": ["completion", "tools"], "details": {}, "context_length": None}

    @aio.dual
    async def ps(self):
        return []

    # ------------------------------------------------------------- inference
    async def _oai(self, model: str) -> OpenAICompatProvider:
        try:
            base = await aw(self.server.ensure(model))   # starts / swaps the server on demand (may take a while)
        except _ERRORS as e:
            raise self._err(e) from e
        return OpenAICompatProvider(self.id, f"{base}/v1", client=self._client)

    @aio.dual
    async def chat(self, model, messages, options=None) -> str:
        return await (await self._oai(model)).chat(model, messages, options)

    @aio.dual
    async def chat_raw(self, model, messages, options=None, tools=None) -> dict:
        raw = await (await self._oai(model)).chat_raw(model, messages, options, tools)
        t = raw.get("timings") or {}
        if t.get("predicted_n") and t.get("predicted_ms"):       # same fields the Test button reads from Ollama
            raw["eval_count"], raw["eval_duration"] = t["predicted_n"], int(t["predicted_ms"] * 1e6)
        return raw

    @aio.dual_stream
    async def stream(self, model, messages, options=None):
        src = aiter_any((await self._oai(model)).stream(model, messages, options))
        try:
            async for piece in src:
                yield piece
        finally:
            await src.aclose()

    @aio.dual
    async def embed(self, model, text):
        raise ProviderError("embeddings are not supported by the direct engine yet (use Ollama for the embeddings role)",
                            retryable=False)

    # ------------------------------------------------------------ management
    @aio.dual_stream
    async def pull(self, model: str):
        """Dispatch: runtime:<variant> | ollama-import:<name> | hf.co/<owner>/<repo>:<QUANT>. Closing the generator
        closes the underlying download (partial files are kept for resume)."""
        if model.startswith("runtime:") and len(model) > len("runtime:"):
            gen = self.installer.install(model[len("runtime:"):])
        elif model.startswith("ollama-import:") and len(model) > len("ollama-import:"):
            gen = self.models.import_ollama(model[len("ollama-import:"):])
        elif model.startswith("hf.co/"):
            gen = self.models.download_hf(model)
        else:
            raise ProviderError(f"unsupported source: {model!r} (use runtime:<variant>, ollama-import:<name> "
                                "or hf.co/<owner>/<repo>:<QUANT>)", retryable=False)
        src = aiter_any(gen)
        try:
            async for ev in src:
                yield ev
        except ProviderError:
            raise
        except _ERRORS as e:
            raise self._err(e) from e
        finally:
            await src.aclose()

    @aio.dual
    async def delete(self, model: str):
        try:
            if (await aw(self.server.status())).get("model") == model:
                await aw(self.server.stop())
            await aio.run_blocking(self.models.delete, model)
        except FileNotFoundError as e:
            raise ProviderError(f"delete failed: HTTP 404 {e}", retryable=False, cause=e) from e
        except _ERRORS as e:
            raise self._err(e) from e

    @aio.dual
    async def unload(self, model: str):
        if (await aw(self.server.status())).get("model") == model:
            await aw(self.server.stop())
