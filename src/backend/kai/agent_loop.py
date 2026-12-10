"""Generic observe-act loop over the Executor (A-BR5 foundation, A-EV1 harness).

Model protocol: `next(goal, history, tools) -> Act(tool, args) | Final(text)`.
Every action goes through Executor (policy, taint, review, receipts, audit, scope). The loop never decides permissions.
Statuses (a subset of `runs.RunStatus`): done | awaiting_review | paused | stalled | max_steps | needs_user | error.
A loop guard (repeat, oscillation, the same failure twice) ends `stalled` with the detail in `LoopResult.reason` (AG-3).

Context (AG-1): `run(..., pinned=[...])` lines (date, background, conversation, playbook, scope persona, fetch-first rule)
are shown at every step, before the steps, and are never compacted or evicted; only step lines are compacted."""
import datetime
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field

from . import aio, prompts, workmem
from .context_compactor import (  # noqa: F401 - APPROVED_NOTE is re-exported (callers import it from here)
    APPROVED_NOTE,
    ContextCompactor,
    fit_history,
    render_steps,
    split_pinned,
)
from .errors import AppError, BadOutput, PolicyDenied
from .executor import ExecResult
from .jsonx import first_json_object
from .llm import aw
from .policy import Ctx
from .taint import TaintTracker, wrap_untrusted
from .tools_registry import INTERNAL_TAG, Risk, Untrusted
from .xcall import xcall

log = logging.getLogger("kai.agent")
SCRATCH_SCHEMA = workmem.SCHEMA


@dataclass
class Act:
    tool: str
    args: dict = field(default_factory=dict)


@dataclass
class Final:
    text: str


@dataclass
class LoopResult:
    status: str
    final: str = ""
    history: list = field(default_factory=list)
    review_id: str | None = None
    steps: int = 0
    meta: dict | None = None  # C-B6: e.g. {"critic": {...}} - optional, no existing caller sets or reads it
    reason: str = ""          # AG-3: why a loop guard stopped it (`stalled`), for `agent_run.reason`


class ScriptedModel:
    """Deterministic fake model for tests/CI: replays Act/Final items; records what it was shown."""

    def __init__(self, script):
        self.script, self.seen = list(script), []

    @aio.dual
    async def next(self, goal, history, tools):
        self.seen.append(list(history))
        if not self.script:
            return Final("script exhausted")
        item = self.script.pop(0)
        return item(history) if callable(item) else item


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)
_DEC = json.JSONDecoder(strict=False)


class LLMActionModel:
    """Real model adapter: asks the LLM (via `ask(kind, prompt) -> str`) for one JSON action; one repair retry."""

    def __init__(self, ask, kind="agent_step", prompt="agent_step", compactor=None, tool_renderer=None,
                 max_prompt_chars: int | None = None):
        self.ask, self.kind, self.prompt = ask, kind, prompt
        self.max_prompt_chars = max_prompt_chars  # PT-11a: a small local context window; None = no limit
        self._render_tools = tool_renderer or self.render_tools   # a caller with a long tool set passes a shorter rendering
        # AG-1: the default keeps pinned lines whole and folds old steps into a summary on THIS model's ask - only a small
        # (local) window ever summarises; a caller with its own memory shape (browser/memory.py) passes a compactor
        self._compact = compactor or ContextCompactor(ask if max_prompt_chars else None)

    @staticmethod
    def parse(text: str):
        d = first_json_object(text, predicate=lambda x: isinstance(x.get("final"), str) or isinstance(x.get("tool"), str))
        if isinstance(d, dict):
            if isinstance(d.get("final"), str):
                return Final(d["final"])
            if isinstance(d.get("tool"), str):
                return Act(d["tool"], d.get("args") if isinstance(d.get("args"), dict) else {})
        raise BadOutput("no JSON action in model reply")

    @staticmethod
    def _arg_type(spec: dict) -> str:
        if "enum" in spec:
            return "|".join(map(str, spec["enum"][:8]))
        types = [s.get("type") for s in spec.get("anyOf", []) if s.get("type") not in (None, "null")]
        return spec.get("type") or "|".join(types) or "any"

    @staticmethod
    def render_tools(tools, describe: bool = True) -> str:
        """One line per tool: name, risk, `arg:type` (`?` = optional) and the description's first sentence.
        The raw JSON schema (pydantic titles, defaults) made 101 tools ~20k chars - most of an 8192-token
        window (PT-11a). AG-17: one canonical (name) order so the prompt prefix is stable; the brain's picks are a
        `Suggested tools:` line after the block (from each schema's `suggested` rank, set by the loop)."""
        out = []
        for t in sorted(tools, key=lambda x: x["name"]):
            params = t.get("parameters") or {}
            req = set(params.get("required", []))
            args = ", ".join(f"{k}{'' if k in req else '?'}:{LLMActionModel._arg_type(v or {})}"
                             for k, v in params.get("properties", {}).items())
            desc = re.split(r"(?<=[.;])\s", (t.get("description") or "").strip(), maxsplit=1)[0][:70] if describe else ""
            out.append(f"- {t['name']} [{t['risk']}] ({args})" + (f" {desc}" if desc else ""))
        picks = [t["name"] for t in sorted((t for t in tools if "suggested" in t), key=lambda x: x["suggested"])]
        if picks:
            out.append("Suggested tools: " + ", ".join(picks[:8]))
        return "\n".join(out)

    @staticmethod
    def fit(text: str, budget: int, old_cap: int = 220) -> str:
        """PT-11a: squeeze compacted history into `budget` chars (see `context_compactor.fit_history`)."""
        return fit_history(text, budget, old_cap)

    @staticmethod
    def compact(history, keep=None, old_cap=220, last_cap=3500) -> str:
        """Deterministic compaction (no summary, no budget): pinned lines (before the first ACTION) and conversation
        lines stay whole, capped at `last_cap`; the newest observation and the newest page snapshot (its element refs
        are still needed after typing) stay whole; older tool steps shrink to `old_cap`. Nothing is dropped by count
        (AG-1: the old `history[-14:]` cut lost the date, background and conversation after ~5 steps); `keep` limits
        the number of STEP lines only.

        A conversation line (prefix `user:`/`assistant:`) must never be squeezed down to a tool-step's `old_cap`: unlike
        an old ACTION/RESULT pair, it is not safe to summarise away (C-T5)."""
        pinned, steps = split_pinned(list(history))
        if keep:
            steps = steps[-keep:]
        pin = [r if len(r) <= last_cap else r[:last_cap] + " …[shortened]" for r in pinned]
        body = render_steps(steps, old_cap, last_cap)
        return "\n".join(x for x in ("\n".join(pin), body) if x)

    @aio.dual
    async def next(self, goal, history, tools):
        tl = self._render_tools(tools)
        today = datetime.date.today().isoformat()
        budget = None
        if self.max_prompt_chars:
            fixed = len(prompts.get(self.prompt, today=today, goal=goal, tools=tl, history=""))
            if self.max_prompt_chars - fixed < self.max_prompt_chars // 3:   # tools crowd out the history: names only
                tl = self.render_tools(tools, describe=False)
                fixed = len(prompts.get(self.prompt, today=today, goal=goal, tools=tl, history=""))
            budget = max(200, self.max_prompt_chars - fixed)
        if isinstance(self._compact, ContextCompactor):   # counts the pinned prefix in the budget and fits itself
            hist = await self._compact.compact(history, budget) or "(nothing yet)"
        else:
            hist = await aw(self._compact(history)) or "(nothing yet)"
            if budget:
                hist = self.fit(hist, budget)
        p = prompts.get(self.prompt, today=today, goal=goal, tools=tl, history=hist)
        last = None
        for attempt in range(2):
            try:
                reply = await xcall(self.ask, self.kind,
                                    p if attempt == 0 else p + "\nYour last reply was not valid JSON. Reply with JSON only.")
                return self.parse(reply)
            except BadOutput as e:
                last = e
        raise last


def _approved_actions(hist: list) -> set[str]:
    """ACTION lines whose review the user approved and that then ran: never executed a second time in the same run."""
    return {h for i, h in enumerate(hist) if h.startswith("ACTION ")
            and any(r.startswith(APPROVED_NOTE) for r in hist[i + 1:i + 3])}


def render_observation(res: ExecResult) -> str:
    if res.status == "ok":
        v = res.value
        return wrap_untrusted(v.source, v.text[:6000]) if isinstance(v, Untrusted) else str(v)[:6000]
    if res.status == "review":
        return f"REVIEW_REQUIRED (review {res.review_id}): {res.reason}"
    if res.status == "uncertain":
        return "UNCERTAIN_WRITE: outcome unknown, not retried"
    return f"{'DENIED' if res.status == 'denied' else 'ERROR'}: {res.reason}"


class AgentLoop:
    def __init__(self, model, executor, registry, *, max_steps=25, stall_limit=3, killswitch=None, max_risk=None,
                 on_step=None, progress=None, deadline=None, scratch=None, require_tool=False, tool_cache=None, scope=None):
        self.model, self.ex, self.reg = model, executor, registry
        self.require_tool = require_tool   # PT-12: an action must be done with a tool, not answered in words
        self.on_step = on_step  # callback(step, act, res) for traces / live UI events; must not raise
        self.max_steps, self.stall_limit, self.ks, self.max_risk = max_steps, stall_limit, killswitch, max_risk
        self.progress = progress   # optional `browser.progress.PageProgress`-shaped object: check/observe/reset/summary
        self.scratch = scratch     # optional `workmem.WorkingMemory`: shown to the model each step, never kept in history
        self.deadline = deadline   # absolute `time.monotonic()` value after which the run ends cleanly (PB-19)
        self.tool_cache = tool_cache   # optional `tool_cache.ToolCache`; default: the shared on-disk cache (AG-2)
        self.scope = scope         # optional `agent_scope.AgentScope`: put on the Ctx, enforced by the Executor (AG-8)

    def _tools(self, tools_filter) -> list[dict]:
        """The model's tool block (AG-17): one canonical name order (a stable prompt prefix for KV / prompt caching); the
        brain's picks travel as a `suggested` rank that `render_tools` prints as a `Suggested tools:` line."""
        lister = getattr(self.reg, "list", None)   # PRF-51: internal tools are called by code only, never offered to the model
        hidden = {t.name for t in lister() if INTERNAL_TAG in (getattr(t, "tags", ()) or ())} if callable(lister) else set()
        tools = [t for t in self.reg.schemas(self.max_risk)
                 if (not tools_filter or t["name"] in tools_filter) and t["name"] not in hidden]
        allowed = self.scope.allowed_tools if self.scope is not None else frozenset()
        no_tools = self.scope is not None and getattr(self.scope, "strict", False) and not allowed   # PTM-12: a strict empty scope offers nothing
        if allowed or no_tools:
            tools = [t for t in tools if t["name"] in allowed]
        if isinstance(tools_filter, (list, tuple)) and tools_filter:   # PO-13: the brain's picks, in its order
            rank = {n: i for i, n in enumerate(tools_filter)}
            for t in tools:
                if t["name"] in rank:
                    t["suggested"] = rank[t["name"]]
        names = {t["name"] for t in tools}
        if "tool_output" not in names and self.reg.has("tool_output") and ((not allowed and not no_tools) or "tool_output" in allowed):
            tools.append(self.reg.get("tool_output").schema())   # evicted results stay readable (AG-2)
        if self.scratch is not None:
            tools.append(SCRATCH_SCHEMA)
        return sorted(tools, key=lambda t: t["name"])

    @aio.dual
    async def run(self, goal: str, ctx: Ctx | None = None, tracker: TaintTracker | None = None,
                  history: list | None = None, tools_filter=None, pinned: list[str] | None = None) -> LoopResult:
        """Observe-act loop. Cancelling the awaiting task stops the run at the next await (model or tool call).

        `pinned` (AG-1): context lines shown first at every step and never compacted or evicted (date, background,
        conversation, playbook, fetch-first rule). They are not part of `LoopResult.history` (pass them again on resume)."""
        from .tool_cache import ToolCache  # noqa: PLC0415
        tc = self.tool_cache if self.tool_cache is not None else ToolCache()
        run_key = uuid.uuid4().hex
        ctx = ctx or Ctx(user_text=goal)
        if not ctx.user_text:
            ctx.user_text = goal
        if self.scope is not None and ctx.scope is None:
            ctx.scope = self.scope
        pins = [str(p) for p in (pinned or []) if str(p).strip()]
        if self.scope is not None and self.scope.persona_prompt:   # AG-8: the persona is context, shown every step
            pins.insert(0, f"NOTE: {self.scope.persona_prompt}")
        tracker = tracker or TaintTracker()
        hist = list(history or [])
        tools = self._tools(tools_filter)
        window = getattr(self.model, "max_prompt_chars", None)
        window = window if isinstance(window, int) and not isinstance(window, bool) else None
        if window:
            window = max(1000, window - sum(len(p) + 1 for p in pins))
        try:
            return await self._steps(goal, ctx, tracker, hist, tools, pins, tc, run_key, window)
        finally:
            tc.forget(run_key)

    async def _steps(self, goal, ctx, tracker, hist, tools, pins, tc, run_key, window) -> LoopResult:
        recent: list[str] = []
        recent_keys: list[str] = []
        seen: dict[str, tuple[int, int]] = {}
        consecutive_fails: dict[str, int] = {}
        acted, nudges = False, 0
        for step in range(1, self.max_steps + 1):
            if self.deadline is not None and time.monotonic() > self.deadline:
                return LoopResult("max_steps", "Time budget reached before finishing.", hist, steps=step - 1)
            try:
                if self.ks is not None:
                    await aw(self.ks.check())
            except PolicyDenied:
                return LoopResult("paused", "Agent is paused.", hist, steps=step - 1)
            try:
                view = pins + await tc.evict(hist, run_key=run_key, budget_chars=window)
                if self.scratch is not None and (pad := self.scratch.render()):
                    view.append(pad)
                act = await aw(self.model.next(goal, view, tools))
            except BadOutput as e:
                log.warning("model gave unusable output: %s", e.message)
                return LoopResult("error", "The model returned an unusable reply.", hist, steps=step - 1)
            except AppError as e:  # provider down, budget stop, timeout: report, never crash the run thread
                log.warning("model call failed: %s", e.code)
                why = f": {e.message[:200]}" if getattr(e, "message", "") else ""
                fix = f" {e.hint}" if getattr(e, "hint", "") else ""
                return LoopResult("error", f"The model is unavailable ({e.code}){why}.{fix}", hist, steps=step - 1)
            if isinstance(act, Final):
                if self.require_tool and not acted and nudges < 2:   # words instead of the action: say so once, then a stronger tier once
                    nudges += 1
                    on_stall = getattr(self.model, "on_stall", None)
                    if nudges == 2 and not (on_stall is not None and await aw(on_stall())):
                        return LoopResult("done", act.text, hist, steps=step - 1)
                    hist.append("NOTE: this is an action for the user, not a question: do it with a tool (draft, send, create...). "
                                "Answering in words does not do it.")
                    continue
                return LoopResult("done", act.text, hist, steps=step - 1)
            if self.scratch is not None and act.tool == "scratch_note":   # handled in-loop: no side effect outside the run
                if str(act.args.get("kind", "")) != "promote":
                    hist.append(f"ACTION scratch_note {json.dumps(act.args, default=str)[:300]}")
                    hist.append("RESULT " + self.scratch.note(str(act.args.get("kind", "")), act.args.get("text")))
                    continue
                # AG-7: promotion writes durable memory, so it is a registered WRITE_LOCAL tool run through the Executor
                # (policy denies it on a tainted run, the handler refuses sensitive text, the call is audited)
                args = self.scratch.promote_args()
                if args is None:
                    hist.append(f"ACTION scratch_note {json.dumps(act.args, default=str)[:300]}")
                    hist.append("RESULT Nothing to promote.")
                    continue
                act = Act("memory_promote", args)
            key = f"{act.tool}:{json.dumps(act.args, sort_keys=True, default=str)}"
            if len(recent_keys) >= 3 and recent_keys[-1] == recent_keys[-3] and key == recent_keys[-2] and key != recent_keys[-1]:
                return LoopResult("stalled",
                                  f"Agent is oscillating between repeating actions ({recent_keys[-1]} and {key}). Stopping to prevent loop.",
                                  hist, steps=step - 1, reason="oscillation")
            recent_keys.append(key)
            recent.append(key)
            line = f"ACTION {act.tool} {json.dumps(act.args, default=str)[:300]}"
            if line in _approved_actions(hist):   # live: a resumed small model re-sent the mail the user had just approved
                hist.append(line)
                hist.append("RESULT already done: the user approved this exact action and it was performed. Do not repeat it; reply final.")
                acted = True
                if len(recent) >= self.stall_limit and len(set(recent[-self.stall_limit:])) == 1:
                    return LoopResult("done", "Done - the approved action was performed.", hist, steps=step)
                continue
            cnt, first = seen.get(key, (0, step))
            seen[key] = (cnt + 1, first)
            try:
                tool_risk = self.reg.get(act.tool).effective(act.args).risk
            except AppError:   # unknown tool: the executor reports it; no READ shortcut
                tool_risk = None
            stalled = None
            if self.progress is not None and (why := self.progress.check(act)):
                stalled = (f"I am not making progress ({why}); stopping so you can guide me. "
                           f"Tried so far: {self.progress.summary()}.", why)
            elif cnt >= 2:
                why = f"repeated {act.tool}"
                if self.progress is not None:
                    stalled = (f"I am not making progress ({why}); stopping so you can guide me. "
                               f"Tried so far: {self.progress.summary()}.", why)
                else:
                    stalled = ("I keep repeating the same action; stopping so you can guide me.", why)
            elif cnt == 1 and tool_risk == Risk.READ and consecutive_fails.get(key, 0) == 0:
                hist.append(line)
                hist.append(f"RESULT already done above (step {first}); use that result instead of repeating it.")
                if self.progress is not None:
                    self.progress.observe(act, hist[-1][len("RESULT "):])
                continue
            elif len(recent) >= self.stall_limit and len(set(recent[-self.stall_limit:])) == 1:
                stalled = ("I keep repeating the same action; stopping so you can guide me.", f"repeated {act.tool}")
            if stalled:
                # a model that can hand over to a stronger tier gets one more chance before the run is given up
                on_stall = getattr(self.model, "on_stall", None)
                if on_stall is not None and await aw(on_stall()):
                    recent.clear()
                    seen.clear()
                    if self.progress is not None:
                        self.progress.reset()
                    hist.append(f"NOTE: the previous model was not making progress ({stalled[1]}); "
                                "use what you already observed to answer, or try a different action")
                    continue
                return LoopResult("stalled", stalled[0], hist, steps=step - 1, reason=stalled[1][:200])
            # a tool outside the scope is denied by the Executor (ctx.scope) and the model sees DENIED, never an error end
            res = await aw(self.ex.execute(act.tool, act.args, ctx, tracker))
            acted = True
            hist.append(line)
            hist.append(f"RESULT {render_observation(res)}")
            if res.status in ("error", "denied", "uncertain"):
                fails = consecutive_fails.get(key, 0) + 1
                consecutive_fails[key] = fails
                if fails >= 2:
                    return LoopResult("stalled",
                                      f"The same action failed {fails} times in a row: {act.tool}. Stopping for guidance.",
                                      hist, steps=step, reason=f"repeated failure: {act.tool}")
            else:
                consecutive_fails[key] = 0
            if self.progress is not None:
                self.progress.observe(act, hist[-1][len("RESULT "):])
            if self.on_step:
                try:
                    await aw(self.on_step(step, act, res))
                except Exception:  # noqa: BLE001 - observers must never break the loop
                    log.warning("on_step observer failed", exc_info=True)
            if res.status == "review":
                return LoopResult("awaiting_review", "Waiting for your approval.", hist, res.review_id, step)
            if res.status == "denied":
                if res.error_code == "POLICY_DENIED" and self.ks is not None and await aw(self.ks.paused):
                    return LoopResult("paused", "Agent is paused.", hist, steps=step)
            if res.status == "error" and res.error_code == "NEEDS_USER":
                return LoopResult("needs_user", res.reason, hist, steps=step)
        return LoopResult("max_steps", "Step limit reached before finishing.", hist, steps=self.max_steps)
