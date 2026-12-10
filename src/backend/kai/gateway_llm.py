"""Single LLM entry point (A-X5). Every model call goes through here:
routing (local vs Claude), timeout/retry, per-provider circuit breaker, LRU cache, budgets,
and one log + audit + usage-ledger record per call. Nothing else may call a provider directly.

Compatible with the old llm(kind, prompt) / .stream() / .last_tokens contract."""
import asyncio
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass

import httpx

from . import aio
from .errors import AppError, BadOutput, ProviderDown, Timeout
from .llm import aiter_any, aw
from .log import event, get_turn
from .runtime_mode import MODES, remap_tier
from .xcall import xcall

log = logging.getLogger("kai.llm")

HEAVY_KINDS = {"plan", "review", "reflect", "ingest", "skill_author", "skill_review", "team_plan", "team_draft", "team_review"}
# PSK-10: Claude or nothing. A skill becomes trusted text that steers later runs, so a weaker model never writes or reviews one:
# no remap to local (local_only mode), no Gemini failover, no local fallback. The call fails and the caller says so.
STRICT_KINDS = {"skill_author", "skill_review", "team_plan", "team_draft", "team_review"}   # ADR-027: teams are planned, drafted and reviewed by Claude or not at all
FALLBACK_KINDS = {"summary", "step"}  # orchestrator soft kinds: Claude covers a dead local model
GEMINI_KINDS = {"vision", "image"}  # modalities Claude cannot do at all (ADR-008 D1): H2 by default


@dataclass
class Reply:
    text: str
    tier: str
    provider: str
    model: str
    in_tokens: int
    out_tokens: int
    ms: int
    estimated: bool = False
    fallback_from: str = ""


@dataclass
class ToolReply:
    text: str
    calls: list[dict]
    tier: str
    model: str
    in_tokens: int
    out_tokens: int
    ms: int


def _map_error(tier: str, ex: Exception) -> AppError:
    if isinstance(ex, AppError):
        return ex
    if isinstance(ex, (TimeoutError, httpx.TimeoutException)):
        return Timeout(f"{tier} model timed out.", cause=ex)
    return ProviderDown(f"{tier} model failed.", str(ex)[:160], cause=ex)


class Breaker:
    """closed -> (threshold failures) -> open -> (cooldown) -> half_open -> success closes / failure reopens."""

    def __init__(self, name, threshold=3, cooldown=60, clock=time.monotonic):
        self.name, self.threshold, self.cooldown, self.clock = name, threshold, cooldown, clock
        self.fails, self.opened_at, self._state = 0, 0.0, "closed"

    def state(self):
        if self._state == "open" and self.clock() - self.opened_at >= self.cooldown:
            self._state = "half_open"
        return self._state

    def allow(self):
        return self.state() != "open"

    def success(self):
        self.fails, self._state = 0, "closed"

    def failure(self):
        self.fails += 1
        if self._state == "half_open" or self.fails >= self.threshold:
            self._state, self.opened_at = "open", self.clock()


def _est(text) -> int:
    return max(1, len(text or "") // 4)


class GatewayLLM:
    def __init__(self, local, claude, audit, ledger, budgets, gemini=None, *, retries=1, backoff=0.5, cache_size=64,
                 heavy_kinds=HEAVY_KINDS, clock=time.monotonic, sleep=asyncio.sleep):
        """`sleep` is an (async) callable used for retry backoff; inject a fake for deterministic tests.
        `gemini` is optional (H2 tier): when unconfigured, gemini-tier calls raise ProviderDown instead of
        crashing, but the breaker is always present so health() reports it honestly either way."""
        self.local, self.claude, self.audit, self.ledger, self.budgets = local, claude, audit, ledger, budgets
        self.gemini = gemini
        self.retries, self.backoff, self.heavy, self.sleep = retries, backoff, set(heavy_kinds), sleep
        self.breakers = {"local": Breaker("local", clock=clock), "claude": Breaker("claude", clock=clock),
                         "gemini": Breaker("gemini", clock=clock)}
        self.mode_fn = lambda: "hybrid"   # services wires runtime_mode.get_mode(store): read on every call, so a change is instant
        self._cache, self._cache_size = OrderedDict(), cache_size
        self.last_tokens = 0

    # ------------------------------------------------------------------ public
    @aio.dual
    async def __call__(self, kind, prompt):
        return (await self.ask(kind, prompt)).text

    @aio.dual
    async def ask(self, kind, prompt, *, tier=None, ref="", feature="", cache=False, fallback=None, strict_tier=False) -> Reply:
        """The single path for every model call (routing, retry, breaker, cache, budgets, ledger, audit).
        Cancellation propagates immediately; nothing is recorded for a cancelled call."""
        feature = feature or ("task" if kind in self.heavy else "chat")
        tier = tier or ("gemini" if kind in GEMINI_KINDS else ("claude" if kind in self.heavy else "local"))
        wanted = tier
        tier = remap_tier(self.mode(), tier, gemini_ready=self.gemini is not None)   # the global "where models run" switch
        strict = strict_tier or kind in STRICT_KINDS
        if strict and tier != wanted:
            await xcall(self.audit.record, "system", "llm.call", kind, "denied", "PROVIDER_DOWN", meta={"tier": wanted, "why": f"mode {self.mode()}"})
            raise ProviderDown(f"{kind} needs {wanted.capitalize()}, which the current mode ({self.mode()}) does not allow.",
                               "Switch the model mode to hybrid or claude_only and try again.")
        if strict:
            fallback = False
        if fallback is None:
            fallback = kind in FALLBACK_KINDS
        key = (kind, tier, prompt)
        if cache and key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        try:
            reply = await self._call(tier, kind, prompt, ref, feature)
        except AppError as e:
            if tier == "local" and fallback and e.code in ("PROVIDER_DOWN", "TIMEOUT", "BAD_OUTPUT"):
                self.audit.record("system", "llm.fallback", kind, outcome="ok", error_code=e.code,
                                  meta={"from": "local", "to": "claude"})
                reply = await self._call("claude", kind, prompt, ref, feature)
                reply.fallback_from = "local"
            elif tier == "claude" and self.gemini is not None and not strict and e.code in ("PROVIDER_DOWN", "TIMEOUT", "BAD_OUTPUT"):
                self.audit.record("system", "llm.fallback", kind, outcome="ok", error_code=e.code,
                                  meta={"from": "claude", "to": "gemini"})
                reply = await self._call("gemini", kind, prompt, ref, feature)
                reply.fallback_from = "claude"
            else:
                raise
        self.last_tokens = (reply.in_tokens + reply.out_tokens) if reply.tier in ("claude", "gemini") else 0
        if cache:
            self._cache[key] = reply
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return reply

    @aio.dual_stream
    async def stream(self, kind, prompt, *, ref="", feature="chat"):
        """Local-tier streaming. Metered/audited when the stream ends (or is closed early)."""
        if self.mode() == "claude_only":   # no local AI: the Claude CLI does not stream, so the whole reply arrives as one piece
            reply = await self.ask(kind, prompt, tier="claude", ref=ref, feature=feature)
            yield reply.text
            return
        br = self.breakers["local"]
        if not br.allow():
            raise ProviderDown("Local model unavailable (circuit open).", "Check Ollama / llama-server; retrying shortly.")
        t0, parts, ok, code = time.monotonic(), [], True, None
        src = aiter_any(self.local.stream(kind, prompt))
        try:
            async for piece in src:
                parts.append(piece)
                yield piece
            br.success()
        except GeneratorExit:
            raise
        except Exception as ex:  # noqa: BLE001 - convert to typed, breaker + audit, re-raise typed
            br.failure()
            ok, code = False, "PROVIDER_DOWN"
            raise ProviderDown("Local model failed while streaming.", str(ex)[:120], cause=ex) from ex
        finally:
            await src.aclose()
            ms = (time.monotonic() - t0) * 1000
            model = self._model(kind)
            await xcall(self.ledger.record, "local", model, kind, _est(prompt), _est("".join(parts)), external=False, ms=ms,
                        ref=ref, feature=feature, cid=get_turn(), estimated=True, ok=ok)
            await xcall(self.audit.record, "user", "llm.stream", kind, "ok" if ok else "fail", code, ms,
                        {"tier": "local", "chars": sum(map(len, parts))})

    @aio.dual
    async def ask_tools(self, kind, messages, tools, *, ref="", feature="chat") -> ToolReply:
        """Local-tier native tool calling (H-L3 / ADR-019 D5)."""
        if self.mode() == "claude_only":   # callers check native_supported() first; this is the honest backstop
            raise ProviderDown("Native tool calling needs the local model, which is switched off (Claude only).",
                               "The agent loop uses Claude's JSON actions instead.")
        br = self.breakers["local"]
        if not br.allow():
            await xcall(self.audit.record, "system", "llm.call", kind, "denied", "PROVIDER_DOWN", meta={"tier": "local", "why": "circuit"})
            raise ProviderDown("local provider unavailable (circuit open).", "It will be retried automatically shortly.")
        t0 = time.monotonic()
        try:
            res = await aw(self.local.chat_tools(kind, messages, tools))
            text = res.get("content") or ""
            calls = res.get("tool_calls") or []
            if not text.strip() and not calls:
                raise BadOutput("Model returned an empty reply.")
            br.success()
            ms = int((time.monotonic() - t0) * 1000)
            model = self._model(kind)
            pin = res.get("prompt_eval_count")
            pout = res.get("eval_count")
            est = pin is None or pout is None
            tin = pin if pin is not None else sum(_est(m.get("content", "")) for m in messages)
            tout = pout if pout is not None else (_est(text) + sum(_est(str(c)) for c in calls))
            await xcall(self.ledger.record, "local", model, kind, tin, tout, external=False, cost_usd=0.0, ms=ms,
                        ref=ref, feature=feature, cid=get_turn(), estimated=est)
            await xcall(self.audit.record, "user", "llm.call", kind, "ok", None, ms, {"tier": "local", "in": tin, "out": tout})
            event(log, logging.INFO, "llm call", kind=kind, tier="local", model=model, feature=feature, ref=ref,
                  tokens=tin + tout, tokens_in=tin, tokens_out=tout, external=False, estimated=est, cost_usd=0.0, ms=ms)
            return ToolReply(text=text.strip(), calls=calls, tier="local", model=model, in_tokens=tin, out_tokens=tout, ms=ms)
        except Exception as ex:
            last = _map_error("local", ex)
            br.failure()
            ms = int((time.monotonic() - t0) * 1000)
            model = self._model(kind)
            await xcall(self.ledger.record, "local", model, kind, external=False, ms=ms, ref=ref, feature=feature, cid=get_turn(),
                        ok=False, estimated=True)
            await xcall(self.audit.record, "system", "llm.call", kind, "fail", last.code, ms, {"tier": "local", "attempts": 1})
            event(log, logging.ERROR, "llm call failed", kind=kind, tier="local", feature=feature, ref=ref, code=last.code, attempts=1)
            raise last from ex

    def mode(self) -> str:
        m = self.mode_fn()
        return m if m in MODES else "hybrid"

    def health(self) -> dict:
        return {k: {"state": b.state(), "fails": b.fails} for k, b in self.breakers.items()}

    # ---------------------------------------------------------------- internals
    def _model(self, kind):
        try:
            return self.local.mc.resolve(kind)[1]
        except Exception:  # noqa: BLE001 - name only used for reporting
            return "local"

    async def _call(self, tier, kind, prompt, ref, feature) -> Reply:
        br = self.breakers[tier]
        if tier in ("claude", "gemini"):
            try:
                self.budgets.check()
            except AppError as e:
                await xcall(self.audit.record, "system", "llm.call", kind, "denied", e.code, meta={"tier": tier})
                event(log, logging.WARNING, "external call denied by budget", kind=kind, code=e.code)
                raise
        if not br.allow():
            await xcall(self.audit.record, "system", "llm.call", kind, "denied", "PROVIDER_DOWN", meta={"tier": tier, "why": "circuit"})
            raise ProviderDown(f"{tier} provider unavailable (circuit open).", "It will be retried automatically shortly.")
        if tier == "gemini" and self.gemini is None:
            raise ProviderDown("Gemini is not configured.", "Set GEMINI_BIN / wire a GeminiLLM into the gateway.")
        backend = self.claude if tier == "claude" else (self.gemini if tier == "gemini" else self.local)
        # gemini, like claude, gets no retry: an expensive external CLI call isn't retried blindly (only local is).
        attempts = 1 + (self.retries if tier == "local" else 0)
        t0, last = time.monotonic(), None
        for i in range(attempts):
            try:
                if hasattr(backend, "ask_usage"):
                    text, usage = await aw(backend.ask_usage(kind, prompt))
                else:
                    text, usage = await aw(backend(kind, prompt)), None
                if not (text or "").strip():
                    raise BadOutput("Model returned an empty reply.")
                br.success()
                return await self._done(tier, kind, prompt, text, t0, ref, feature, usage=usage)
            except AppError as e:
                last = e
                if e.code == "BAD_OUTPUT":
                    break
            except Exception as ex:  # noqa: BLE001 - provider errors -> typed
                last = _map_error(tier, ex)
            if i + 1 < attempts:
                await aw(self.sleep(self.backoff * (2 ** i)))
        br.failure()
        ms = (time.monotonic() - t0) * 1000
        prov = tier if tier in ("claude", "gemini") else "local"
        model = self._model(kind) if tier == "local" else tier
        await xcall(self.ledger.record, prov, model, kind, external=tier in ("claude", "gemini"), ms=ms, ref=ref, feature=feature, cid=get_turn(),
                    ok=False, estimated=True)
        await xcall(self.audit.record, "system", "llm.call", kind, "fail", last.code, ms, {"tier": tier, "attempts": attempts})
        event(log, logging.ERROR, "llm call failed", kind=kind, tier=tier, feature=feature, ref=ref, code=last.code, attempts=attempts)
        raise last

    async def _done(self, tier, kind, prompt, text, t0, ref, feature, usage: dict | None = None) -> Reply:
        ms = int((time.monotonic() - t0) * 1000)
        if tier in ("claude", "gemini"):
            backend = self.claude if tier == "claude" else self.gemini
            u = usage or getattr(backend, "last_usage", None) or {}
            tin, tout = u.get("in", _est(prompt)), u.get("out", _est(text))
            est, cost, model, prov = bool(u.get("estimated", not u)), u.get("cost", 0.0), u.get("model", tier), tier
        else:
            u = usage or {}
            tin, tout = u.get("in", _est(prompt)), u.get("out", _est(text))
            est, cost, model, prov = bool(u.get("estimated", True)), u.get("cost", 0.0), u.get("model", self._model(kind)), "local"
        await xcall(self.ledger.record, prov, model, kind, tin, tout, external=tier in ("claude", "gemini"), cost_usd=cost, ms=ms,
                    ref=ref, feature=feature, cid=get_turn(), estimated=est)
        await xcall(self.audit.record, "user", "llm.call", kind, "ok", None, ms, {"tier": tier, "in": tin, "out": tout})
        event(log, logging.INFO, "llm call", kind=kind, tier=tier, model=model, feature=feature, ref=ref, tokens=tin + tout, tokens_in=tin, tokens_out=tout,
              external=tier in ("claude", "gemini"), estimated=est, cost_usd=cost, ms=ms)
        if tier in ("claude", "gemini"):
            st = self.budgets.status()
            if st["level"] == "warn":
                event(log, logging.WARNING, "external token budget above 80%", daily_pct=st["daily_pct"],
                      monthly_pct=st["monthly_pct"])
        return Reply(text.strip(), tier, prov, model, tin, tout, ms, est)
