"""Gated tool execution: registry + policy + taint + review + receipt + audit (A-T1..T9).

Every agent-callable side effect goes through `Executor.execute`. Statuses:
  ok        handler ran, `value` holds the result
  review    a review was stored; nothing ran; `review_id` set
  denied    policy said no (paused, financial autonomous, ...)
  error     typed AppError (validation, provider, ...) - nothing to undo
  uncertain an external write raised after dispatch: NOT retried, user decides (UNCERTAIN_WRITE)

A scoped agent (`ctx.scope`, AG-8) is denied any tool outside its allowlist or above its risk ceiling before policy runs.
Handlers get a deadline (`Tool.time_limit()`, AG-9) and a READ/idempotent call is retried once on PROVIDER_DOWN/TIMEOUT.

All public entry points are async (`await ex.execute(...)`); `@aio.dual` keeps legacy sync callers working until W4.
Collaborators (reviews, receipts, audit, grants) may be async/dual or plain: every call goes through `aw`/`xcall`."""
import asyncio
import dataclasses
import logging
import time
from dataclasses import dataclass
from typing import Any

from . import aio
from .didyoumean import NOT_FOUND_CODES
from .errors import AppError, Conflict, Timeout, UncertainWrite
from .llm import aw
from .policy import DENY, REVIEW, Ctx, decide
from .reviews import EXECUTED, FAILED, UNCERTAIN, args_hash
from .taint import TaintTracker, provenance
from .tools_registry import Done, Risk, ToolRegistry, Untrusted
from .xcall import xcall

log = logging.getLogger("kai.executor")
RETRY_CODES = ("PROVIDER_DOWN", "TIMEOUT")   # AG-9: transient; one retry inside the executor, before the model sees it


def scope_denial(scope, requested: str, tool) -> str | None:
    """AG-8: why `scope` (an `agent_scope.AgentScope`) forbids this call, or None. An empty allowlist allows every tool, unless the
    scope is strict (PTM-12), where it allows none; the ceiling is checked against the tool's effective risk for these arguments."""
    if scope is None:
        return None
    allowed = scope.allowed_tools
    if not allowed and getattr(scope, "strict", False):
        return f"{tool.name} is outside this agent's scope ({scope.scope_id}): it has no tools"
    if allowed and requested not in allowed and tool.name not in allowed:
        return f"{tool.name} is outside this agent's scope ({scope.scope_id}); use one of its tools"
    if tool.risk > scope.risk_ceiling:
        return (f"{tool.name} needs {tool.risk.name} here, above this agent's ceiling "
                f"{scope.risk_ceiling.name} ({scope.scope_id})")
    return None


@dataclass
class ExecResult:
    status: str
    value: Any = None
    review_id: str | None = None
    receipt_id: str | None = None
    reason: str = ""
    error_code: str | None = None
    granted_domain: str | None = None   # set when an approval also recorded an interact grant (PB-05)
    dry_run: bool = False               # PSK-04: nothing ran; `value` says what would have

    @property
    def ok(self):
        return self.status == "ok"


class Executor:
    RETRY_BACKOFF_S = 0.5

    def __init__(self, registry: ToolRegistry, reviews, receipts, audit=None, grants=None, killswitch=None,
                 vault=None):
        self.reg, self.reviews, self.receipts = registry, reviews, receipts
        self.audit, self.grants, self.ks, self.vault = audit, grants, killswitch, vault
        self.suggest = None   # optional `didyoumean.Suggesters`: a not-found failure then carries "did you mean" names for the model

    # ---- helpers
    async def _scrub(self, s):
        s = str(s)
        return await xcall(self.vault.scrub, s) if self.vault else s

    async def _ctx(self, ctx: Ctx, tracker: TaintTracker | None) -> Ctx:
        if tracker is not None and tracker.tainted:
            ctx.tainted = True
        if tracker is not None and tracker.injection_seen:
            ctx.injection = True
        if self.ks is not None and await aw(self.ks.paused):
            ctx.paused = True
        if self.grants is not None and ctx.domain:
            ctx.grants = set(ctx.grants) | await aw(self.grants.for_domain(ctx.domain))
        return ctx

    async def _audit(self, ctx, action, tool, outcome, code=None, ms=None, meta=None):
        if self.audit:
            actor = ctx.actor if ctx.actor in ("user", "scheduler", "system") else "system"
            await aw(self.audit.record(actor, action, tool, outcome=outcome, error_code=code, latency_ms=ms, meta=meta))

    # ---- main entry
    @aio.dual
    async def execute(self, name: str, args: dict, ctx: Ctx | None = None,
                      tracker: TaintTracker | None = None) -> ExecResult:
        """Gate + run one tool call. Cancelling the awaiting task cancels an async handler; a sync handler's worker
        thread is abandoned (it cannot be interrupted) but its receipt/audit are not written."""
        # a per-call copy: `ctx.domain`/`account` below are derived from THIS tool's args and must not leak into the
        # next call of the same run (a browser read of one site once stamped a later, unrelated review with that site)
        ctx = await self._ctx(dataclasses.replace(ctx) if ctx is not None else Ctx(), tracker)
        t0 = time.monotonic()
        try:
            tool = self.reg.get(name)
            self.reg.validate(name, args)
        except AppError as e:
            await self._audit(ctx, "tool.call", name, "fail", e.code)
            return ExecResult("error", reason=e.message, error_code=e.code)
        if (why := self._scope_check(ctx, name, tool)) is not None:   # before prepare_fn: no I/O for a forbidden tool
            return await self._deny_scope(ctx, name, why)
        if tool.prepare_fn is not None:   # e.g. verify the connection, snapshot the etag the user will approve
            try:
                args = await xcall(tool.prepare_fn, dict(args)) or args
            except AppError as e:
                await self._audit(ctx, "tool.call", name, "fail", e.code)
                return ExecResult("error", reason=e.message, error_code=e.code)
        if not ctx.account and tool.account_fn is not None:
            try:
                ctx.account = await xcall(tool.account_fn, args) or ""
            except Exception:  # noqa: BLE001 - unknown account: the review is bound to "" and cannot be approved elsewhere
                ctx.account = ""
        tool = tool.effective(args)  # dynamic risk (e.g. clicking "Send" vs "Next")
        if not ctx.domain and tool.domain_fn is not None:
            try:
                ctx.domain = await xcall(tool.domain_fn, args) or ""
                if self.grants is not None and ctx.domain:
                    ctx.grants = set(ctx.grants) | await aw(self.grants.for_domain(ctx.domain))
            except Exception:  # noqa: BLE001 - unknown domain: policy treats it as ungranted
                ctx.domain = ""
        if (why := self._scope_check(ctx, name, tool)) is not None:   # effective risk above the ceiling (AG-8)
            return await self._deny_scope(ctx, name, why)
        if ctx is not None and ctx.dry_run and tool.risk > Risk.READ:   # PSK-04: before policy, so a trial never opens a review or leaves a receipt
            return await self._dry(tool, args, ctx)
        d = decide(tool, ctx)
        meta = {"risk": tool.risk.name, "decision": d.action}
        if d.action == DENY:
            await self._audit(ctx, "tool.call", name, "denied", "POLICY_DENIED", meta=meta)
            return ExecResult("denied", reason=d.reason, error_code="POLICY_DENIED")
        if d.action == REVIEW:
            prov = provenance(args, ctx.user_text, tracker.texts if tracker else [])
            summary = await self._scrub(await self._preview(tool, args, name))
            target = {}
            if tool.target_fn is not None:
                try:
                    target = await xcall(tool.target_fn, args) or {}
                except Exception:  # noqa: BLE001 - a missing target only disables re-pointing, never the review
                    target = {}
            rv = await aw(self.reviews.create(name, tool.risk.name, args, task_id=ctx.task_id, account=ctx.account,
                                              summary=summary, provenance=prov, reason=d.reason, domain=ctx.domain,
                                              target=target))
            await self._audit(ctx, "tool.call", name, "skipped", "REVIEW_REQUIRED", meta=meta)
            return ExecResult("review", review_id=rv["id"], reason=d.reason, error_code="REVIEW_REQUIRED")
        return await self._run(tool, args, ctx, tracker, review_id=None, t0=t0, meta=meta)

    @staticmethod
    def _scope_check(ctx: Ctx, name: str, tool) -> str | None:
        return scope_denial(ctx.scope, name, tool)

    async def _deny_scope(self, ctx: Ctx, name: str, why: str) -> ExecResult:
        await self._audit(ctx, "tool.call", name, "denied", "POLICY_DENIED",
                          meta={"decision": "deny", "scope": getattr(ctx.scope, "scope_id", "")})
        return ExecResult("denied", reason=why, error_code="POLICY_DENIED")

    async def _call(self, tool, args, limit: float | None):
        """One handler call under the tool's deadline; a timeout becomes the typed TIMEOUT error (AG-9). A sync handler's
        worker thread cannot be interrupted: it is abandoned and its late result dropped."""
        call = aw(self.reg.call(tool.name, args))
        if not limit:
            return await call
        try:
            return await asyncio.wait_for(call, limit)
        except TimeoutError as e:
            raise Timeout(f"{tool.name} took longer than {limit:g} s", "Try again later or narrow the request") from e

    async def _dry(self, tool, args, ctx: Ctx) -> ExecResult:
        """PSK-04: record what a write would have done. No handler call, no review, no receipt; the audit row says it was skipped."""
        if ctx.dry_log is not None:
            ctx.dry_log.append({"tool": tool.name, "args": dict(args), "risk": tool.risk.name})
        await self._audit(ctx, "tool.call", tool.name, "skipped", "DRY_RUN", meta={"risk": tool.risk.name, "decision": "dry-run"})
        return ExecResult("ok", value=f"[dry run] would call {tool.name} ({tool.risk.name}) with {sorted(args)}; nothing was done",
                          reason="dry run", dry_run=True)

    @aio.dual
    async def _run(self, tool, args, ctx, tracker, review_id, t0, meta) -> ExecResult:
        if ctx is not None and ctx.dry_run and tool.risk > Risk.READ:   # defence in depth: no path (e.g. a resolved review) may execute a write in a dry run
            return await self._dry(tool, args, ctx)
        idem = None
        external = tool.risk >= Risk.WRITE_EXTERNAL
        if external:
            idem = f"{tool.name}:{args_hash(args)}:{review_id or ''}"
            if await aw(self.receipts.seen(idem)):
                # C-T6: a result, not a raised exception - callers like AgentLoop.run() call execute()
                # with no try/except around it, so an exception here would crash the whole run instead
                # of just noting "already ran" as an observation and continuing.
                await self._audit(ctx, "tool.call", tool.name, "denied", "ALREADY_RAN", meta=meta)
                return ExecResult("denied", error_code="ALREADY_RAN",
                                  reason="this exact action already ran - check its receipt before repeating")
        limit = None if external else tool.time_limit()   # an external write is never abandoned after dispatch
        retry = tool.risk == Risk.READ or (tool.idempotent and not external)
        out = None
        for attempt in range(2 if retry else 1):
            try:
                out = await self._call(tool, args, limit)
                break
            except AppError as e:
                if attempt == 0 and retry and e.code in RETRY_CODES:
                    log.info("tool %s: %s, retrying once", tool.name, e.code)
                    await asyncio.sleep(self.RETRY_BACKOFF_S)
                    continue
                return await self._fail(tool, ctx, review_id, t0, meta, e.code, e.message, args)
            except Exception:  # noqa: BLE001 - handler fault; external writes become UNCERTAIN, never retried
                return await self._fault(tool, ctx, review_id, t0, meta, external, idem)
        undo_args = None
        if isinstance(out, Done):
            out, undo_args = out.text, out.undo_args
        if tracker is not None:
            tracker.absorb(out)
        if tool.risk == Risk.READ:
            summary = (await self._scrub(out.text[:80] if isinstance(out, Untrusted) else out))[:120]
        else:
            summary = await self._scrub(f"{tool.name} ok")
        rec = None
        if tool.risk > Risk.READ:
            undo = ({"tool": tool.name, "args": undo_args if undo_args is not None else args}) if tool.undo else None
            rec = await aw(self.receipts.record(tool.name, tool.risk.name, "ok", task_id=ctx.task_id,
                                                review_id=review_id, summary=summary,
                                                latency_ms=(time.monotonic() - t0) * 1000, undo=undo, idem=idem))
        if review_id:
            await aw(self.reviews.finish(review_id, EXECUTED, "ok"))
        await self._audit(ctx, "tool.call", tool.name, "ok", ms=(time.monotonic() - t0) * 1000, meta=meta)
        return ExecResult("ok", value=out, receipt_id=rec["id"] if rec else None)

    async def _fault(self, tool, ctx, review_id, t0, meta, external, idem) -> ExecResult:
        """The handler raised something untyped: an external write becomes UNCERTAIN (never retried), else INTERNAL."""
        log.exception("tool %s raised", tool.name)
        if external:
            r = await aw(self.receipts.record(tool.name, tool.risk.name, "uncertain", task_id=ctx.task_id,
                                              review_id=review_id, summary="dispatched; outcome unknown", idem=idem,
                                              latency_ms=(time.monotonic() - t0) * 1000))
            await self._audit(ctx, "tool.call", tool.name, "fail", "UNCERTAIN_WRITE", meta=meta)
            if review_id:
                await aw(self.reviews.finish(review_id, UNCERTAIN, "handler raised"))
            return ExecResult("uncertain", receipt_id=r["id"], error_code="UNCERTAIN_WRITE",
                              reason=UncertainWrite("outcome unknown", "Check the provider before retrying").message)
        return await self._fail(tool, ctx, review_id, t0, meta, "INTERNAL", "tool failed")

    async def _fail(self, tool, ctx, review_id, t0, meta, code, msg, args=None):
        ms = (time.monotonic() - t0) * 1000
        rec = None
        scrubbed = await self._scrub(msg)
        if tool.risk > Risk.READ:
            rec = await aw(self.receipts.record(tool.name, tool.risk.name, "fail", task_id=ctx.task_id,
                                                review_id=review_id, summary=scrubbed, latency_ms=ms))
        if review_id:
            await aw(self.reviews.finish(review_id, FAILED, code))
        await self._audit(ctx, "tool.call", tool.name, "fail", code, ms, meta)
        if self.suggest is not None and code in NOT_FOUND_CODES:
            try:
                scrubbed += await self.suggest.hint(tool.name, args or {})
            except Exception:  # noqa: BLE001 - a hint is a courtesy; the real error still goes out
                log.debug("did-you-mean hint failed", exc_info=True)
        return ExecResult("error", reason=scrubbed, error_code=code, receipt_id=rec["id"] if rec else None)

    @staticmethod
    async def _preview(tool, args, name) -> str:
        if tool.preview_fn is not None:
            try:
                return await xcall(tool.preview_fn, args)
            except Exception:  # noqa: BLE001 - a preview must never block the review
                log.debug("preview failed for %s", name, exc_info=True)
        return f"{name} {sorted(args)}"

    # ---- review resolution
    @aio.dual
    async def resolve(self, review_id: str, approve: bool, *, version: int | None = None,
                      current_account: str | None = None, ctx: Ctx | None = None, allow_domain: bool = False) -> ExecResult:
        """Approve (run the reviewed action) or reject. `allow_domain` also records an `interact` grant for the domain the review
        was proposed for - only when the review was a plain "first use of this site" review of a low-risk interact tool; it is
        ignored for anything riskier, for other grant kinds, and on rejection. Approving a review that is no longer pending
        (executed, rejected, expired...) stays a Conflict: a second approval must never look like a second send."""
        if not approve:
            await aw(self.reviews.reject(review_id))
            return ExecResult("denied", review_id=review_id, reason="rejected by user")
        if current_account is None:
            rv0 = await aw(self.reviews.get(review_id))
            t0 = self.reg.get(rv0["tool"])
            if t0.account_fn is not None:   # the account the action was prepared for must still be the connected one
                try:
                    current_account = await xcall(t0.account_fn, rv0.get("args") or {}) or ""
                except Exception:  # noqa: BLE001
                    current_account = ""
        rv = await aw(self.reviews.approve(review_id, version=version, current_account=current_account))
        ctx = await self._ctx(ctx or Ctx(task_id=rv["task_id"], account=rv["account"]), None)
        if ctx.paused:
            await aw(self.reviews.finish(review_id, FAILED, "paused"))
            return ExecResult("denied", review_id=review_id, reason="agent paused", error_code="POLICY_DENIED")
        tool = self.reg.get(rv["tool"])
        granted = await self._grant_from_review(rv, tool) if allow_domain else None
        try:
            tool = dataclasses.replace(tool, risk=Risk[rv["risk"]])  # the risk that was reviewed
        except KeyError:
            pass
        args = rv["args"]
        if tool.rebind_fn is not None and rv.get("target"):
            try:   # the page may have changed while the review waited: find the SAME thing again or refuse (PB-12)
                args = await xcall(tool.rebind_fn, dict(args), rv["target"]) or args
            except AppError as e:
                await aw(self.reviews.finish(review_id, FAILED, e.code))
                await self._audit(ctx, "tool.call", tool.name, "fail", e.code)
                return ExecResult("error", review_id=review_id, reason=e.message, error_code=e.code, granted_domain=granted)
        res = await self._run(tool, args, ctx, None, review_id, time.monotonic(),
                              {"risk": tool.risk.name, "decision": "review-approved"})
        res.granted_domain = granted
        return res

    async def _grant_from_review(self, rv: dict, tool) -> str | None:
        """PB-05: "approve and allow this site". Only a first-interaction review of an `interact` tool whose reviewed risk is
        at most WRITE_LOCAL qualifies; the grant is for the domain recorded when the review was proposed (never re-derived
        from the page as it is now)."""
        domain = (rv.get("domain") or "").strip()
        try:
            risk = Risk[rv["risk"]]
        except KeyError:
            return None
        if (self.grants is None or not domain or "interact" not in tool.tags or risk > Risk.WRITE_LOCAL
                or not str(rv.get("reason", "")).startswith("first 'interact' use of")):
            return None
        await aw(self.grants.allow(domain, "interact", source="review"))
        return domain

    @aio.dual
    async def undo(self, receipt_id: str) -> ExecResult:
        rec = await aw(self.receipts.get(receipt_id))
        if not rec["undo"] or rec["undone"]:
            raise Conflict("nothing to undo")
        tool = self.reg.get(rec["undo"]["tool"])
        if tool.undo is None:
            raise Conflict("tool has no undo")
        await xcall(tool.undo, rec["undo"]["args"])
        await aw(self.receipts.mark_undone(receipt_id))
        if self.audit:
            await aw(self.audit.record("user", "tool.undo", tool.name))
        return ExecResult("ok", receipt_id=receipt_id)
