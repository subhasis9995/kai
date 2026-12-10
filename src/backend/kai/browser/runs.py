"""Durable browser runs (A-BR5/BR6/BR7): start a goal, watch it, hand it to the human, resume it.

A run stores its history + taint after every state change, so a restart, an approval or a human "Done" can resume it.
States: running | awaiting_review | needs_user | paused | done | error | max_steps | stalled | cancelled.

Each run is an asyncio task owned by a TaskSupervisor. Cancellation is cooperative (the kill switch / takeover / cancel
flag is checked at every tool boundary through `RunGate`); `aclose()` cancels whatever is still running."""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import re
import time
from urllib.parse import urlparse

from .. import aio
from .. import log as _log
from ..agent_loop import LoopResult
from ..agent_runner import ResumeState
from ..errors import Conflict, NotFound, PolicyDenied
from ..policy import Ctx
from ..runs import ACTIVE, RESUMABLE, RunStore, normalize_status
from ..store import dbcall
from ..taint import TaintTracker
from ..xcall import xcall
from .agent import BROWSER_TOOLS, acall
from .redact import redact_text, redact_url

log = logging.getLogger("kai.browser.runs")
_OPENED_SESSION = re.compile(r"Opened session ([0-9a-fA-F-]{36})")
__all__ = ["ACTIVE", "RESUMABLE", "Gate", "RunGate", "BrowserRuns"]


class Gate:
    """Kill switch OR human takeover: the agent stops at the next tool boundary and the run becomes `paused`."""

    def __init__(self, ks=None):
        self.ks, self.takeover = ks, set()

    @property
    def paused(self):
        return bool(self.ks and self.ks.paused) or bool(self.takeover)

    def paused_for(self, sid):
        """Pause as seen by a run using session `sid`: the kill switch, or a human holding THAT session. A run whose
        session is not known yet keeps the cautious rule (any takeover pauses it)."""
        if self.ks and self.ks.paused:
            return True
        return bool(self.takeover) if sid is None else sid in self.takeover

    def check(self):
        if self.paused:
            raise PolicyDenied("agent paused", "Resume the agent or release the browser")


class RunGate:
    """Per-run view of the shared Gate plus that run's cancellation flag, its own session (so taking control of one
    session never pauses runs on other sessions) and its user-pause flag."""

    def __init__(self, gate: Gate, cancelled, session=None, user_paused=None):
        self.gate, self.cancelled, self.session, self.user_paused = gate, cancelled, session, user_paused

    def _sid(self):
        return self.session() if self.session else None

    @property
    def paused(self):
        return self.gate.paused_for(self._sid()) or self.cancelled() or bool(self.user_paused and self.user_paused())

    def check(self):
        if self.cancelled():
            raise PolicyDenied("run cancelled")
        if self.user_paused and self.user_paused():
            raise PolicyDenied("agent paused", "Press Resume to continue this run")
        if self.gate.paused_for(self._sid()):
            raise PolicyDenied("agent paused", "Resume the agent or release the browser")


def _host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def _safe_history_line(line: str) -> str:
    """History lines for a bug report: ACTION lines through the same argument redaction as the timeline, everything else redacted text."""
    if line.startswith("ACTION "):
        head, _, rest = line[len("ACTION "):].partition(" ")
        try:
            args = json.loads(rest) if rest.strip() else {}
        except ValueError:
            return redact_text(f"ACTION {head}", 300)
        return f"ACTION {head} {json.dumps(_safe_args(head, args if isinstance(args, dict) else {}))}"[:300]
    return redact_text(line, 300)


def _safe_summary(tool: str, summary: str) -> str:
    """A review summary says what was typed ("Type 'x' into ..."): in a bug report only the length may appear."""
    if tool == "browser_type":
        summary = re.sub(r"^Type '(.*)' into", lambda m: f"Type [{len(m.group(1))} chars] into", summary or "", count=1, flags=re.S)
    return redact_text(summary or "", 200)


def _safe_args(tool: str | None, args: dict) -> dict:
    """Arguments of a step as they may appear in a bug report: lengths instead of typed text, no secrets, no URL queries."""
    if tool == "browser_type":
        return {"ref": args.get("ref"), "text_len": len(str(args.get("text") or "")), "submit": bool(args.get("submit"))}
    if tool == "browser_fill_secret":
        return {"ref": args.get("ref"), "handle": args.get("handle")}
    if tool in ("browser_open", "browser_tab_new"):
        return {"url": redact_url(str(args.get("url") or ""))}
    if tool in ("browser_evaluate_js", "browser_cookies_set", "browser_cookies_get"):
        return {"keys": sorted(args)}
    if tool == "browser_upload":
        return {"ref": args.get("ref"), "file": os.path.basename(str(args.get("path") or ""))}
    return {k: redact_text(str(v), 80) for k, v in args.items() if k != "session_id"}


_ASKS = re.compile(r"\?\s*$|\b(please (confirm|provide|clarify|specify|tell me)|could you (confirm|clarify|provide|tell)|"
                   r"can you (confirm|clarify|provide|tell)|let me know (which|what|if)|I need (you to|to know))\b", re.I)


def asks_user(final: str) -> bool:
    """BF-F2: does a finished run's last message ask the person something (rather than report what was found)? Only the closing
    sentence counts, and a message that reports results with a trailing offer ("Want more?") is still an answer when it has numbers."""
    text = (final or "").strip()
    if not text or len(text) > 600:
        return False
    tail = re.split(r"(?<=[.!?])\s+", text)[-1] if text else ""
    return bool(_ASKS.search(tail)) and not re.search(r"[$₹€£]\s?\d|\d+(\.\d+)?\s?(INR|USD|Rs)\b", text)


def _count_actions(history) -> int:
    return sum(1 for h in history if isinstance(h, str) and h.startswith("ACTION "))


def _domain_variants(domain: str) -> set[str]:
    """A site approved as `example.com` is the same site as `www.example.com` (and the other way round)."""
    d = (domain or "").strip().lower()
    if not d:
        return set()
    return {d, d[4:]} if d.startswith("www.") else {d, "www." + d}


class BrowserRuns:
    """Thin `kind="browser"` adapter over the generic `RunStore`: everything about *what a step does*
    (calling the browser agent, session bookkeeping) lives here; everything about *persisting and
    supervising* a run lives in `RunStore`."""

    KIND = "browser"

    def __init__(self, store, agent, gate: Gate, ctx_factory, bus=None, notifier=None, audit=None, run_async=True,
                 max_concurrent=2, mgr=None, replay=None, runner=None):
        self.st, self.agent, self.gate, self.ctx_factory = store, agent, gate, ctx_factory
        self.bus, self.notifier, self.audit, self.run_async, self.mgr = bus, notifier, audit, run_async, mgr
        self.max_concurrent = max_concurrent
        self.on_finish = None   # callable(run dict), sync or async: a run ended or paused (PI-30)
        self.on_done = None     # PD-51: callable(run_id, goal, final), sync or async, after a run finished successfully
        self.replay = replay  # ReplayRecorder (X-B6) or None
        self.runner = runner  # AgentRunner (PRF-50) or None: steps go to the run's step log, a review resumes through it
        self._store = RunStore(store, bus=bus)
        self._replay_tail: dict = {}
        self._user_paused: set = set()      # runs the user paused (X-B7); cleared by resume/cancel
        self._bg = aio.TaskSupervisor("browser-runs")
        self._run_sid: dict = {}
        self._replay_started: dict = {}

    # ---- persistence (delegated to the generic store, scoped to this adapter's kind)
    @dbcall
    def get(self, rid: str) -> dict:
        return self._store.get(rid)

    @dbcall
    def diagnostics(self, rid: str) -> dict:
        """Everything needed for a bug report about one run (PB-24 / BF-D5): counters, the step timeline, the reviews it raised, which grants
        applied, escalation and timings. Typed text, secrets, URL queries and tokens are redacted."""
        r = self._store.get(rid)
        timeline = [{"step": t.get("step"), "tool": t.get("tool"), "status": t.get("status"), "code": t.get("code"),
                     "ms": t.get("ms"), "review_id": t.get("review_id"),
                     "target": ({"role": (t.get("target") or {}).get("role"), "name": redact_text((t.get("target") or {}).get("name") or "", 80)}
                                if t.get("target") else None),
                     "args": _safe_args(t.get("tool"), t.get("args") or {})} for t in r["trace"]]
        ids = list(dict.fromkeys(m for line in r["history"] for m in re.findall(r"review ([0-9a-f]{16})", line)))
        reviews = []
        for review_id in ids:
            row = self.st.conn.execute("select id, tool, risk, status, reason, summary, domain, decided_at from review where id=?",
                                       (review_id,)).fetchone()
            if row:
                reviews.append({**dict(row), "summary": _safe_summary(row["tool"], row["summary"])})
        hosts = {_host_of(m) for line in r["history"] for m in re.findall(r"\((https?://[^\s)]+)\)", line)}
        stored = sorted(g["domain"] for g in self.st.conn.execute("select domain from grant_ where kind='interact'")
                        if any(h == g["domain"] or h.endswith("." + g["domain"]) for h in hosts))
        return {
            "run": {k: r[k] for k in ("id", "goal", "status", "final", "steps", "cycles", "approvals", "step_limit", "auto_resumed",
                                      "start_tier", "escalated", "tainted", "taint_sources", "allowed_domains", "origin")},
            "timeline": timeline, "reviews": reviews,
            "grants": {"run_allowance": r["allowed_domains"], "stored": stored},
            "escalation": {"start_tier": r["start_tier"] or "local", "escalated": bool(r["escalated"])},
            "timings": {"created": r["created"], "updated": r["updated"], "agent_seconds": round(r["agent_ms"] / 1000, 1)},
            "history_tail": [_safe_history_line(line) for line in r["history"][-20:]],
        }

    @dbcall
    def find_resumable(self, goal: str, origin: str) -> dict | None:
        """The newest run asked for with this same goal from this same place (a chat) that stopped and can be continued - stuck, out of steps
        or paused (PB-23). A run with no origin is never offered, so a goal typed elsewhere cannot hijack another chat's run."""
        if not origin:
            return None
        want = " ".join(str(goal).split()).lower()
        for r in self._store.list(kind=self.KIND, limit=40):
            if r.get("origin") == origin and r["status"] in ("stalled", "max_steps", "paused") and " ".join(r["goal"].split()).lower() == want:
                return r
        return None

    @aio.dual
    async def live_page(self, origin: str, max_chars: int = 6000) -> dict | None:
        """What the browser session of this chat's newest run is showing right now ({url, title, text}), or None when the chat
        has no run, the run's session is gone (closed / idle-reaped) or reading it fails. Lets a follow-up chat message such as
        "what offers do you see?" be answered from the page the run left open instead of from nothing."""
        if not origin or self.mgr is None:
            return None
        rows = await aio.run_blocking(lambda: [r for r in self._store.list(kind=self.KIND, limit=40) if r.get("origin") == origin])
        for r in rows:
            sid = r.get("session_id")
            if sid and sid in self.mgr.sessions:
                try:
                    page = await self.mgr.read(sid)
                except Exception:  # noqa: BLE001 - a dying session must not break the chat reply
                    log.debug("live page read failed for %s", sid, exc_info=True)
                    return None
                return {"url": page["url"], "title": page["title"], "text": (page["text"] or "")[:max_chars],
                        "session_id": sid, "status": r.get("status", "")}
            if sid:   # newest run with a session decides: an older run's session is not "the page we were just on"
                return None
        return None

    @dbcall
    def list(self, limit=50) -> list[dict]:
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
    async def start(self, goal: str, session_id: str | None = None, origin: str = "", context: str = "", plan: list | None = None) -> dict:
        """`session_id`, when given, must already be an open browser session (e.g. the one showing on the Browser
        page): tell the agent about it up front so it continues there instead of opening a brand new one."""
        if self._store.alive_count() >= self.max_concurrent:
            raise Conflict("too many browser runs are active", "Wait for one to finish or cancel it")
        hist = []
        if context.strip():   # recap of the chat that started this run: context for the goal, not new instructions
            hist.append("NOTE earlier conversation with the user (context only; the Goal above is the task):" + chr(10) + context.strip()[:1500])
        if session_id and self.mgr is not None:
            try:
                info = await self.mgr.info(session_id)
                hist.append(f"RESULT Opened session {session_id}: {info['title']} ({info['url']})")
            except Exception:  # noqa: BLE001 - session closed/unknown by now: start fresh, don't pretend it exists
                session_id = None
        if plan:   # BF-F6: the steps the user approved in chat; kept on the run and given to the agent as its plan
            hist.append("NOTE the plan the user approved (follow it; change a step only when the page forces you to):" + chr(10)
                        + chr(10).join(f"{i}. {x}" for i, x in enumerate(plan, 1)))
        rid = await self._store.acreate(self.KIND, goal, session_id=session_id, origin=origin, **({"plan": {"steps": list(plan)}} if plan else {}))
        await self._aaudit("browser.run.start", rid)
        await self._spawn(rid, hist, TaintTracker())
        return await aio.run_blocking(self.get, rid)

    @aio.dual
    async def resume(self, rid: str, note: str = "", auto: bool = False, resolved=None) -> dict:
        """Continue a waiting/paused/stalled run. `auto=True` is the one silent retry after a stall: it never extends the step
        budget. A person pressing Continue on a run that ran out of steps grants exactly one more batch (PB-19).
        `resolved` (PRF-50): the review API's `ExecResult` for the review this run waits on, so it is not resolved again."""
        r = await aio.run_blocking(self.get, rid)
        if r["status"] not in RESUMABLE:
            raise Conflict(f"run is {r['status']}", "Only waiting or paused runs can continue")
        self._user_paused.discard(rid)
        hist = list(r["history"])
        extra: dict = {}
        review = None
        if r["status"] in ("max_steps", "stalled") and not auto:
            extra["step_limit"] = _count_actions(hist) + self._max_steps()
        if r["status"] == "awaiting_review" and r["review_id"]:
            st = await self.st.atx(lambda c: c.execute("select status, reason, risk, domain from review where id=?",
                                                       (r["review_id"],)).fetchone())
            status = st["status"] if st else "unknown"
            if status == "pending":
                raise Conflict("the review is still waiting for your decision", "Approve or reject it first")
            extra["approvals"] = (r.get("approvals") or 0) + 1
            if st and status == "executed" and self._allowance_applies(st):
                extra["allowed_domains"] = sorted({*r["allowed_domains"], st["domain"]})
            trace = list(r["trace"])
            for row in reversed(trace):  # the reviewed step ran (or not) outside the loop: fix its trace status
                if row.get("status") == "review":
                    row["status"] = "ok" if status == "executed" else "rejected" if status != "uncertain" else "uncertain"
                    break
            await self._asave(rid, trace=trace)
            note_line = {"executed": "RESULT the user approved and the action was performed",
                         "uncertain": "RESULT UNCERTAIN_WRITE: the action may or may not have happened; do not retry",
                         }.get(status, f"RESULT the user did not approve the action ({status}); do not retry it")
            if self.runner is not None:   # PRF-50: AgentRunner.resume settles the open step and adds the outcome line
                review = {"approved": status not in ("rejected", "expired", "superseded", "unknown"), "resolved": resolved,
                          "note": note_line}
            else:
                hist.append(note_line)
        elif r["status"] == "needs_user":
            hist.append("RESULT the user has finished the step you asked for" + (f": {note[:300]}" if note else "") +
                        ". Take a fresh browser_snapshot before acting.")
        elif r["status"] == "paused" and note:
            hist.append(f"NOTE from the user: {note[:300]}")
        t = TaintTracker()
        t.tainted = bool(r["tainted"])
        t.sources = list(r["taint_sources"])
        await self._asave(rid, status="running", reason="", review_id=None, **extra)
        await self._spawn(rid, hist, t, review=review)
        return await aio.run_blocking(self.get, rid)

    def _max_steps(self) -> int:
        return int(self.st.get_setting("browser.max_steps", getattr(self.agent, "max_steps", 25)))

    def _allowance_applies(self, review: dict) -> bool:
        """PB-06: only an approved plain first-interaction review (low risk, a known site) opens the per-run allowance."""
        return bool(self.st.get_setting("browser.run_allowance", True)) and bool(review["domain"]) \
            and str(review["reason"]).startswith("first 'interact' use of") and review["risk"] in ("READ", "WRITE_LOCAL")

    @dbcall
    def pause(self, rid: str) -> dict:
        """Stop ONE run at its next tool boundary (X-B7); it becomes `paused` and `resume` continues it."""
        r = self._store.get(rid)
        if r["status"] != "running":
            raise Conflict(f"run is {r['status']}", "Only a running run can be paused")
        self._user_paused.add(rid)
        self._audit("browser.run.pause", rid)
        return r

    @dbcall
    def cancel(self, rid: str) -> dict:
        """Ask the run to stop at its next tool boundary (no thread or task is killed mid-action)."""
        self._user_paused.discard(rid)
        before = self._store.get(rid)
        r = self._store.cancel(rid)
        self._reject_waiting_review(before)
        self._audit("browser.run.cancel", rid)
        return r

    def _reject_waiting_review(self, run: dict) -> None:
        """A cancelled run's pending review must not stay approvable: approving it later would still perform the click (B-10)."""
        review_id = run.get("review_id")
        if run.get("status") != "awaiting_review" or not review_id:
            return
        try:
            self.agent.ex.reviews.reject(review_id)
        except (Conflict, NotFound):
            pass  # already decided (approved/executed/expired): nothing left to reject

    @aio.dual
    async def resume_for_review(self, review_id: str, resolved=None):
        """A review was just decided (approve or reject): continue the run that was parked on exactly that review, so the
        decision and the resume are one step for the user. None when no run is waiting on it (already resumed, cancelled,
        or the review belongs to something else). `resolved` is the decision's `ExecResult` (never resolved twice)."""
        rows = await aio.run_blocking(self.list)
        run = next((r for r in rows if r.get("review_id") == review_id and r["status"] == "awaiting_review"), None)
        if run is None:
            return None
        try:
            return await self.resume(run["id"], resolved=resolved)
        except Conflict:
            return None

    @aio.dual
    async def release_takeover(self, session_id: str):
        """Human gave the browser back: continue runs that paused because of the takeover, and also runs that were
        waiting on `request_user` in that same session (e.g. a captcha) - taking control, clearing it and releasing
        is how a human answers that handoff; they should not also have to find the run and press Done."""
        self.gate.takeover.discard(session_id)
        for r in await aio.run_blocking(self.list):
            if r["session_id"] != session_id:
                continue
            if r["id"] in self._user_paused:
                continue  # the user paused this run themselves: handing the browser back must not undo that
            if r["status"] == "paused" and not self.gate.paused:
                try:
                    await self.resume(r["id"], "The user handed the browser back.")
                except Conflict:
                    pass
            elif r["status"] == "needs_user":
                try:
                    await self.resume(r["id"], "The user took control, handled it, and handed the browser back.")
                except Conflict:
                    pass

    @aio.dual
    async def join(self, rid, seconds=60):
        """Wait (bounded) for a run's task to end. Cancelling the waiter does not cancel the run."""
        await self._store.join(rid, seconds)

    @aio.dual
    async def aclose(self, grace: float = 5.0):
        """Shutdown: flag every live run as cancelled, then cancel its task (leaves nothing running)."""
        await self._store.aclose(grace)

    # ---- execution
    async def _spawn(self, rid, history, tracker, review=None):
        coro = self._execute(rid, history, tracker, review)
        if not self.run_async:
            return await coro
        self._store.spawn_task(rid, coro, name=f"browser-run-{rid}")

    async def _execute(self, rid, history, tracker, review=None):
        token = _log.set_turn(f"run-{rid}")   # AG-11: the run's model calls carry its id in the usage ledger
        try:
            return await self._execute_run(rid, history, tracker, review)
        finally:
            _log.reset_turn(token)
            if self.replay is not None:
                await self._replay_close(rid)
            self._run_sid.pop(rid, None)

    async def _replay_close(self, rid):
        tail = self._replay_tail.pop(rid, None)
        if tail is not None:
            await asyncio.gather(tail, return_exceptions=True)  # let queued steps land before the recording is closed
        self._run_sid.pop(rid, None)
        self._replay_started.pop(rid, None)
        try:
            await self.replay.stop(rid)
        except Exception:  # noqa: BLE001 - a recording problem must never change a run's outcome
            log.warning("replay stop failed for %s", rid, exc_info=True)

    def _replay_step(self, rid, ev):
        """Queue one step for the recorder, in order per run (fire-and-forget would let `start` race `event`)."""
        prev = self._replay_tail.get(rid)

        async def go():
            if prev is not None:
                await asyncio.gather(prev, return_exceptions=True)
            try:
                sid = ev.get("session_id") or self._run_sid.get(rid)
                if sid and sid not in self._replay_started.get(rid, ()):
                    self._run_sid[rid] = sid
                    self._replay_started.setdefault(rid, set()).add(sid)
                    await self.replay.start(rid, sid)
                if self._run_sid.get(rid):
                    await self.replay.event(rid, ev)
            except Exception:  # noqa: BLE001 - recording is best effort
                log.warning("replay step failed for %s", rid, exc_info=True)
        self._replay_tail[rid] = asyncio.get_running_loop().create_task(go())

    def _log_step(self, rid: str, ev: dict) -> None:
        """One INFO line per step: which run, which tool, on what, with what result, how long. Never the arguments (typed text may be a secret)
        and never a URL path or query - only the host."""
        sid = ev.get("session_id") or self._run_sid.get(rid)
        host = ""
        if self.mgr is not None and sid:
            try:
                host = _host_of(self.mgr.url_of(sid))
            except Exception:  # noqa: BLE001 - session closed or unknown: log the step without a host
                host = ""
        t = ev.get("target") or {}
        log.info("browser step", extra={"ctx": {
            "run": rid, "step": ev.get("step"), "tool": ev.get("tool"), "status": ev.get("status"), "code": ev.get("code"),
            "target": redact_text(f"{t.get('role', '')} {t.get('name', '')}".strip(), 60) if t else "",
            "review_id": ev.get("review_id"), "ms": ev.get("ms"), "host": host}})

    async def _settle_without_steps(self, rid, goal, ctx, tracker, history, review) -> list[str]:
        """Gap fix (PRF-50): the budget ran out right after a review decision, so no step runs in this cycle. The decision is
        still settled in the step log (the open `awaiting_approval` step becomes completed/denied/failed) through
        `AgentRunner.resume` with a zero budget, which runs no loop and returns the history with the outcome line. Without a
        runner, or for a run paused before the step log existed, only the note line is added, as before."""
        if self.runner is None:
            return [*history, review["note"]]
        state =ResumeState(goal=goal, ctx=ctx, tracker=tracker, history=list(history), tools_filter=BROWSER_TOOLS,
                            history_has_steps=True, keep_going=True, budget=0)
        try:
            res = await self.runner.resume(rid, approved=bool(review.get("approved")), model=None,
                                           load_state=lambda _rid: state, resolved=review.get("resolved"))
        except ValueError:   # no step awaiting approval in the log
            return [*history, review["note"]]
        return list(res.history)

    async def _execute_run(self, rid, history, tracker, review=None):
        r = await aio.run_blocking(self.get, rid)
        self._run_sid[rid] = r["session_id"]
        ctx: Ctx = self.ctx_factory(r["goal"])
        ctx.task_id = None
        for domain in r["allowed_domains"]:   # PB-06: sites a human already approved a first interaction with, in THIS run
            ctx.grants = set(ctx.grants) | {(d, "interact") for d in _domain_variants(domain)}
        limit = r["step_limit"] or self._max_steps()
        used = _count_actions(history)
        cap_s = float(self.st.get_setting("browser.max_agent_seconds", 600) or 0)
        time_left = (cap_s - r["agent_ms"] / 1000) if cap_s > 0 else None
        if used >= limit or (time_left is not None and time_left <= 0):
            if review is not None:   # the decision is kept in the history even though no step runs now
                history = await self._settle_without_steps(rid, r["goal"], ctx, tracker, history, review)
            why = (f"Step budget reached ({used} actions)." if used >= limit else "Time budget reached.")
            await self._asave(rid, status="max_steps", final=why + " Press Continue to allow more.", history=history,
                              steps=used, cycles=r["cycles"] + 1)
            return
        tier = str(self.st.get_setting("browser.agent_tier", "auto") or "auto")
        if tier not in ("auto", "local", "claude"):
            tier = "auto"
        # decided once per run, then kept: a resume after an approval must not drop back to the weaker model
        start_strong = bool(r["escalated"]) or r["start_tier"] == "claude"
        started = time.monotonic()

        def on_event(ev):
            if ev.get("type") == "step":
                self._log_step(rid, ev)
                if self.bus:  # the bus never sees args/targets (typed text may be sensitive)
                    self.bus.publish("browser_step", {"run": rid, **{k: v for k, v in ev.items() if k not in ("args", "target")}})
                sid = ev.get("session_id")
                if sid and sid != self._run_sid.get(rid):  # link the run to its live session at once (dashboard, takeover)
                    self._run_sid[rid] = sid
                    self._bg.spawn(self._asave(rid, session_id=sid), name=f"run-session-{rid}")
                if self.replay is not None:
                    self._replay_step(rid, ev)

        try:
            out = await acall(self.agent.run, r["goal"], ctx, tracker, history,
                              ks=RunGate(self.gate, lambda: self._store.is_cancelled(rid), session=lambda: self._run_sid.get(rid),
                                         user_paused=lambda: rid in self._user_paused), on_event=on_event,
                              max_steps=limit - used, deadline=(started + time_left) if time_left is not None else None,
                              tier=tier, start_strong=start_strong if r["cycles"] else None,
                              **({"runner": self.runner, "run_id": rid, "review": review} if self.runner is not None else {}))
            res: LoopResult = out.result
        except asyncio.CancelledError:
            await self._close_dangling_sessions(history)
            await self._asave(rid, status="cancelled")   # task cancelled (shutdown): record it, then let the cancellation through
            raise
        except Exception:  # noqa: BLE001 - a run must always end in a recorded state
            log.exception("browser run crashed")
            await self._close_dangling_sessions(history)
            await self._asave(rid, status="error", final="The browser run failed unexpectedly.")
            return
        # AG-3: closed set - a loop guard's `interrupted_*` is `stalled`, its detail kept for `reason`
        status, detail = ("cancelled", "") if self._store.is_cancelled(rid) else normalize_status(res.status)
        detail = getattr(res, "reason", "") or detail
        sid = self._last_session_id(res.history)
        total = _count_actions(res.history)
        final = res.final
        started_on = r["start_tier"] or out.start_tier
        if status == "done" and asks_user(final):   # BF-F2: the agent ended on a question; that is a hand-over, not an answer
            status = "needs_user"
        if status == "max_steps" and total >= limit:   # name the budget, and say what Continue does (PB-19)
            final = f"Step budget reached ({total} actions). Press Continue to allow more."
        elif status == "max_steps":
            final = res.final.rstrip(".") + ". Press Continue to allow more."
        cols = dict(status=status, final=final, history=res.history, steps=total, cycles=r["cycles"] + 1, start_tier=started_on,
                    agent_ms=r["agent_ms"] + int((time.monotonic() - started) * 1000),
                    trace=(r["trace"] + out.trace)[-500:],
                    escalated=int(out.escalated or r["escalated"]), tainted=int(tracker.tainted), taint_sources=tracker.sources,
                    review_id=res.review_id)
        if sid:  # the agent picks its own session; link it back to the run row so takeover/Watch can find it
            cols["session_id"] = sid
        if status == "needs_user":
            cols.update(reason=res.final[:300])
        retry_stall = status == "stalled" and not r["auto_resumed"] and total < limit
        if status == "stalled":
            cols.update(reason=(detail or res.final)[:300])
        # a stall that is not retried is a stopped run: its pages go, like an error (Continue opens a fresh session)
        if status in ("error", "cancelled") or (status == "stalled" and not retry_stall):
            await self._close_dangling_sessions(res.history)
        await self._asave(rid, **cols)
        await self._aaudit("browser.run.end", rid, outcome="ok" if status == "done" else "skipped", meta={"status": status})
        if status == "done" and self.on_done is not None:   # PD-51: what the run found becomes memory (best effort)
            try:
                await xcall(self.on_done, rid, r["goal"], final)
            except Exception:  # noqa: BLE001
                log.warning("browser on_done hook failed", exc_info=True)
        # stalled/max_steps are loop guards, not a real decision for the human - only a genuine review or a
        # needs_user handoff should need a click. Give the run one automatic second try; if it trips the same
        # guard again, stop asking for free and surface it for a real Continue click.
        # Only a STALL gets the silent retry, and only while budget is left: running out of steps is a decision for the human (PB-19).
        if retry_stall:
            await self._asave(rid, auto_resumed=1)
            try:
                await self.resume(rid, auto=True)
            except Conflict:
                pass
            return
        if self.on_finish is not None and status != "cancelled":   # PI-30: the origin (e.g. a chat) hears about the outcome
            try:
                res_fin = self.on_finish(await aio.run_blocking(self.get, rid))
                if inspect.isawaitable(res_fin):
                    await res_fin
            except Exception:  # noqa: BLE001 - the run is already saved; a listener must not break it
                log.debug("run finish hook failed", exc_info=True)
        if self.notifier and status in ("needs_user", "awaiting_review"):
            title = "Browser needs you" if status == "needs_user" else "Approval needed"
            res_notif = self.notifier.notify(title, (res.final or "")[:140], kind="needs_you", run=rid)
            if inspect.isawaitable(res_notif):
                await res_notif

    @staticmethod
    def _last_session_id(history):
        """The browser session this run's history actually used (from the `Opened session <id>: ...` tool result),
        so a run row started without a session_id (the normal case: the agent picks its own) still ends up linked to
        the live session for takeover matching and the UI's Watch link. `browser_open` is meant to run once per run,
        but if it somehow ran more than once the most recent open wins."""
        sid = None
        for line in history:
            m = _OPENED_SESSION.search(line)
            if m:
                sid = m.group(1)
        return sid

    async def _close_dangling_sessions(self, history):
        """A run that ends error/cancelled leaves its browser session parked (useful for `done`, where the user may
        want to look at the result) but wastes one of the few concurrent session slots. Close whatever it opened."""
        if self.mgr is None:
            return
        for sid in dict.fromkeys(m.group(1) for line in history for m in [_OPENED_SESSION.search(line)] if m):
            try:
                await self.mgr.close(sid)
            except Exception:  # noqa: BLE001 - best effort: never let cleanup break the run's own result
                log.debug("could not close dangling browser session %s", sid, exc_info=True)

    def _audit(self, action, target, outcome="ok", meta=None):
        if self.audit:
            self.audit.record("user", action, target, outcome=outcome, meta=meta)
