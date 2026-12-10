"""Model providers behind one interface: Ollama (first-class) and any OpenAI-compatible server
(llama.cpp `llama-server`, LM Studio, vLLM, custom endpoints). pull/delete are Ollama-only.

Async-native. Public methods are `@aio.dual` (awaitable from async code, blocking from legacy sync threads);
`stream`/`pull` are `@aio.dual_stream`. Errors are typed (`ProviderError` is a `ProviderDown`; timeouts are
`ProviderTimeout`, code TIMEOUT, retryable)."""
import json
import logging
from dataclasses import dataclass, field

import httpx

from . import aio, net
from .errors import ProviderDown, Timeout

log = logging.getLogger("kai.providers")

KEEP_ALIVE = "10m"  # Ollama drops an idle model after this; ModelResources also frees idle ones


class ProviderError(ProviderDown):
    """A model provider failed (unreachable, HTTP error, bad payload). Retryable unless built with retryable=False."""


class ProviderTimeout(Timeout, ProviderError):
    """The provider did not answer in time (code TIMEOUT, retryable); still an `except ProviderError`."""


def _map(e: Exception, msg: str) -> ProviderError:
    """httpx failures -> typed errors (timeouts -> ProviderTimeout, everything else -> ProviderError)."""
    cls = ProviderTimeout if isinstance(e, httpx.TimeoutException) else ProviderError
    return cls(f"{msg}: {e}", cause=e)


def _http_error(msg: str, status: int) -> ProviderError:
    return ProviderError(msg, retryable=status >= 500 or status == 429)


def _json(r: httpx.Response, who: str):
    try:
        return r.json()
    except ValueError as e:
        raise ProviderError(f"{who} returned invalid JSON", retryable=False, cause=e) from e


@dataclass
class ModelInfo:
    name: str
    size_bytes: int = 0
    params: str = ""
    quant: str = ""
    family: str = ""
    provider: str = "ollama"
    loaded: bool = False
    size_vram: int = 0      # bytes of the loaded model that live on the GPU (from `ollama ps`)
    loaded_size: int = 0    # total bytes of the loaded model (weights + KV cache)
    capabilities: list = field(default_factory=list)


class OllamaProvider:
    id = "ollama"
    kind = "ollama"

    def __init__(self, host: str, client: httpx.AsyncClient | None = None, timeout: float = 600):
        self.host = host.rstrip("/")
        self._client, self.timeout = client, timeout

    @property
    def client(self) -> httpx.AsyncClient:
        """Injected client, else the shared per-loop client (never closed here)."""
        return self._client or net.client()

    # ---------------------------------------------------------------- helpers
    def _url(self, path):
        return f"{self.host}{path}"

    def _stream_timeout(self) -> httpx.Timeout:
        return httpx.Timeout(self.timeout, connect=5.0)

    async def _post(self, path, body, timeout=None):  # noqa: ASYNC109 - forwarded to the transport, not a manual deadline
        try:
            r = await self.client.post(self._url(path), json=body, timeout=timeout or self.timeout)
        except httpx.HTTPError as e:
            raise _map(e, "ollama unreachable") from e
        if r.status_code != 200:
            raise _http_error(f"ollama HTTP {r.status_code}: {r.text[:200]}", r.status_code)
        return _json(r, "ollama")

    # ----------------------------------------------------------------- status
    @aio.dual
    async def health(self) -> dict:
        try:
            r = await self.client.get(self._url("/api/version"), timeout=10)
            r.raise_for_status()
            return {"ok": True, "detail": f"Ollama {r.json().get('version', '?')}"}
        except (httpx.HTTPError, ValueError) as e:
            return {"ok": False, "detail": f"{type(e).__name__}: {e}"}

    @aio.dual
    async def list_models(self) -> list[ModelInfo]:
        try:
            r = await self.client.get(self._url("/api/tags"), timeout=15)
            r.raise_for_status()
            tags = r.json().get("models", [])
        except httpx.HTTPError as e:
            raise _map(e, "cannot list models") from e
        except ValueError as e:
            raise ProviderError("cannot list models: bad payload", retryable=False, cause=e) from e
        loaded = {m["name"]: m for m in await self.ps()}
        out = []
        for m in tags:
            d = m.get("details") or {}
            live = loaded.get(m["name"])
            out.append(ModelInfo(
                name=m["name"], size_bytes=m.get("size", 0), params=d.get("parameter_size", ""),
                quant=d.get("quantization_level", ""), family=d.get("family", ""), provider=self.id,
                loaded=live is not None, size_vram=(live or {}).get("size_vram", 0), loaded_size=(live or {}).get("size", 0)))
        return out

    @aio.dual
    async def ps(self) -> list[dict]:
        try:
            r = await self.client.get(self._url("/api/ps"), timeout=10)
            r.raise_for_status()
            return r.json().get("models", [])
        except (httpx.HTTPError, ValueError):
            log.debug("ollama ps failed", exc_info=True)
            return []

    @aio.dual
    async def show(self, model: str) -> dict:
        d = await self._post("/api/show", {"model": model}, timeout=30)
        ctx = None
        for k, v in (d.get("model_info") or {}).items():
            if k.endswith(".context_length"):
                ctx = v
        return {"capabilities": d.get("capabilities", []), "details": d.get("details", {}), "context_length": ctx}

    # ------------------------------------------------------------- inference
    @aio.dual
    async def chat_raw(self, model, messages, options=None, tools=None) -> dict:
        body = {"model": model, "stream": False, "keep_alive": KEEP_ALIVE, "messages": messages}
        if options:
            body["options"] = options
        if tools:
            body["tools"] = tools
        return await self._post("/api/chat", body)

    @aio.dual
    async def chat(self, model, messages, options=None) -> str:
        return (await self.chat_raw(model, messages, options)).get("message", {}).get("content", "")

    @aio.dual_stream
    async def stream(self, model, messages, options=None):
        """Yield reply text as it arrives. Closing the generator closes the HTTP stream."""
        body = {"model": model, "stream": True, "keep_alive": KEEP_ALIVE, "messages": messages}
        if options:
            body["options"] = options
        try:
            async with self.client.stream("POST", self._url("/api/chat"), json=body,
                                          timeout=self._stream_timeout()) as r:
                if r.status_code != 200:
                    raise _http_error(f"ollama HTTP {r.status_code}", r.status_code)
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    piece = json.loads(line).get("message", {}).get("content", "")
                    if piece:
                        yield piece
        except httpx.HTTPError as e:
            raise _map(e, "ollama failed") from e
        except ValueError as e:
            raise ProviderError("ollama sent an invalid stream chunk", retryable=False, cause=e) from e

    @aio.dual
    async def embed(self, model, text) -> list[float]:
        d = await self._post("/api/embed", {"model": model, "input": text})
        try:
            return d["embeddings"][0]
        except (KeyError, IndexError, TypeError) as e:
            raise ProviderError("ollama returned no embedding", retryable=False, cause=e) from e

    # ------------------------------------------------------------ management
    @aio.dual_stream
    async def pull(self, model: str):
        """Yield progress dicts ({status, digest?, total?, completed?}). Ollama resumes partial downloads."""
        try:
            async with self.client.stream("POST", self._url("/api/pull"), json={"model": model, "stream": True},
                                          timeout=self._stream_timeout()) as r:
                if r.status_code != 200:
                    raise _http_error(f"pull failed: HTTP {r.status_code}", r.status_code)
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    ev = json.loads(line)
                    if "error" in ev:
                        raise ProviderError(ev["error"], retryable=False)
                    yield ev
        except httpx.HTTPError as e:
            raise _map(e, "pull failed") from e

    @aio.dual
    async def delete(self, model: str):
        try:
            r = await self.client.request("DELETE", self._url("/api/delete"), json={"model": model}, timeout=30)
        except httpx.HTTPError as e:
            raise _map(e, "delete failed") from e
        if r.status_code != 200:
            raise _http_error(f"delete failed: HTTP {r.status_code} {r.text[:120]}", r.status_code)

    @aio.dual
    async def unload(self, model: str):
        await self._post("/api/generate", {"model": model, "keep_alive": 0}, timeout=30)


class OpenAICompatProvider:
    kind = "openai"

    def __init__(self, id: str, base_url: str, api_key: str | None = None, client: httpx.AsyncClient | None = None,
                 timeout: float = 600):
        self.id, self.base = id, base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client, self.timeout = client, timeout

    @property
    def client(self) -> httpx.AsyncClient:
        return self._client or net.client()

    async def _get(self, path, timeout=15):  # noqa: ASYNC109 - forwarded to the transport, not a manual deadline
        try:
            r = await self.client.get(f"{self.base}{path}", headers=self.headers, timeout=timeout)
        except httpx.HTTPError as e:
            raise _map(e, f"{self.id} unreachable") from e
        if r.status_code != 200:
            raise _http_error(f"{self.id} HTTP {r.status_code}", r.status_code)
        return _json(r, self.id)

    async def _post(self, path, body):
        try:
            r = await self.client.post(f"{self.base}{path}", json=body, headers=self.headers, timeout=self.timeout)
        except httpx.HTTPError as e:
            raise _map(e, f"{self.id} unreachable") from e
        if r.status_code != 200:
            raise _http_error(f"{self.id} HTTP {r.status_code}: {r.text[:200]}", r.status_code)
        return _json(r, self.id)

    @staticmethod
    def _bad(what, e) -> ProviderError:
        return ProviderError(f"unexpected {what} payload", retryable=False, cause=e)

    @aio.dual
    async def health(self) -> dict:
        try:
            await self._get("/models", timeout=10)
            return {"ok": True, "detail": f"{self.id} reachable"}
        except ProviderError as e:
            return {"ok": False, "detail": str(e)}

    @aio.dual
    async def list_models(self) -> list[ModelInfo]:
        return [ModelInfo(name=m["id"], provider=self.id) for m in (await self._get("/models")).get("data", [])]

    def _body(self, model, messages, options, stream):
        body = {"model": model, "messages": messages, "stream": stream}
        opts = options or {}
        if "num_predict" in opts:
            body["max_tokens"] = opts["num_predict"]
        return body

    @aio.dual
    async def chat(self, model, messages, options=None) -> str:
        d = await self._post("/chat/completions", self._body(model, messages, options, False))
        try:
            return d["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise self._bad("chat", e) from e

    @aio.dual
    async def chat_raw(self, model, messages, options=None, tools=None) -> dict:
        body = self._body(model, messages, options, False)
        if tools:
            body["tools"] = tools
        d = await self._post("/chat/completions", body)
        try:
            return {"message": d["choices"][0]["message"], "usage": d.get("usage", {}), "timings": d.get("timings")}
        except (KeyError, IndexError, TypeError, AttributeError) as e:
            raise self._bad("chat", e) from e

    @aio.dual_stream
    async def stream(self, model, messages, options=None):
        """Yield reply text as it arrives. Closing the generator closes the HTTP stream."""
        try:
            async with self.client.stream("POST", f"{self.base}/chat/completions", headers=self.headers,
                                          json=self._body(model, messages, options, True),
                                          timeout=httpx.Timeout(self.timeout, connect=5.0)) as r:
                if r.status_code != 200:
                    raise _http_error(f"{self.id} HTTP {r.status_code}", r.status_code)
                async for line in r.aiter_lines():
                    line = line.strip()
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        return
                    try:
                        piece = json.loads(payload)["choices"][0]["delta"].get("content")
                    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
                        raise self._bad("stream", e) from e
                    if piece:
                        yield piece
        except httpx.HTTPError as e:
            raise _map(e, f"{self.id} failed") from e

    @aio.dual
    async def embed(self, model, text) -> list[float]:
        d = await self._post("/embeddings", {"model": model, "input": text})
        try:
            return d["data"][0]["embedding"]
        except (KeyError, IndexError, TypeError) as e:
            raise self._bad("embedding", e) from e

    @aio.dual
    async def show(self, model):
        return {"capabilities": [], "details": {}, "context_length": None}

    @aio.dual
    async def ps(self):
        return []

    @aio.dual_stream
    async def pull(self, model):
        raise ProviderError("download is not supported for this provider (models are managed by the server)",
                            retryable=False)
        yield  # pragma: no cover - makes this a generator like OllamaProvider.pull

    @aio.dual
    async def delete(self, model):
        raise ProviderError("delete is not supported for this provider", retryable=False)

    @aio.dual
    async def unload(self, model):
        raise ProviderError("unload is not supported for this provider", retryable=False)
