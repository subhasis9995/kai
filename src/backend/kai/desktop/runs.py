"""Durable desktop runs (PC-35, spec C-D5): `kind="desktop"` over the generic `RunStore`, driven by
`Cognition` scoped to just the `desktop_*` tools - the perceive -> decide -> act -> re-perceive loop is
`Cognition`'s own `AgentLoop`, not a bespoke loop written here.

`browser.runs.BrowserRuns` is the persistence-shape template (start/resume/cancel/join/aclose delegate
to a composed `RunStore`, C-R2's own precedent), but its `_execute` calls a custom `browser.agent`
driver whose result carries a `.trace` list - `Cognition.run()` returns a plain `LoopResult` with no
such field. The direct precedent for driving `Cognition` from a durable-run adapter is PC-22's
`_chat_answer._drive_cognition`: it consumes `Cognition.stream()`'s events, builds `history` (ACTION/
RESULT lines, the same convention `browser/runs.py` and `automation/routines.py` use for resumability)
and stops at exactly one of `_paused` (awaiting_review/needs_user) or `_done`. This module follows that
same shape, and additionally folds the same events into a structured `trace` list (RunStore's `trace`
column, already used by `BrowserRuns`) so `GET /api/runs/{id}` and a live `desktop_step` bus event have
a step-by-step record too - no new mechanism, just recording the events PC-22 already receives."""
from __future__ import annotations

import asyncio
import inspect
import json
import logging

from .. import aio
from .. import log as _log
from ..agent_loop import render_observation
from ..agent_runner import ResumeState
from ..agent_scope import AgentScope
from ..errors import Conflict
from ..llm import aiter_any
from ..policy import Ctx
from ..runs import ACTIVE, RESUMABLE, RunStore, normalize_status
from ..store import dbcall
from ..taint import TaintTracker
from ..tools_registry import Risk, ToolRegistry
from ..xcall import xcall

log = logging.getLogger("kai.desktop.runs")
__all__ = ["ACTIVE", "RESUMABLE", "DesktopRuns", "scoped_registry"]


def scoped_registry(registry: ToolRegistry) -> ToolRegistry:
    """A registry containing only `desktop_*` tools (plus `request_user`, if registered elsewhere) -
    built from the SAME `Tool` objects as the full registry, so risk_fn/policy/probes are unchanged.
    A desktop run's `Cognition` instance is built once over this scoped registry at wiring time
    (`services.py`), so the model driving it can never reach mail/browser/coder tools even if it tries -
    the whole point of scoping (per the task) rather than relying on `max_risk` alone, which only
    limits risk tier, not which subsystem a tool belongs to."""
    scoped = ToolRegistry()
    for t in registry.list():
        if t.name.startswith("desktop_") or t.name == "request_user":
            scoped.register(t, replace=True)
    return scoped


class DesktopRuns:
    """Thin `kind="desktop"` adapter over the generic `RunStore`: persistence/supervision lives in
    `RunStore`; "what one step does" is `Cognition.stream()` over the desktop tool scope."""

    KIND = "desktop"

    def __init__(self, store, cognition, ctx_factory=None, bus=None, notifier=None, audit=None,
                run_async=True, max_concurrent=3, runner=None):
        self.st, self.cognition = store, cognition
        self.runner = runner  # AgentRunner (PRF-50) or None: steps go to the run's step log, a review resumes through it
        self.ctx_factory = ctx_factory or (lambda goal: Ctx(user_text=goal))
        self.bus, self.notifier, self.audit, self.run_async = bus, notifier, audit, run_async
        self.max_concurrent = max_concurrent
        self._store = RunStore(store, bus=bus)

    # ---- persistence (delegated to the generic store, scoped to this adapter's kind)
    @dbcall
    def get(self, rid: str) -> dict:
        return self._store.get(rid)

    @dbcall
    def list(self, limit: int = 50) -> list[dict]:
        return self._store.list(kind=self.KIND, limit=limit)

    @staticmethod
    def _summary(d):
        return RunStore._summary(d)

    async def _asave(self, rid, **cols):
        await self._store.aupdate(rid, **cols)

    async def _aaudit(self, *a, **k):
        await aio.run_blocking(lambda: self._audit(*a, **k))

    # ---- lifecycle
    @aio.dual
    async def start(self, goal: str) -> dict:
        if self._store.alive_count() >= self.max_concurrent:
            raise Conflict("too many desktop runs are active", "Wait for one to finish or cancel it")
        rid = await self._store.acreate(self.KIND, goal)
        await self._aaudit("desktop.run.start", rid)
        await self._spawn(rid, [], [], TaintTracker())
        return await aio.run_blocking(self.get, rid)

    async def resume_for_review(self, review_id: str, resolved=None):
        """A review was just decided: continue the desktop run parked on exactly that review (PRF-50; None when none is)."""
        rows = await aio.run_blocking(self.list)
        run = next((r for r in rows if r.get("review_id") == review_id and r["status"] == "awaiting_review"), None)
        if run is None:
            return None
        try:
            return await self.resume(run["id"], resolved=resolved)
        except Conflict:
            return None

    @aio.dual
    async def resume(self, rid: str, note: str = "", resolved=None) -> dict:
        """Continue a waiting/paused run. `resolved` (PRF-50): the review API's `ExecResult` for the review it waits on."""
        r = await aio.run_blocking(self.get, rid)
        if r["status"] not in RESUMABLE:
            raise Conflict(f"run is {r['status']}", "Only waiting or paused runs can continue")
        hist, trace = list(r["history"]), list(r["trace"])
        review = None
        if r["status"] == "awaiting_review" and r["review_id"]:
            status = (await xcall(self.cognition.executor.reviews.get, r["review_id"]))["status"]
            if status == "pending":
                raise Conflict("the review is still waiting for your decision", "Approve or reject it first")
            for row in reversed(trace):  # the reviewed step ran (or not) outside the loop: fix its trace status
                if row.get("status") == "review":
                    row["status"] = "ok" if status == "executed" else "rejected" if status != "uncertain" else "uncertain"
                    break
            note_line = {"executed": "RESULT the user approved and the action was performed",
                         "uncertain": "RESULT UNCERTAIN_WRITE: the action may or may not have happened; do not retry",
                         }.get(status, f"RESULT the user did not approve the action ({status}); do not retry it")
            if self.runner is not None and await self.runner.steps.awaiting(rid) is not None:
                # PRF-50: AgentRunner.resume settles the open step (never resolving the review twice) and adds the outcome
                review = {"approved": status not in ("rejected", "expired", "superseded"), "resolved": resolved}
            else:
                hist.append(note_line)
        elif r["status"] == "needs_user":
            hist.append("RESULT the user has finished the step you asked for" + (f": {note[:300]}" if note else "") +
                        ". Take a fresh desktop_perceive before acting.")
        elif r["status"] == "paused" and note:
            hist.append(f"NOTE from the user: {note[:300]}")
        t = TaintTracker()
        t.tainted = bool(r["tainted"])
        t.sources = list(r["taint_sources"])
        await self._asave(rid, status="running", reason="", review_id=None, trace=trace)
        await self._spawn(rid, hist, trace, t, review=review)
        return await aio.run_blocking(self.get, rid)

    @dbcall
    def cancel(self, rid: str) -> dict:
        """Ask the run to stop at its next tool boundary (no thread or task is killed mid-action)."""
        r = self._store.cancel(rid)
        self._audit("desktop.run.cancel", rid)
        return r

    @aio.dual
    async def join(self, rid, seconds=60):
        await self._store.join(rid, seconds)

    @aio.dual
    async def aclose(self, grace: float = 5.0):
        await self._store.aclose(grace)

    # ---- execution
    async def _spawn(self, rid, history, trace, tracker, review=None):
        coro = self._execute(rid, history, trace, tracker, review)
        if not self.run_async:
            return await coro
        self._store.spawn_task(rid, coro, name=f"desktop-run-{rid}")

    async def _execute(self, rid, history, trace, tracker, review=None):
        token = _log.set_turn(f"run-{rid}")   # AG-11: the run's model calls carry its id in the usage ledger
        try:
            await self._execute_run(rid, history, trace, tracker, review)
        finally:
            _log.reset_turn(token)

    def _scope(self) -> AgentScope:
        """PRF-50: the desktop tool scope for a loop the shared runner builds over the FULL registry - hidden from the model
        (allowed_tools) and enforced by the executor (Ctx.scope), like the scoped registry of the Cognition path."""
        tools = list(self.cognition.registry.list())
        names = frozenset(t.name for t in tools)
        return AgentScope("desktop", allowed_tools=names, risk_ceiling=max((t.risk for t in tools), default=Risk.READ))

    async def _resume_review(self, rid, goal, ctx, tracker, history, trace, review, on_publish):
        """Continue a run parked on a review through `AgentRunner.resume`; returns the `_drive`-shaped terminal event."""
        pinned = await self.cognition.resume_pinned(goal)
        state = ResumeState(goal=goal, ctx=ctx, tracker=tracker, pinned=pinned, history=list(history),
                            tools_filter=sorted(self._scope().allowed_tools), history_has_steps=True, keep_going=True,
                            budget=int(getattr(self.cognition, "max_steps", 12)))

        def on_step(idx, act, res):
            obs = render_observation(res)
            trace.append({"type": "tool_call", "tool": act.tool, "args": act.args, "status": "ok"})
            on_publish({"type": "tool_call", "tool": act.tool, "args": act.args})
            if res.status == "review":
                trace.append({"type": "review", "review_id": res.review_id, "status": "review", "reason": res.reason})
            else:
                trace.append({"type": "tool_result", "tool": act.tool, "response": obs})
                on_publish({"type": "tool_result", "tool": act.tool, "response": obs})

        res = await self.runner.resume(rid, approved=bool(review.get("approved")), model=self.cognition.loop_model(),
                                       load_state=lambda _rid: state, resolved=review.get("resolved"), on_step=on_step,
                                       loop_kw={"scope": self._scope()})
        history[:] = list(res.history)
        if res.status == "awaiting_review":
            step = await self.runner.steps.awaiting(rid)
            obs = str(((step or {}).get("result") or {}).get("observation") or "")
            return {"type": "_paused", "status": "awaiting_review", "review_id": res.review_id,
                    "reason": obs.split("): ", 1)[1] if "): " in obs else res.final}
        if res.status == "needs_user":
            trace.append({"type": "needs_user", "reason": res.final})
            return {"type": "_paused", "status": "needs_user", "reason": res.final}
        return {"type": "_done", "status": res.status, "text": res.final, "reason": res.reason or res.final, "steps": res.steps}

    async def _execute_run(self, rid, history, trace, tracker, review=None):
        r = await aio.run_blocking(self.get, rid)
        ctx = self.ctx_factory(r["goal"])
        ctx.task_id = None

        def on_publish(ev):
            if self.bus:
                self.bus.publish("desktop_step", {"run": rid, **ev})

        steps: list[dict] = []   # PRF-50: what the Cognition loop executed, adopted into the step log at a pause
        try:
            outcome = None
            if review is not None and self.runner is not None:
                outcome = await self._resume_review(rid, r["goal"], ctx, tracker, history, trace, review, on_publish)
            else:
                async for ev in self._drive(r["goal"], ctx, tracker, history, trace, steps):
                    if ev["type"] in ("_paused", "_done"):
                        outcome = ev
                    else:
                        on_publish(ev)
        except asyncio.CancelledError:
            await self._asave(rid, status="cancelled", history=history, trace=trace[-500:])
            raise
        except Exception:  # noqa: BLE001 - a run must always end in a recorded state
            log.exception("desktop run crashed")
            await self._asave(rid, status="error", final="The desktop run failed unexpectedly.",
                              history=history, trace=trace[-500:])
            return
        status, detail = ("cancelled", "") if self._store.is_cancelled(rid) else normalize_status(outcome["status"])
        cols = dict(status=status, history=history, trace=trace[-500:],
                   tainted=int(tracker.tainted), taint_sources=tracker.sources)
        if status in ("awaiting_review", "needs_user") and steps and self.runner is not None:
            await self.runner.adopt(rid, steps)   # PRF-50: the pause can be resumed through the runner
        if status == "awaiting_review":
            cols.update(review_id=outcome["review_id"], reason=outcome["reason"][:300])
        elif status == "needs_user":
            cols.update(reason=outcome["reason"][:300])
        else:
            cols.update(final=outcome.get("text", ""), steps=outcome.get("steps", 0))
            if status == "stalled":   # AG-3: why the loop guard stopped it
                cols.update(reason=(outcome.get("reason") or detail or outcome.get("text", ""))[:300])
        await self._asave(rid, **cols)
        if status == "stalled" and not r.get("auto_resumed"):   # AG-3: one silent retry, like browser runs (PB-19)
            await self._asave(rid, auto_resumed=1)
            try:
                await self.resume(rid)
            except Conflict:
                pass
            return
        await self._aaudit("desktop.run.end", rid, outcome="ok" if status == "done" else "skipped", meta={"status": status})
        if self.notifier and status in ("needs_user", "awaiting_review"):
            title = "Desktop needs you" if status == "needs_user" else "Approval needed"
            body = (outcome.get("text") or outcome.get("reason") or "")[:140]
            res_notif = self.notifier.notify(title, body, kind="needs_you", run=rid)
            if inspect.isawaitable(res_notif):
                await res_notif

    async def _drive(self, goal, ctx, tracker, hist, trace, steps=None):
        """Drive one `Cognition.stream()` call, appending ACTION/RESULT lines to `hist` (mutated in
        place, the resumability convention `browser/runs.py`/`automation/routines.py`/PC-22's chat runs
        all already use) and structured step records to `trace` (mutated in place). Ends by yielding
        exactly one terminal event: `_paused` (awaiting_review/needs_user, only reachable with
        `runner="loop"`) or `_done` (status "done" if a Final was reached, else "error" - mirrors
        `_chat_answer._drive_cognition`'s own error/done split). `steps` (PRF-50), when given, collects each executed step
        for `AgentRunner.adopt`."""
        ans_parts, n_steps = [], 0
        end_status, end_text = "error", ""
        async for ev in aiter_any(self.cognition.stream(goal, ctx, tracker=tracker, runner="loop", history=list(hist))):
            n_steps += 1
            ev_type = ev.get("type")
            if ev_type == "tool_call":
                tool, args = ev.get("tool", ""), ev.get("args", {})
                hist.append(f"ACTION {tool} {json.dumps(args, default=str)[:300]}")
                trace.append({"type": "tool_call", "tool": tool, "args": args, "status": "ok"})
                if steps is not None:
                    steps.append({"tool": tool, "args": dict(args or {}), "status": "ok", "observation": ""})
                yield {"type": "tool_call", "tool": tool, "args": args}
            elif ev_type == "tool_result":
                hist.append(f"RESULT {ev.get('response')}")
                trace.append({"type": "tool_result", "tool": ev.get("tool"), "response": ev.get("response")})
                if steps:
                    steps[-1].update(status=ev.get("status") or "ok", observation=str(ev.get("response", "")),
                                     error_code=ev.get("error_code"))
                yield {"type": "tool_result", "tool": ev.get("tool"), "response": ev.get("response")}
            elif ev_type == "review":
                review_id, reason = ev.get("review_id"), ev.get("text", "")
                hist.append(f"RESULT REVIEW_REQUIRED (review {review_id}): {reason}")
                trace.append({"type": "review", "review_id": review_id, "status": "review", "reason": reason})
                if steps:
                    steps[-1].update(status="review", review_id=review_id, observation=f"REVIEW_REQUIRED (review {review_id}): {reason}")
                yield {"type": "_paused", "status": "awaiting_review", "review_id": review_id, "reason": reason}
                return
            elif ev_type == "final":
                ans_parts.append(ev.get("text", ""))
            elif ev_type == "error":
                if ev.get("status") == "needs_user":
                    trace.append({"type": "needs_user", "reason": ev.get("error", "")})
                    yield {"type": "_paused", "status": "needs_user", "reason": ev.get("error", "")}
                    return
                trace.append({"type": "error", "error": ev.get("error", "")})
                if ev.get("status") and not ans_parts:   # AG-3: keep why the loop ended (stalled, max_steps...), not just "error"
                    end_status, end_text = ev["status"], ev.get("error", "")
        if ans_parts:
            yield {"type": "_done", "status": "done", "text": "".join(ans_parts), "steps": n_steps}
        else:
            yield {"type": "_done", "status": end_status, "text": end_text, "reason": end_text, "steps": n_steps}

    def _audit(self, action, target, outcome="ok", meta=None):
        if self.audit:
            self.audit.record("user", action, target, outcome=outcome, meta=meta)
