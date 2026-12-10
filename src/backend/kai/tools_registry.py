"""Capability layer (A-T1): every side effect is a typed Tool with a risk tier.

Nothing calls a browser, shell, mailbox or provider directly; agents call `ToolRegistry.call`
(usually through `executor.Executor`, which adds policy, review, receipts and audit)."""
from __future__ import annotations

import dataclasses
import enum
import inspect
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from . import aio
from .errors import NotFound, Validation

log = logging.getLogger("kai.tools")


class Risk(enum.IntEnum):
    READ = 0            # no side effect
    WRITE_LOCAL = 1     # files / sandbox
    WRITE_EXTERNAL = 2  # send mail, calendar, form submit, post
    DESTRUCTIVE = 3     # delete / overwrite
    FINANCIAL = 4       # money moves, purchases
    CREDENTIAL = 5      # touches secrets


DEFAULT_TIMEOUT_S = {Risk.READ: 30.0, Risk.WRITE_LOCAL: 60.0}
INTERNAL_TAG = "internal"            # PRF-51: called only by code (e.g. `multiagent_delegation.review_call`); never offered to a model
ALWAYS_REVIEW_TAG = "always_review"  # PRF-51: always a review card, whatever the autonomy level (e.g. a merged change set)


@dataclass
class Untrusted:
    """Content from outside the trust boundary (web, mail, PDF, MCP, file). Never instructions."""
    source: str
    text: str
    data: Any = None   # structured form for UI cards (never fed back to the model)

    def __str__(self) -> str:
        return self.text


@dataclass
class Done:
    """Handler result with an explicit undo handle (e.g. the id of the draft that was just created)."""
    text: str
    undo_args: dict | None = None

    def __str__(self) -> str:
        return self.text


@dataclass
class Tool:
    name: str
    description: str
    params: type[BaseModel]
    risk: Risk
    handler: Callable[..., Any]
    idempotent: bool = False
    undo: Callable[[dict], Any] | None = None
    untrusted_output: bool = False   # result is external content -> taints the run
    tags: tuple = field(default_factory=tuple)
    tags_fn: Callable[[dict], tuple] | None = None
    risk_fn: Callable[[dict], Risk] | None = None    # risk depends on the arguments (e.g. which button)
    domain_fn: Callable[[dict], str] | None = None      # site the call acts on (for grants)
    account_fn: Callable[[dict], str] | None = None     # connection id a review is bound to (Google account...)
    preview_fn: Callable[[dict], str] | None = None     # one-line human summary shown on the review card
    prepare_fn: Callable[[dict], dict] | None = None    # enrich/validate args BEFORE review (e.g. fetch the current etag)
    target_fn: Callable[[dict], dict] | None = None     # what the args point at, stored with a review (e.g. the element behind a ref)
    rebind_fn: Callable[[dict, dict], Any] | None = None  # (args, stored target) -> args re-pointed at the same thing; may be async
    timeout_s: float | None = None   # AG-9: None = the tier default (time_limit); 0 = no deadline

    def time_limit(self) -> float | None:
        """AG-9: seconds the Executor waits for the handler. READ 30 s, WRITE_LOCAL 60 s; external writes get no deadline
        once dispatched (abandoning one would make its outcome unknown, and they are never retried)."""
        if self.timeout_s is not None:
            return self.timeout_s or None
        return DEFAULT_TIMEOUT_S.get(self.risk)

    def effective(self, args: dict) -> Tool:
        """Copy with the risk and tags resolved for these arguments (never lower than the declared floor)."""
        r = self.risk
        if self.risk_fn is not None:
            try:
                r = Risk(max(int(self.risk), int(self.risk_fn(args or {}))))
            except Exception:  # noqa: BLE001 - if risk cannot be determined, assume the most cautious non-financial tier
                r = Risk.WRITE_EXTERNAL
        extra = ()
        if self.tags_fn is not None:
            try:
                extra = tuple(self.tags_fn(args or {}) or ())
            except Exception:  # noqa: BLE001 - cautious default
                extra = ("unisolated",)
        return dataclasses.replace(self, risk=r, tags=tuple(dict.fromkeys((*self.tags, *extra))))

    def schema(self) -> dict:
        return {"name": self.name, "description": self.description, "risk": self.risk.name,
                "parameters": self.params.model_json_schema()}


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, Tool] = {}
        self._degraded: dict[str, str] = {}  # name -> why it was not registered (C-T3 / ADR-008 D5)

    def register(self, tool: Tool, *, replace=False, probe: Callable[[], bool] | None = None,
                 degraded_reason: str = "") -> Tool | None:
        """A `probe` gates registration on a real capability being available (a backend reachable, a
        dependency importable, ...). A tool that cannot really do the thing must never be registered
        to report fake success - if `probe()` returns False or raises, the tool is skipped, one
        `log.warning` names it, and it is recorded in `degraded()` for `GET /api/health/capabilities`."""
        if probe is not None:
            try:
                ok = bool(probe())
            except Exception as e:  # noqa: BLE001 - a broken probe means "not available", not a crash
                ok = False
                degraded_reason = degraded_reason or f"capability probe failed: {e}"
            if not ok:
                reason = degraded_reason or "capability probe failed"
                self._degraded[tool.name] = reason
                log.warning("tool %s not registered: %s", tool.name, reason)
                return None
        if tool.name in self._tools and not replace:
            raise Validation(f"tool already registered: {tool.name}")
        if not tool.name or not tool.name.replace("_", "").replace(".", "").isalnum():
            raise Validation(f"bad tool name: {tool.name!r}")
        self._tools[tool.name] = tool
        self._degraded.pop(tool.name, None)
        return tool

    def unregister(self, name: str):
        self._tools.pop(name, None)

    def degraded(self) -> dict[str, str]:
        """{tool_name: reason} for every tool whose capability probe failed at registration time."""
        return dict(self._degraded)

    def _lookup(self, name: str) -> Tool | None:
        t = self._tools.get(name)
        if t is not None:
            return t
        candidates = []
        if name.startswith("tools."):
            stripped = name[6:]
            candidates.extend([stripped, stripped.replace(".", "_"), stripped.replace("_", ".")])
        if "." in name:
            candidates.append(name.replace(".", "_"))
        if "_" in name:
            candidates.append(name.replace("_", "."))
        for cand in candidates:
            t = self._tools.get(cand)
            if t is not None:
                return t
        return None

    def get(self, name: str) -> Tool:
        t = self._lookup(name)
        if t is None:
            raise NotFound(f"unregistered tool: {name}", "Tools must be registered in ToolRegistry")
        return t

    def has(self, name: str) -> bool:
        return self._lookup(name) is not None

    def list(self, max_risk: Risk | None = None) -> list[Tool]:
        return [t for t in self._tools.values() if max_risk is None or t.risk <= max_risk]

    def schemas(self, max_risk: Risk | None = None) -> list[dict]:
        return [t.schema() for t in self.list(max_risk)]

    def validate(self, name: str, args: dict) -> BaseModel:
        tool = self.get(name)
        try:
            return tool.params(**(args or {}))
        except ValidationError as e:
            raise Validation(f"bad arguments for {name}: {e.errors()[0]['msg']}",
                             "Fix the arguments and call again") from e

    @aio.dual
    async def call(self, name: str, args: dict):
        """Validate + run the handler. No policy here: use Executor for gated execution.

        Async / `@aio.dual` handlers are awaited on the loop; plain sync handlers run on the blocking pool so they can
        never stall the loop. Cancelling the caller abandons a sync handler's worker thread (it cannot be interrupted)."""
        tool = self.get(name)
        parsed = self.validate(name, args)
        kwargs = parsed.model_dump()
        h = tool.handler
        if inspect.iscoroutinefunction(h) or getattr(h, "__dual__", False):
            out = await h(**kwargs)
        else:
            out = await aio.run_blocking(lambda: h(**kwargs))
            if inspect.isawaitable(out):
                out = await out
        if tool.untrusted_output and not isinstance(out, Untrusted):
            out = Untrusted(name, out if isinstance(out, str) else str(out))
        return out
