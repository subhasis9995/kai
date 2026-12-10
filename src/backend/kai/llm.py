"""Local LLM (Ollama) used by Manager / Reviewer / Reflector. Callable: `await llm(kind, prompt) -> str`
(legacy sync callers still work through `@aio.dual`)."""
import inspect
import json
import logging
import re

import httpx

from . import aio, net, prompts
from .config import Config
from .errors import AppError, BadOutput, ProviderDown, Timeout

log = logging.getLogger("kai.llm")

SYSTEM = {k: prompts.load(k) for k in ("plan", "review", "summary", "route", "chat", "task_qa", "answer", "step",
                                       "chat_step", "ingest", "reflect")}


def strip_think(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    if "</think>" in text:  # opening tag already stripped by the server
        text = text.split("</think>", 1)[1]
    return text.strip()


async def aw(x):
    """Await `x` when it is awaitable (async provider / dual), else return it (plain callable fake)."""
    return await x if inspect.isawaitable(x) else x


async def acall(fn, *args):
    """Call `fn`: async / `@aio.dual` callables are awaited on the loop; plain sync callables run off the loop."""
    if inspect.iscoroutinefunction(fn) or getattr(fn, "__dual__", False):
        return await fn(*args)
    return await aw(await aio.run_blocking(fn, *args))


async def aiter_any(x):
    """Iterate an async iterable (async provider / dual stream) or a plain iterable (sync fake)."""
    if hasattr(x, "__aiter__"):
        it = x.__aiter__()
        try:
            async for item in it:
                yield item
        finally:
            if hasattr(it, "aclose"):
                await it.aclose()
    else:
        for item in x:
            yield item


def _failed(model: str, last: Exception) -> AppError:
    """Typed final error from the last attempt's failure."""
    if isinstance(last, AppError):
        return last
    if isinstance(last, httpx.TimeoutException):
        return Timeout(f"{model} timed out.", cause=last)
    if isinstance(last, ValueError) and str(last) == "empty reply":
        return BadOutput(f"{model} returned an empty reply.", cause=last)
    return ProviderDown(f"{model} failed: {last}", cause=last)


class OllamaLLM:
    def __init__(self, cfg: Config, client: httpx.AsyncClient | None = None, timeout: float = 600):
        self.cfg, self._client, self.timeout = cfg, client, timeout

    @property
    def client(self) -> httpx.AsyncClient:
        return self._client or net.client()

    def _body(self, kind, prompt, stream):
        return {"model": self.cfg.local_model, "stream": stream, "keep_alive": "30m",
                "options": {"num_ctx": 8192, "num_predict": 2048},
                "messages": [{"role": "system", "content": SYSTEM[kind]}, {"role": "user", "content": prompt}]}

    @aio.dual
    async def __call__(self, kind: str, prompt: str) -> str:
        """Blocking-free chat call; two attempts on transport/payload trouble. Cancellation propagates."""
        body = self._body(kind, prompt, False)
        last: Exception | None = None
        for _ in range(2):
            try:
                r = await self.client.post(f"{self.cfg.ollama_host}/api/chat", json=body, timeout=self.timeout)
                r.raise_for_status()
                text = strip_think(r.json()["message"]["content"])
                if text:
                    return text
                last = ValueError("empty reply")
            except (httpx.HTTPError, KeyError, ValueError) as ex:
                last = ex
                log.warning("ollama call failed: %s", type(ex).__name__)
        raise _failed("ollama", last)

    @aio.dual_stream
    async def stream(self, kind: str, prompt: str):
        """Yield reply text incrementally. Raises a typed error (ProviderDown/Timeout) on transport/HTTP failure."""
        try:
            async with self.client.stream("POST", f"{self.cfg.ollama_host}/api/chat", json=self._body(kind, prompt, True),
                                          timeout=httpx.Timeout(self.timeout, connect=5.0)) as r:
                if r.status_code != 200:
                    raise ProviderDown(f"ollama failed: HTTP {r.status_code}", retryable=r.status_code >= 500)
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    piece = json.loads(line).get("message", {}).get("content", "")
                    if piece:
                        yield piece
        except httpx.TimeoutException as ex:
            raise Timeout("ollama timed out.", cause=ex) from ex
        except httpx.HTTPError as ex:
            raise ProviderDown(f"ollama failed: {ex}", cause=ex) from ex

    @aio.dual
    async def chat_tools(self, kind: str, messages: list[dict], tools: list[dict]) -> dict:
        body = {
            "model": self.cfg.local_model,
            "stream": False,
            "keep_alive": "30m",
            "options": {**OPTIONS, "temperature": 0},
            "messages": [{"role": "system", "content": system_for(kind)}, *messages],
            "tools": tools,
        }
        r = await self.client.post(f"{self.cfg.ollama_host}/api/chat", json=body, timeout=self.timeout)
        r.raise_for_status()
        data = r.json()
        msg = data.get("message") or {}
        return {
            "content": msg.get("content") or "",
            "tool_calls": msg.get("tool_calls") or [],
            "prompt_eval_count": data.get("prompt_eval_count"),
            "eval_count": data.get("eval_count"),
        }


OPTIONS = {"num_ctx": 8192, "num_predict": 2048}
# PT-11a: prompt size (chars) that leaves room for the reply in the local window (~3.5 chars per token).
LOCAL_PROMPT_CHARS = int((OPTIONS["num_ctx"] - OPTIONS["num_predict"]) * 3.5)
# Calls whose whole job is to pick the NEXT TOOL ACTION as one JSON object: sampled cold, because a small local model at Ollama's default
# temperature will re-do an action it just finished instead of answering (seen live: it re-read a page it already had).
ACTION_KINDS = frozenset({"agent_step", "chat_step"})
ACTION_TEMPERATURE = 0.1


# These calls build their full, filled instructions into the USER prompt (agent_loop.LLMActionModel). The `kind` also picks a system prompt by
# name, which for an action kind is the raw template with unfilled {goal}/{tools}/{history} - a duplicate that confuses a small model. They get
# this one short line instead.
# Deliberately neutral: a line like "you choose the next tool action" measurably pushed a 4B model to act again instead of finishing (live probes:
# 4/4 "snapshot" with it, 4/4 correct "final" with this wording).
ACTION_SYSTEM = "Reply with exactly one JSON object and nothing else."
# A kind whose caller writes the whole instruction into the user prompt may have no prompts/<kind>.md. A missing file used to raise KeyError
# inside the call, which the gateway counted as a provider failure: `entity_extract` opened the local circuit on every mail sync (live).
NEUTRAL_SYSTEM = "Follow the instructions in the user message exactly."


def system_for(kind: str) -> str:
    try:
        return prompts.load(kind)
    except KeyError:
        return NEUTRAL_SYSTEM


def options_for(kind: str) -> dict:
    return {**OPTIONS, "temperature": ACTION_TEMPERATURE} if kind in ACTION_KINDS else OPTIONS


class RoleLLM:
    """llm(kind, prompt) that resolves the model per ROLE at call time (Settings -> Models).
    Same call/stream contract as OllamaLLM, so the rest of the app is unchanged."""

    last_tokens = 0

    def __init__(self, model_config, resources=None):
        self.mc, self.resources = model_config, resources  # resources: ModelResources (single-resident policy)

    @staticmethod
    def _messages(kind, prompt):
        system = ACTION_SYSTEM if kind in ACTION_KINDS else (SYSTEM.get(kind) or system_for(kind))
        return [{"role": "system", "content": system}, {"role": "user", "content": prompt}]

    @aio.dual
    async def __call__(self, kind: str, prompt: str) -> str:
        provider, model = self.mc.resolve(kind)
        if self.resources:
            await aw(self.resources.before_use(getattr(provider, "id", ""), model))
        last: Exception | None = None
        for _ in range(2):
            try:
                text = strip_think(await aw(provider.chat(model, self._messages(kind, prompt), options_for(kind))))
                if text:
                    return text
                last = ValueError("empty reply")
            except Exception as ex:  # noqa: BLE001 - provider errors, bad payloads; CancelledError is not an Exception
                last = ex
                log.warning("role llm attempt failed: %s", type(ex).__name__)
        raise _failed(model, last)

    @aio.dual_stream
    async def stream(self, kind: str, prompt: str):
        provider, model = self.mc.resolve(kind)
        if self.resources:
            await aw(self.resources.before_use(getattr(provider, "id", ""), model))
        src = aiter_any(provider.stream(model, self._messages(kind, prompt), options_for(kind)))
        try:
            async for piece in src:
                yield piece
        finally:
            await src.aclose()

    @aio.dual
    async def chat_tools(self, kind: str, messages: list[dict], tools: list[dict]) -> dict:
        provider, model = self.mc.resolve(kind)
        if self.resources:
            await aw(self.resources.before_use(getattr(provider, "id", ""), model))
        system = ACTION_SYSTEM if kind in ACTION_KINDS else (SYSTEM.get(kind) or system_for(kind))
        full_messages = [{"role": "system", "content": system}, *messages]
        options = {**options_for(kind), "temperature": 0}
        if hasattr(provider, "chat_tools"):
            return await aw(provider.chat_tools(model, full_messages, tools, options=options))
        if hasattr(provider, "chat_raw"):
            raw = await aw(provider.chat_raw(model, full_messages, options=options, tools=tools))
            msg = raw.get("message") or {}
            return {
                "content": msg.get("content") or "",
                "tool_calls": msg.get("tool_calls") or [],
                "prompt_eval_count": raw.get("prompt_eval_count"),
                "eval_count": raw.get("eval_count"),
            }
        raise NotImplementedError(f"Provider {provider} does not support native tools")
