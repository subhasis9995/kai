"""Browser agent (A-BR5): observe -> act -> verify loop over the browser tools.

Local model first; after `fail_limit` consecutive failures (unusable JSON or ERROR results) the remaining steps are
handed to the stronger model (ladder rule, ADR-002). Every step is traced; the human can be asked for help."""
import inspect
import logging
import re
import time
from dataclasses import dataclass

from .. import aio
from ..agent_loop import Act, AgentLoop, LLMActionModel, LoopResult
from ..agent_runner import ResumeState
from ..errors import BadOutput
from ..llm import aw
from ..policy import Ctx
from ..taint import TaintTracker
from .memory import compact_browser, compact_tools
from .progress import PageProgress

log = logging.getLogger("kai.browser.agent")
_OPENED = re.compile(r"Opened session ([0-9a-fA-F-]{36})")
_NO_PAGE = {"browser_open", "request_user", "resolve_site"}   # tools that do not act on an open page
BROWSER_TOOLS = {"browser_open", "browser_snapshot", "browser_read", "browser_find", "browser_scroll",
                 "browser_screenshot", "browser_click", "browser_type", "browser_press", "browser_select",
                 "browser_wait", "browser_fill_secret", "browser_download", "browser_close", "request_user",
                 "browser_hover", "browser_back", "browser_forward", "browser_reload", "browser_tabs_list",
                 "browser_tab_new", "browser_tab_switch", "browser_tab_close", "browser_dialog", "browser_drag",
                 "browser_wait_idle", "browser_console_log", "browser_network_log", "browser_pdf_export", "resolve_site", "look_at_page"}
# Deliberately NOT offered to the in-app agent: attach (user-initiated only), upload (reads local files), and the
# high-risk script/cookie tools (default-deny behind per-domain grants, X-B4). They stay available over MCP.


async def acall(fn, *args, **kwargs):
    """Call a function owned by a slice that may not be async yet (TRANSITIONAL, removed with `aio.dual`).
    Coroutine functions and `@aio.dual` ones are awaited on the loop; a plain sync function runs on the blocking pool so
    it can never stall the loop. Cancelling the caller does not interrupt a sync function already running: runs stop at
    their next tool boundary through the pause/cancel gates."""
    if inspect.iscoroutinefunction(fn) or getattr(fn, "__dual__", False):
        r = fn(*args, **kwargs)
    else:
        r = await aio.run_blocking(fn, *args, **kwargs)
    return await r if inspect.isawaitable(r) else r


_STRONG_GOAL = re.compile(
    r"\b(buy|purchase|order|checkout|check out|book|reserve|subscribe|compare|cheapest|lowest price|best price|best deal|add to (the )?cart)\b", re.I)
_SITE = re.compile(r"\b[a-z0-9][a-z0-9-]*\.(?:com|in|org|net|io|co|uk|de|app)\b", re.I)


def starts_on_strong(goal: str) -> bool:
    """Goals where a wrong click costs money or the work spans several steps/sites start on the stronger model (PB-20): buying,
    booking, comparing prices, or two different websites named. Reading and simple lookups start local."""
    g = goal or ""
    return bool(_STRONG_GOAL.search(g)) or len({m.group(0).lower() for m in _SITE.finditer(g)}) >= 2


class EscalatingModel:
    """Wraps a local and an optional stronger model. Counts consecutive failures and escalates once."""

    def __init__(self, local, strong=None, fail_limit=2, on_escalate=None, start_strong=False):
        self.local, self.strong, self.fail_limit, self.on_escalate = local, strong, fail_limit, on_escalate
        self.escalated = bool(start_strong and strong is not None)   # started there: not an escalation, no event
        self._bad = 0

    def _recent_errors(self, history) -> int:
        n = 0
        for line in reversed(history):
            if line.startswith("RESULT "):
                if line.startswith("RESULT ERROR"):
                    n += 1
                else:
                    break
        return n

    async def on_stall(self) -> bool:
        """The loop saw the same action 3 times: hand the rest of the run to the stronger model, once."""
        if self.escalated or self.strong is None:
            return False
        self.escalated = True
        log.info("browser agent escalating to the stronger model after a stall")
        if self.on_escalate:
            self.on_escalate()
        return True

    @staticmethod
    def _pin_session(out, history):
        """The model never names a session, so the tool falls back to `default_session()` = most recently used, which the Browser
        page's screenshot polling keeps moving to whichever session it shows. Pin the action to the session the run opened."""
        if not isinstance(out, Act) or out.tool in _NO_PAGE or (out.args or {}).get("session_id"):
            return out
        found = [m.group(1) for line in history if (m := _OPENED.search(str(line)))]
        return Act(out.tool, {**(out.args or {}), "session_id": found[-1]}) if found else out

    @aio.dual
    async def next(self, goal, history, tools):
        if not self.escalated and self.strong is not None and (
                self._bad >= self.fail_limit or self._recent_errors(history) >= self.fail_limit):
            self.escalated = True
            log.info("browser agent escalating to the stronger model")
            if self.on_escalate:
                self.on_escalate()
        model = self.strong if self.escalated else self.local
        try:
            out = await aw(model.next(goal, history, tools))
            self._bad = 0
            return self._pin_session(out, history)
        except BadOutput:
            # LLMActionModel already retried once with a repair hint, so this is the second bad reply.
            self._bad += 1
            if not self.escalated and self.strong is not None:
                self._bad = self.fail_limit
                return await aw(self.next(goal, history, tools))
            raise


@dataclass
class BrowserRun:
    result: LoopResult
    escalated: bool     # moved to the stronger model DURING this call
    trace: list
    start_tier: str = "local"   # which model the call started on


class BrowserAgent:
    def __init__(self, executor, registry, ask_local, ask_strong=None, *, max_steps=25, killswitch=None, on_event=None,
                 describe=None):
        self.ex, self.reg, self.ks, self.max_steps, self.on_event = executor, registry, killswitch, max_steps, on_event
        self.describe = describe  # act -> {role,name} of the element a ref points to (for recipes)
        # kind="agent_step" (C-B1): browser tool-calling is a distinct competence from orchestrator's
        # plain-text "step" kind (__main__.py's soft executor) - they used to collide on one shared
        # role/model despite doing very different things.
        self.local = LLMActionModel(ask_local, kind="agent_step", prompt="browser_step", compactor=compact_browser,
                                    tool_renderer=compact_tools)
        self.strong = (LLMActionModel(ask_strong, kind="agent_step", prompt="browser_step", compactor=compact_browser,
                                      tool_renderer=compact_tools) if ask_strong else None)

    @aio.dual
    async def run(self, goal: str, ctx: Ctx | None = None, tracker: TaintTracker | None = None, history=None,
                  model=None, ks=None, on_event=None, max_steps=None, deadline=None, tier="auto",
                  start_strong=None, runner=None, run_id=None, review=None) -> BrowserRun:
        """`ks` (pause/cancel gate) and `on_event` are per call so concurrent runs never share state. Cancellation is
        cooperative: the loop checks `ks` at every tool boundary and ends the run as `paused`/`cancelled`.

        `runner` + `run_id` (PRF-50): the loop runs through `AgentRunner`, so every step lands in the run's step log.
        `review` = `{"approved": bool, "resolved": ExecResult | None}` continues a run parked on a review through
        `AgentRunner.resume` (the review is never resolved twice; a refusal is noted and the run keeps going, as before)."""
        trace: list = []
        emit = on_event or self.on_event
        # `tier` (PB-20): local = never the stronger model; claude = from the first step; auto = local, escalating on evidence, except
        # goals that start strong. `start_strong` (a resumed run that already escalated or started strong) overrides the guess.
        strong = None if (model or tier == "local") else self.strong
        first_strong = (not model) and strong is not None and (
            start_strong if start_strong is not None else (tier == "claude" or (tier == "auto" and starts_on_strong(goal))))
        esc = EscalatingModel(model or self.local, strong, start_strong=first_strong,
                              on_escalate=lambda: self._emit(emit, {"type": "escalated"}))

        clock = [time.monotonic()]

        def on_step(step, act: Act, res):
            now = time.monotonic()
            ms, clock[0] = int((now - clock[0]) * 1000), now      # model time + tool time since the previous step
            row = {"step": step, "tool": act.tool, "status": res.status, "code": res.error_code,
                   "review_id": getattr(res, "review_id", None), "ms": ms}
            trace.append({**row, "args": act.args, "target": self._target(act)})
            m = _OPENED.search(str(getattr(res.value, "text", "") or ""))
            sid = (act.args or {}).get("session_id") or (m.group(1) if m else None)
            self._emit(emit, {"type": "step", **row, "args": act.args, "target": self._target(act),
                              **({"session_id": sid} if sid else {})})

        # `max_steps`/`deadline` are what is LEFT of the run's budget (PB-19); the progress detector is rebuilt from the history so a
        # resumed run remembers what it already tried (PB-18)
        budget = max_steps if max_steps is not None else self.max_steps
        loop_kw = {"killswitch": ks or self.ks, "progress": PageProgress.from_history(list(history or [])), "deadline": deadline}
        if runner is not None and run_id:
            result = await self._run_with(runner, run_id, esc, goal, ctx, tracker, list(history or []), budget, loop_kw,
                                          on_step, review)
        else:
            loop = AgentLoop(esc, self.ex, self.reg, max_steps=budget, on_step=on_step, **loop_kw)
            result = await acall(loop.run, goal, ctx, tracker, history, tools_filter=BROWSER_TOOLS)
        self._emit(emit, {"type": "finished", "status": result.status})
        return BrowserRun(result, esc.escalated and not first_strong, trace, "claude" if first_strong else "local")

    @staticmethod
    async def _run_with(runner, run_id, model, goal, ctx, tracker, history, budget, loop_kw, on_step, review) -> LoopResult:
        """One browser cycle through `AgentRunner`: a fresh run, or the continuation of a run parked on a review. The browser's
        own history convention is kept (`history_has_steps`), its budget is actions left (`budget`), and a refused or failed
        review is noted and the run keeps going (`keep_going`), exactly as before the runner."""
        ctx = ctx or Ctx(user_text=goal)
        tracker = tracker or TaintTracker()
        if review is not None:
            state = ResumeState(goal=goal, ctx=ctx, tracker=tracker, history=history, tools_filter=BROWSER_TOOLS,
                                history_has_steps=True, keep_going=True, budget=budget)
            try:
                return await runner.resume(run_id, approved=bool(review.get("approved")), model=model,
                                           load_state=lambda _rid: state, resolved=review.get("resolved"),
                                           on_step=on_step, loop_kw=loop_kw)
            except ValueError:   # no step awaiting approval in the log (a run paused before PRF-50): plain continuation
                history = [*history, review.get("note") or "RESULT the user decided the reviewed action; do not retry it"]
        return await runner.run(run_id, goal, model, history=history, ctx=ctx, tracker=tracker, max_steps=budget,
                                tools_filter=BROWSER_TOOLS, on_step=on_step, loop_kw=loop_kw)

    def _target(self, act):
        if self.describe is None or "ref" not in (act.args or {}):
            return None
        try:
            return self.describe(act)
        except Exception:  # noqa: BLE001 - recording is best effort
            return None

    @staticmethod
    def _emit(sink, ev):
        if sink:
            try:
                sink(ev)
            except Exception:  # noqa: BLE001
                log.warning("browser event sink failed", exc_info=True)
