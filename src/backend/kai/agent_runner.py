"""Crash-resilient agent runner: event-sourced steps and approval resume (RT-05, PRT-07, PRF-41).

`AgentRunner.run` drives one `AgentLoop` and records every executed step in `agent_steps` (index, action, status, the
rendered observation, the review id). When the loop stops on a review, the open step is the one row with status
`awaiting_approval`.

`AgentRunner.resume` continues that run later, possibly in a new process:
- the run's state (goal, pinned lines, `Ctx`, taint) comes from the caller's `load_state(run_id)` (read from the
  `agent_run` row), never from fresh defaults: a fresh `TaintTracker` would forget that the run read untrusted
  text before a write;
- the review is settled through `Executor.resolve(review_id, approved)` (or the caller passes the outcome when the UI
  already resolved it), never by calling `execute` again, which would open a second review;
- the step history is rebuilt from the log (denied and still-open rows left out), the approved action carries
  `APPROVED_NOTE` so the loop never repeats it, and every RESULT line is capped at `RESULT_CAP` characters;
- step indexes continue after the last recorded one, the loop gets only the remaining step budget, and `on_step` stays
  wired, so a second review in the continued run is recorded and can be resumed the same way.

Every side effect still goes through the executor (the loop's `execute`, and `resolve`).

Wired in Phase 2 (PRF-50): one runner is built in `services.py` (`svc.agent_runner`).
- Chat and desktop runs are driven by `Cognition.stream` (its own loop, tier escalation, critic). At a pause they hand the
  steps that loop executed to `adopt`, so the run is resumed here like any other.
- Browser runs keep their own history convention (`ResumeState.history_has_steps`, `keep_going`, `budget`) and pass
  their per-run gate, progress detector and deadline as `loop_kw`.
- A review already settled by the review API is never resolved again: its `ExecResult` comes in as `resolved=`, and
  without one a review that is no longer pending is read back from its row (`outcome_of_review`).
"""
from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from .agent_loop import APPROVED_NOTE, Act, AgentLoop, LoopResult, render_observation
from .agent_steps import AWAITING, COMPLETED, DENIED, FAILED, AgentStepStore, status_for
from .errors import NotFound
from .executor import ExecResult
from .llm import aw
from .policy import Ctx
from .taint import TaintTracker
from .tools_registry import ToolRegistry
from .xcall import xcall

log = logging.getLogger(__name__)

RESULT_CAP = 6000


@dataclass
class ResumeState:
    """What a paused run needs to continue, built from the `agent_run` row saved at pause time."""
    goal: str
    ctx: Ctx
    tracker: TaintTracker
    pinned: list[str] = field(default_factory=list)
    history: list[str] = field(default_factory=list)   # lines the first `run` was given before its own steps
    steps_used: int = 0
    max_steps: int = 25
    tools_filter: Any = None
    # The caller's own history convention (browser runs): `history` already holds every finished step's lines, including
    # the paused ACTION and its REVIEW_REQUIRED result; only the settled outcome is added (not rebuilt from the step log).
    history_has_steps: bool = False
    # A refused, failed or uncertain review is noted ("do not retry it") and the loop continues; default: the run stops.
    keep_going: bool = False
    # Remaining loop steps in the caller's own accounting (browser: actions left); default `max_steps` - steps so far.
    budget: int | None = None


LoadState = Callable[[str], "ResumeState | Awaitable[ResumeState]"]


def action_line(action: dict[str, Any]) -> str:
    """The exact ACTION line `AgentLoop` writes, so `_approved_actions` recognises a rebuilt approved step."""
    return f"ACTION {action.get('tool', '')} {json.dumps(action.get('args', {}), default=str)[:300]}"


def history_from_steps(rows: list[dict[str, Any]]) -> list[str]:
    """ACTION/RESULT lines for the finished steps of a run. Denied and still-awaiting rows are left out; an approved
    step that really ran gets the `APPROVED_NOTE` line between its ACTION and RESULT (an approved step that failed does
    not: the note would tell the model the action was performed)."""
    out: list[str] = []
    for s in rows:
        if s["status"] in (AWAITING, DENIED):
            continue
        res = s.get("result") or {}
        out.append(action_line(s["action"]))
        if res.get("approved") and s["status"] == COMPLETED:
            out.append(f"{APPROVED_NOTE} and the action was performed")
        out.append(f"RESULT {str(res.get('observation', ''))[:RESULT_CAP]}")
    return out


def outcome_of_review(row: dict[str, Any]) -> ExecResult:
    """The `ExecResult` of a review someone else already settled (the review API, a test, another process), read back
    from its row, so a resume never calls `Executor.resolve` a second time (Conflict, or worse, a second send)."""
    rid, status, result = row.get("id"), str(row.get("status") or ""), str(row.get("result") or "")
    if status == "executed":
        return ExecResult("ok", value=result or "the action was performed", review_id=rid)
    if status in ("uncertain", "approved"):   # approved = still executing elsewhere: its outcome is not known here
        return ExecResult("uncertain", review_id=rid, reason=result or "the outcome is not known")
    if status == "failed":
        return ExecResult("error", review_id=rid, reason=result or "the approved action failed",
                          error_code="POLICY_DENIED" if result == "paused" else None)
    return ExecResult("denied", review_id=rid, reason=f"review {status or 'unknown'}")


def _refusal_note(res: Any, approved: bool) -> str:
    """What a run that keeps going is told about a reviewed action that did not run (it must not try it again)."""
    if not approved or res.status == "denied":
        return f"RESULT the user did not approve the action ({getattr(res, 'reason', '') or 'rejected'}); do not retry it"
    if res.status == "uncertain":
        return "RESULT UNCERTAIN_WRITE: the action may or may not have happened; do not retry"
    return f"RESULT ERROR: the approved action failed ({getattr(res, 'reason', '')}); do not retry it"


def _result(res: Any, **extra: Any) -> dict[str, Any]:
    return {"exec_status": res.status, "observation": render_observation(res)[:RESULT_CAP],
            "error_code": getattr(res, "error_code", None), **extra}


class AgentRunner:
    def __init__(self, steps: AgentStepStore, executor: Any, registry: ToolRegistry, *,
                 on_step: Callable[[int, Act, Any], Any] | None = None, loop_opts: dict[str, Any] | None = None):
        """`on_step(step_index, act, res)` is called after a step is recorded (live UI); `loop_opts` go to every
        `AgentLoop` this runner builds (killswitch, max_risk, tool_cache, scope, deadline, compactor-carrying model...)."""
        self.steps = steps
        self.executor = executor
        self.registry = registry
        self.on_step = on_step
        self.loop_opts = dict(loop_opts or {})

    # ------------------------------------------------------------------ run
    async def run(self, run_id: str, goal: str, model: Any, *, pinned: list[str] | None = None,
                  history: list[str] | None = None, ctx: Ctx, tracker: TaintTracker, max_steps: int = 25,
                  tools_filter: Any = None, on_step: Callable[[int, Act, Any], Any] | None = None,
                  loop_kw: dict[str, Any] | None = None) -> LoopResult:
        """Run the loop from the start. `ctx` and `tracker` are the caller's (the run row saves them at a pause).
        The result's `steps` is the run's total step count so far: save it as `steps_used`.
        `on_step` is this call's own observer (called after the runner's); `loop_kw` are this call's extra `AgentLoop`
        options (a per-run pause gate, a progress detector, a deadline), laid over the runner's `loop_opts`."""
        base = await self.steps.last_index(run_id)
        return await self._loop(run_id, goal, model, base=base, budget=max_steps, pinned=pinned,
                                history=list(history or []), ctx=ctx, tracker=tracker, tools_filter=tools_filter,
                                on_step=on_step, loop_kw=loop_kw)

    async def adopt(self, run_id: str, steps: list[dict[str, Any]]) -> int:
        """Record steps a loop outside this runner already executed, so a pause there can be resumed here. Chat and
        desktop runs are driven by `Cognition.stream` (its own `AgentLoop`); they collect each step from its events and
        hand them over at a pause. Each item: `tool`, `args`, `status` (the `ExecResult` status), `observation`,
        `review_id`, `error_code`. Indexes continue after the run's last recorded step. Returns the last index."""
        idx = await self.steps.last_index(run_id)
        for s in steps:
            idx += 1
            exec_status = str(s.get("status") or "ok")
            await self.steps.record(run_id, idx, {"tool": s.get("tool", ""), "args": dict(s.get("args") or {})},
                                    status_for(exec_status),
                                    {"exec_status": exec_status, "observation": str(s.get("observation", ""))[:RESULT_CAP],
                                     "error_code": s.get("error_code")},
                                    review_id=s.get("review_id") if exec_status == "review" else None)
        return idx

    # ------------------------------------------------------------------ resume
    async def resume(self, run_id: str, *, approved: bool, model: Any, load_state: LoadState,
                     resolved: Any = None, on_step: Callable[[int, Act, Any], Any] | None = None,
                     loop_kw: dict[str, Any] | None = None) -> LoopResult:
        """Continue a run paused on a review. `resolved` is the `ExecResult` of a review the caller already settled
        (the review API runs `Executor.resolve` when the user clicks); without it a review that is no longer pending is
        read back from its row, and only a still-pending one is resolved here: a review is never resolved twice.
        Raises `ValueError` when the run has no step awaiting approval."""
        open_step = await self.steps.awaiting(run_id)
        if not open_step or not open_step.get("review_id"):
            raise ValueError(f"run {run_id} has no step awaiting approval")
        state: ResumeState = await xcall(load_state, run_id)
        review_id = open_step["review_id"]
        base = max(int(state.steps_used), int(open_step["step_index"]))
        if resolved is None:
            resolved = await self._settle(review_id, approved, state.ctx)

        refused = not approved or resolved.status == "denied"
        if refused:
            await self.steps.finish(open_step["id"], DENIED, _result(resolved, approved=False))
            if approved and getattr(resolved, "error_code", None) == "POLICY_DENIED":   # the agent is paused
                return LoopResult("paused", "Agent is paused.", self._hist(state, await self.steps.steps(run_id)), review_id, base)
        elif resolved.status != "ok":   # error or uncertain: never retried behind the user's back
            await self.steps.finish(open_step["id"], FAILED, _result(resolved, approved=True))
        else:
            await self.steps.finish(open_step["id"], COMPLETED, _result(resolved, approved=True))
        rows = await self.steps.steps(run_id)
        ran = resolved.status == "ok" and not refused
        if not ran and not state.keep_going:
            hist = self._hist(state, rows)
            if refused:
                return LoopResult("denied", "You did not approve that action, so I stopped here.", hist, review_id, base)
            text = ("The approved action may or may not have happened; I'm stopping here rather than retry it."
                    if resolved.status == "uncertain" else f"The approved action failed: {getattr(resolved, 'reason', '')}")
            return LoopResult("error", text, hist, review_id, base)
        if state.history_has_steps:   # the caller's history holds the paused ACTION: only its outcome is added
            note = (f"{APPROVED_NOTE} and the action was performed: {render_observation(resolved)[:1500]}" if ran
                    else _refusal_note(resolved, approved))
            hist = [*state.history, note]
        else:   # rebuilt from the log: the approved step carries APPROVED_NOTE already; a refusal is noted after it
            hist = self._hist(state, rows) + ([] if ran else [_refusal_note(resolved, approved)])
        budget = int(state.budget) if state.budget is not None else int(state.max_steps) - base
        if budget <= 0:
            return LoopResult("max_steps", "Step limit reached before finishing.", hist, steps=base)
        return await self._loop(run_id, state.goal, model, base=base, budget=budget, pinned=state.pinned, history=hist,
                                ctx=state.ctx, tracker=state.tracker, tools_filter=state.tools_filter,
                                on_step=on_step, loop_kw=loop_kw)

    @staticmethod
    def _hist(state: ResumeState, rows: list[dict[str, Any]]) -> list[str]:
        return list(state.history) if state.history_has_steps else state.history + history_from_steps(rows)

    async def _settle(self, review_id: str, approved: bool, ctx: Ctx) -> Any:
        """The review's outcome: read back when someone already decided it, resolved here only while it is pending."""
        reviews = getattr(self.executor, "reviews", None)
        row = None
        if callable(getattr(reviews, "get", None)):
            try:
                row = await aw(reviews.get(review_id))
            except NotFound:
                row = None
        if isinstance(row, dict) and row.get("status") not in (None, "pending"):
            return outcome_of_review(row)
        return await aw(self.executor.resolve(review_id, approved, ctx=ctx))

    # ------------------------------------------------------------------ shared
    async def _loop(self, run_id, goal, model, *, base, budget, pinned, history, ctx, tracker, tools_filter,
                    on_step=None, loop_kw=None) -> LoopResult:
        pending: dict[str, Any] = {}

        async def observe(step: int, act: Act, res: Any) -> None:
            idx = base + step
            review_id = res.review_id if res.status == "review" else None
            if review_id:
                pending.update(idx=idx, act=act, res=res)
            await self.steps.record(run_id, idx, {"tool": act.tool, "args": act.args}, status_for(res.status),
                                    _result(res), review_id=review_id)
            if review_id:
                pending["recorded"] = True
            if self.on_step is not None:
                await aw(self.on_step(idx, act, res))
            if on_step is not None:
                await aw(on_step(idx, act, res))

        loop = AgentLoop(model=model, executor=self.executor, registry=self.registry, max_steps=budget,
                         on_step=observe, **{**self.loop_opts, **(loop_kw or {})})
        res = await aw(loop.run(goal, ctx=ctx, tracker=tracker, history=history, pinned=list(pinned or []),
                                tools_filter=tools_filter))
        if res.status == "awaiting_review" and pending and not pending.get("recorded"):
            # the loop swallows observer errors; without this row the run could never be resumed
            act, r = pending["act"], pending["res"]
            await self.steps.record(run_id, pending["idx"], {"tool": act.tool, "args": act.args}, AWAITING,
                                    _result(r), review_id=r.review_id)
        res.steps = base + res.steps
        return res
