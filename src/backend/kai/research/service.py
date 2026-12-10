"""Deep research as a durable background job (R-2..R-4, R-8 / PR-07, PR-08).

plan -> [approval gate] -> research every question -> gap rounds -> write every section -> executive summary and limits -> ready.
Every question (unit) and every section is saved when it finishes, so a restart marks the report `interrupted` and `resume` continues at
the first unfinished piece without paying again. `pause` is cooperative: it lets the questions in flight finish, starts no new piece, and
the report waits as `paused`. `cancel` is hard. Model calls go through `StudyLLM(feature="deep_research")` (tier escalation on bad JSON,
per-report `Meter`, ledger `ref=<report id>`). `on_finish(row)` / `on_start(row)` (set by the web app) talk to the chat that asked."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

from .. import log as _log
from .. import prompts
from ..errors import AppError, BudgetStop, Conflict, Validation
from ..study.llm import Meter, StudyLLM, extract_json
from ..xcall import xcall
from . import engine as E
from .scope import ResearchScope, scope_research
from .store import ACTIVE, STOPPED, WAITING, ResearchStore

log = logging.getLogger("kai.research.service")

FEATURE = "deep_research"
BUDGET_KEY, BUDGET_DEFAULT, BUDGET_HARD = "research.budget_usd", 3.0, 30.0
APPROVE_KEY = "research.approve_plan"           # deep | always | never
PARALLEL, MAX_UNITS_EDIT, GAP_NEW, DEEPEN_NEW = 3, 16, 4, 4


def gap_room(n_units: int, limits: tuple[int, int, int]) -> int:
    """New questions a gap round may add. Gap questions have their own allowance on top of the plan's (PR-03): the planner
    usually uses every planned question, and sharing one cap meant gap rounds never ran."""
    max_q, _pages, rounds = limits
    return max(0, min(GAP_NEW, max_q + GAP_NEW * rounds - n_units))
COVERED_AT = 0.34                               # share of the question's words the best notes must cover to answer from them
SECTION_TIERS, JSON_TIERS = ("claude", "local"), ("claude", "local")
SUMMARY_BLOCKS = ("headline", "keypoints", "callout")


class _Paused(Exception):
    """Raised inside a run when a pause was requested and the current piece is done."""


class ResearchService:
    def __init__(self, store, llm=None, bus=None, search_fn=None, fetch_fn=None, make_session=None):
        self.st = store
        self.store = ResearchStore(store)
        self.llm = StudyLLM(llm, feature=FEATURE) if llm is not None else None
        self.bus = bus
        self.search, self.fetch = search_fn, fetch_fn
        self.make_session = make_session
        self.on_finish = None
        self.on_start = None
        self.ledger = None          # usage.Ledger (set by build_research): the report's local vs Claude tokens
        self._tasks: dict[str, asyncio.Task] = {}
        self._pause: set[str] = set()
        self.store.mark_interrupted()

    # ---- reading ---------------------------------------------------------------------------------------------------
    def get(self, rid: str) -> dict[str, Any]:
        return self.store.get_report(rid)

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        return self.store.list_reports(limit)

    def board(self, limit: int = 40) -> list[dict[str, Any]]:
        return self.store.list_reports(limit)

    def tokens(self, rids: list[str]) -> dict[str, dict]:
        return self.ledger.by_ref(rids) if self.ledger is not None else {}

    def sources(self, rid: str) -> list[dict[str, Any]]:
        return self.store.sources(rid)

    def _budget(self) -> float:
        try:
            v = float(self.st.get_setting(BUDGET_KEY, BUDGET_DEFAULT))
        except (TypeError, ValueError):
            return BUDGET_DEFAULT
        return min(max(v, 0.0), BUDGET_HARD)

    def get_settings(self) -> dict[str, Any]:
        return {"budget_usd": self._budget(), "approve_plan": self._approve_mode(), "budget_max_usd": BUDGET_HARD}

    def set_settings(self, budget_usd: float | None = None, approve_plan: str | None = None) -> dict[str, Any]:
        if budget_usd is not None:
            if not 0.1 <= budget_usd <= BUDGET_HARD:
                raise Validation(f"The research budget must be between 0.1 and {BUDGET_HARD:g} USD.")
            self.st.set_setting(BUDGET_KEY, round(float(budget_usd), 2))
        if approve_plan is not None:
            if approve_plan not in ("deep", "always", "never"):
                raise Validation("Plan approval must be deep, always or never.")
            self.st.set_setting(APPROVE_KEY, approve_plan)
        return self.get_settings()

    def _approve_mode(self) -> str:
        mode = str(self.st.get_setting(APPROVE_KEY, "deep") or "deep")
        return mode if mode in ("deep", "always", "never") else "deep"

    def _needs_approval(self, depth: str) -> bool:
        mode = self._approve_mode()
        return mode == "always" or (mode == "deep" and depth == "deep")

    def _meter(self, rid: str) -> Meter:
        return Meter(self._budget(), self.store.get_report(rid)["cost"], on_charge=lambda usd: self.store.add_cost(rid, usd))

    # ---- lifecycle -------------------------------------------------------------------------------------------------
    async def start(self, topic: str, session: str = "", lens: str = "", depth: str = "", new_chat: bool = False) -> str:
        scope = scope_research(topic, lens=lens, depth=depth)
        if len(scope.topic) < 2:
            raise Validation("Say what to research.")
        if not session and new_chat and self.make_session is not None:
            try:
                session = await xcall(self.make_session, f"Research: {scope.topic}"[:80])
            except Exception:  # noqa: BLE001 - a report without a chat is still a report; the board and /research page show it
                log.warning("could not create a chat for the research report", exc_info=True)
        rid = self.store.create_report(scope.topic, scope.lens, scope.depth, session=session or "")
        self.store.update_report(rid, flags={"asked": topic[:500], "approved": False})
        self._launch(rid)
        return rid

    def _launch(self, rid: str) -> None:
        self._pause.discard(rid)
        self._tasks[rid] = asyncio.get_running_loop().create_task(self._in_turn(rid, self._run(rid)))

    def _alive(self, rid: str) -> bool:
        t = self._tasks.get(rid)
        return t is not None and not t.done()

    async def wait(self, rid: str) -> dict[str, Any]:
        task = self._tasks.get(rid)
        if task:
            await asyncio.gather(task, return_exceptions=True)
        return self.store.get_report(rid)

    async def pause(self, rid: str) -> dict[str, Any]:
        r = self.store.get_report(rid)
        if r["status"] in WAITING:
            return r
        if r["status"] not in ACTIVE or not self._alive(rid):
            raise Conflict("Only a running report can be paused.", f"This one is {r['status']}.")
        self._pause.add(rid)
        self.store.set_step(rid, "Pausing after the current step")
        self._publish(rid, r["status"], "Pausing after the current step")
        return self.store.get_report(rid)

    async def resume(self, rid: str) -> dict[str, Any]:
        r = self.store.get_report(rid)
        if r["status"] not in STOPPED:
            raise Conflict("Only a paused or stopped report can be resumed.", f"This one is {r['status']}.")
        if self._alive(rid):
            raise Conflict("This report is still finishing its current step.", "Try again in a moment.")
        flags = r["flags"]
        if r["status"] == "awaiting_plan":
            self.store.update_report(rid, flags={**flags, "approved": True})
        self.store.reopen(rid, "researching" if r["outline"] else "planning")
        self._publish(rid, "researching", "Waiting to start")
        self._launch(rid)
        return self.store.get_report(rid)

    async def approve(self, rid: str) -> dict[str, Any]:
        r = self.store.get_report(rid)
        if r["status"] != "awaiting_plan":
            raise Conflict("This report is not waiting for plan approval.", f"It is {r['status']}.")
        return await self.resume(rid)

    async def cancel(self, rid: str) -> dict[str, Any]:
        r = self.store.get_report(rid)
        if r["status"] not in (*ACTIVE, *WAITING):
            return r
        task = self._tasks.get(rid)
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if self.store.get_report(rid)["status"] in (*ACTIVE, *WAITING):       # no live task (paused, awaiting approval, or an earlier process)
            self.store.set_step(rid, "Cancelled")
            self.store.move(rid, "cancelled")
        self._pause.discard(rid)
        self._publish(rid, "cancelled", "Cancelled")
        return self.store.get_report(rid)

    # ---- plan editing (while the plan waits for approval) -----------------------------------------------------------
    def _editable(self, rid: str) -> dict[str, Any]:
        r = self.store.get_report(rid)
        if r["status"] not in ("awaiting_plan", "paused"):
            raise Conflict("The plan can be edited only while it waits for approval or is paused.", f"This report is {r['status']}.")
        return r

    def remove_question(self, rid: str, uid: str) -> dict[str, Any]:
        r = self._editable(rid)
        if len(r["units"]) <= 1 or not any(u["id"] == uid for u in r["units"]):
            raise Conflict("That question cannot be removed.", "A plan needs at least one question.")
        self.store.remove_unit(rid, uid)
        return self.store.get_report(rid)

    def add_question(self, rid: str, question: str, section: str = "") -> dict[str, Any]:
        r = self._editable(rid)
        q = " ".join(str(question or "").split())[:240]
        if len(q) < 8:
            raise Validation("Write the question in a few words.")
        if len(r["units"]) >= MAX_UNITS_EDIT:
            raise Conflict(f"A plan holds at most {MAX_UNITS_EDIT} questions.")
        outline, nu = [dict(s, units=list(s["units"])) for s in r["outline"]], max([int(u["id"][1:]) for u in r["units"]] or [0]) + 1
        target = next((s for s in outline if s["id"] == section), None) or (outline[-1] if outline else None)
        if target is None:
            target = {"id": "s1", "title": "Additional findings", "goal": "", "units": []}
            outline.append(target)
        uid = f"u{nu}"
        target["units"].append(uid)
        self.store.add_units(rid, [{"id": uid, "question": q, "section": target["id"], "status": "todo", "sources": 0, "notes": 0}], outline)
        return self.store.get_report(rid)

    # ---- follow-ups --------------------------------------------------------------------------------------------------
    async def answer_question(self, rid: str, question: str) -> dict[str, Any]:
        """Answer from the notes this report is built on; say so when they do not cover the question."""
        r = self.store.get_report(rid)
        q = " ".join(str(question or "").split())[:500]
        if not q:
            raise Validation("Ask a question.")
        top, cov = E.top_notes(self.store.notes(rid), q)
        if not top or cov < COVERED_AT or self.llm is None:
            out = {"answer": "This report does not cover that. I can research it and add it: say \"go deeper on ...\" or use Go deeper on the report page.", "covered": False, "cites": []}
        else:
            prompt = prompts.render(prompts.load("research.ask"), topic=r["topic"], question=q, notes=E.render_notes(top))
            text, _tier = await self.llm.ask_json("research_ask", prompt, lambda t: t.strip() or None, tiers=SECTION_TIERS, ref=rid, meter=self._meter(rid))
            if text is None:
                raise AppError("No model could answer from the notes.", "Try again in a moment.")
            out = {"answer": text, "covered": True, "cites": sorted({n["n"] for n in top})}
        flags = self.store.get_report(rid)["flags"]
        self.store.update_report(rid, flags={**flags, "qa": [*flags.get("qa", []), {"q": q, "a": out["answer"], "covered": out["covered"]}][-20:]})
        return out

    async def deepen(self, rid: str, instruction: str) -> dict[str, Any]:
        """Research what the reader asked for on top of a finished report: new questions only, touched sections rewritten, version + 1."""
        r = self.store.get_report(rid)
        if r["status"] != "ready":
            raise Conflict("Only a finished report can be deepened.", f"This one is {r['status']}.")
        ins = " ".join(str(instruction or "").split())[:400]
        if len(ins) < 4:
            raise Validation("Say what to add.")
        self.store.begin_deepen(rid)
        self._publish(rid, "researching", "Planning the additions")
        self._tasks[rid] = asyncio.get_running_loop().create_task(self._in_turn(rid, self._deepen(rid, ins)))
        return self.store.get_report(rid)

    @staticmethod
    async def _in_turn(rid: str, coro):
        """AG-11: a research job's model calls carry its id in the usage ledger (`usage.cid`), like chat turns and runs."""
        token = _log.set_turn(f"run-research-{rid}")
        try:
            return await coro
        finally:
            _log.reset_turn(token)

    async def _deepen(self, rid: str, ins: str) -> None:
        try:
            meter = self._meter(rid)
            r = self.store.get_report(rid)
            outline = [dict(s, units=list(s["units"])) for s in r["outline"]]
            listing = "\n".join(f"{i}. {s['title']}" for i, s in enumerate(outline, 1))
            prompt = prompts.render(prompts.load("research.deepen"), topic=r["topic"], instruction=ins, max_new=DEEPEN_NEW, outline=listing)
            qs, _ = await self.llm.ask_json("research_deepen", prompt, lambda t: E.parse_deepen(t, len(outline), DEEPEN_NEW), tiers=JSON_TIERS, ref=rid, meter=meter)
            qs = qs or [{"section": None, "section_title": "Additional findings", "question": ins if len(ins) >= 8 else f"{r['topic']}: {ins}"}]
            nu, ns = max(int(u["id"][1:]) for u in r["units"]) + 1, max(int(s["id"][1:]) for s in outline) + 1
            new_units, touched, made = [], set(), {}
            for q in qs:
                sec = outline[q["section"] - 1] if q["section"] else made.get(q["section_title"])
                if sec is None:
                    sec = {"id": f"s{ns}", "title": q["section_title"], "goal": f"Added on request: {ins}"[:300], "units": []}
                    outline.append(sec)
                    made[q["section_title"]] = sec
                    ns += 1
                sec["units"].append(f"u{nu}")
                new_units.append({"id": f"u{nu}", "question": q["question"], "section": sec["id"], "status": "todo", "sources": 0, "notes": 0})
                touched.add(sec["id"])
                nu += 1
            flags = r["flags"]
            draft = {s["id"]: s for s in r["report"].get("sections", [])}
            self.store.add_units(rid, new_units, outline)
            self.store.update_report(rid, sections_done=[x for x in r["sections_done"] if x not in touched],
                                     flags={**flags, "draft": {k: v for k, v in draft.items() if k not in touched}, "summary_stale": True,
                                            "deepen": [*flags.get("deepen", []), ins], "extra": {s: ins for s in touched}})
        except asyncio.CancelledError:
            self.store.restore_ready(rid)
            raise
        except BudgetStop:
            self.store.restore_ready(rid, "The addition was not made: the report reached its spending limit.")
            await self._notify(rid)
            return
        except Exception as e:  # noqa: BLE001
            log.exception("deepening failed for %s", rid)
            self.store.restore_ready(rid, f"The addition was not made: {getattr(e, 'message', None) or e}")
            await self._notify(rid)
            return
        await self._run(rid)

    # ---- events ----------------------------------------------------------------------------------------------------
    def _publish(self, rid: str, status: str, step: str) -> None:
        if self.bus is not None:
            with contextlib.suppress(Exception):
                self.bus.publish("research_progress", {"id": rid, "status": status, "step": step})

    async def _notify(self, rid: str) -> None:
        r = self.store.get_report(rid)
        if r["status"] in ("cancelled", "paused") or self.on_finish is None:
            return
        try:
            await xcall(self.on_finish, r)
        except Exception as e:  # noqa: BLE001
            log.warning("on_finish failed for research %s: %s", rid, e)

    def _checkpoint(self, rid: str) -> None:
        """Between pieces of work: stop here when a pause was asked for."""
        if rid in self._pause:
            self._pause.discard(rid)
            self.store.set_step(rid, "Paused")
            self.store.move(rid, "paused")
            self._publish(rid, "paused", "Paused")
            raise _Paused

    def _stage(self, rid: str, status: str, step: str) -> None:
        self.store.move(rid, status)
        self.store.set_step(rid, step)
        self._publish(rid, status, step)

    # ---- pipeline --------------------------------------------------------------------------------------------------
    async def _run(self, rid: str) -> None:
        try:
            meter = self._meter(rid)
            r = self.store.get_report(rid)
            scope = ResearchScope(r["topic"], r["lens"], r["depth"])
            if not r["outline"]:
                self._stage(rid, "planning", "Planning the research")
                await self._plan(rid, scope, meter)
                if not r["flags"].get("approved") and self._needs_approval(scope.depth):
                    self._stage(rid, "awaiting_plan", "Review the plan, then approve")
                    await self._notify_gate(rid)
                    return
            self._checkpoint(rid)
            await self._research(rid, scope, meter)
            for _ in range(scope.limits()[2] - self.store.get_report(rid)["flags"].get("gap_rounds", 0)):
                self._checkpoint(rid)
                if not await self._gap_round(rid, scope, meter):
                    break
            self._checkpoint(rid)
            await self._synthesize(rid, scope, meter)
            self._checkpoint(rid)
            await self._review(rid, scope, meter)
        except _Paused:
            return
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                if self.store.get_report(rid)["version"]:       # a finished report that was being deepened keeps its text
                    self.store.restore_ready(rid)
                else:
                    self.store.set_step(rid, "Cancelled")
                    self.store.move(rid, "cancelled")
            raise
        except BudgetStop:
            self._fail(rid, "The report reached its spending limit. Raise the research budget in Settings, then resume.")
        except Exception as e:  # noqa: BLE001 - any failure ends the run as a resumable `failed`
            log.exception("research failed for %s", rid)
            self._fail(rid, getattr(e, "message", None) or str(e))
        finally:
            self._pause.discard(rid)
        await self._notify(rid)

    def _fail(self, rid: str, error: str) -> None:
        with contextlib.suppress(Exception):
            self.store.set_step(rid, "Stopped")
            self.store.move(rid, "failed", error=error)
        self._publish(rid, "failed", error)

    async def _notify_gate(self, rid: str) -> None:
        if self.on_finish is not None:
            with contextlib.suppress(Exception):
                await xcall(self.on_finish, self.store.get_report(rid))

    async def _plan(self, rid: str, scope: ResearchScope, meter: Meter) -> None:
        max_q = scope.limits()[0]
        prompt = prompts.render(prompts.load("research.plan"), topic=scope.topic, lens=scope.lens, depth=scope.depth, lens_guidance=E.LENS_GUIDANCE[scope.lens],
                                max_questions=max_q, extra="")
        plan, _tier = await self.llm.ask_json("research_plan", prompt, lambda t: E.parse_plan(t, max_q), tiers=JSON_TIERS, ref=rid, meter=meter)
        flags = self.store.get_report(rid)["flags"]
        if plan is None:
            plan = E.fallback_plan(scope.topic, scope.lens, max_q)
            flags = {**flags, "notes": [*flags.get("notes", []), "No model could plan this; a standard outline for the lens was used."]}
        outline, units = E.build_units(plan)
        self.store.update_report(rid, outline=outline, units=units, title=plan["title"] or f"Research report: {scope.topic}", flags=flags)

    async def _research(self, rid: str, scope: ResearchScope, meter: Meter) -> None:
        r = self.store.get_report(rid)
        todo = [u for u in r["units"] if u["status"] not in ("done", "empty")]
        if not todo:
            return
        self._stage(rid, "researching", f"Researching 1/{len(r['units'])}")
        sem, pages = asyncio.Semaphore(PARALLEL), scope.limits()[1]

        async def one(u: dict) -> None:
            async with sem:
                if rid in self._pause:
                    return
                cur = self.store.get_report(rid)
                done = sum(1 for x in cur["units"] if x["status"] in ("done", "empty", "failed"))
                step = f"Researching {done + 1}/{len(cur['units'])}: {u['question'][:80]}"
                meter.check()
                self.store.set_unit(rid, u["id"], status="running")
                self.store.set_step(rid, step)
                self._publish(rid, "researching", step)
                self.store.clear_notes(rid, u["id"])
                try:
                    res = await self.units.run(rid, u, scope.topic, scope.lens, pages, meter)
                except BudgetStop:
                    self.store.set_unit(rid, u["id"], status="todo")
                    raise
                except AppError as e:
                    log.warning("research question failed: %s", e)
                    self.store.set_unit(rid, u["id"], status="failed")
                    return
                self.store.set_unit(rid, u["id"], status="done" if res["notes"] else "empty", sources=res["sources"], notes=res["notes"])
                self._publish(rid, "researching", step)

        results = await asyncio.gather(*(one(u) for u in todo), return_exceptions=True)
        for res in results:
            if isinstance(res, BudgetStop):
                raise res
            if isinstance(res, BaseException):
                raise res
        self._checkpoint(rid)

    @property
    def units(self) -> E.UnitResearcher:
        if getattr(self, "_units", None) is None:
            async def nosearch(_qs):
                return []

            async def nofetch(_u):
                return ""
            self._units = E.UnitResearcher(self.llm, self.search or nosearch, self.fetch or nofetch, self.store)
        return self._units

    async def _gap_round(self, rid: str, scope: ResearchScope, meter: Meter) -> bool:
        """One review of coverage; returns True when it added questions (and researched them)."""
        r = self.store.get_report(rid)
        room = gap_room(len(r["units"]), scope.limits())
        if room <= 0:
            return False
        self.store.update_report(rid, flags={**r["flags"], "gap_rounds": r["flags"].get("gap_rounds", 0) + 1})
        self._stage(rid, "researching", "Checking what is missing")
        by_id = {u["id"]: u for u in r["units"]}
        lines = []
        for i, s in enumerate(r["outline"], 1):
            qs = "; ".join(f"{by_id[x]['question']} ({by_id[x]['notes']} notes)" for x in s["units"] if x in by_id)
            lines.append(f"{i}. {s['title']}: {qs}")
        prompt = prompts.render(prompts.load("research.gap"), topic=scope.topic, lens=scope.lens, max_new=room, coverage="\n".join(lines))
        gaps, _ = await self.llm.ask_json("research_gap", prompt, lambda t: E.parse_gaps(t, len(r["outline"]), room), tiers=JSON_TIERS, ref=rid, meter=meter)
        if not gaps:
            return False
        outline = [dict(s, units=list(s["units"])) for s in r["outline"]]
        nu, new = max(int(u["id"][1:]) for u in r["units"]) + 1, []
        for g in gaps:
            sec = outline[g["section"] - 1]
            sec["units"].append(f"u{nu}")
            new.append({"id": f"u{nu}", "question": g["question"], "section": sec["id"], "status": "todo", "sources": 0, "notes": 0})
            nu += 1
        self.store.add_units(rid, new, outline)
        touched = {n["section"] for n in new}
        cur = self.store.get_report(rid)
        self.store.update_report(rid, sections_done=[x for x in cur["sections_done"] if x not in touched],
                                 flags={**cur["flags"], "draft": {k: v for k, v in cur["flags"].get("draft", {}).items() if k not in touched}})
        await self._research(rid, scope, meter)
        return True

    async def _synthesize(self, rid: str, scope: ResearchScope, meter: Meter) -> None:
        r = self.store.get_report(rid)
        self._stage(rid, "synthesizing", "Writing the report")
        srcs = {s["n"]: s for s in self.store.sources(rid)}
        total = len(r["outline"])
        for i, sec in enumerate(r["outline"], 1):
            if sec["id"] in self.store.get_report(rid)["sections_done"]:
                continue
            self._checkpoint(rid)
            step = f"Writing section {i}/{total}: {sec['title'][:70]}"
            self.store.set_step(rid, step)
            self._publish(rid, "synthesizing", step)
            notes = self.store.notes(rid, sec["units"])
            blocks: list[dict] = []
            if notes:
                extra = (self.store.get_report(rid)["flags"].get("extra") or {}).get(sec["id"])
                prompt = prompts.render(prompts.load("research.section"), topic=scope.topic, lens=scope.lens, title=sec["title"], goal=sec["goal"],
                                        notes=E.render_notes(notes)[:16000], extra=f"- The reader also asked: {extra}. Cover it." if extra else "")
                got, _ = await self.llm.ask_json("research_section", prompt, _parse_blocks, tiers=SECTION_TIERS, ref=rid, meter=meter)
                blocks, dropped = E.guard_blocks(got or [], notes)
                if dropped:
                    log.info("research %s section %s: %s unsupported item(s) dropped", rid, sec["id"], dropped)
            if not blocks:
                blocks = _fallback_blocks(notes)
            conf = E.confidence(blocks, srcs)
            cited = sorted(n for n in E.cited_numbers(blocks) if n in srcs)
            cur = self.store.get_report(rid)
            flags = cur["flags"]
            draft = {**flags.get("draft", {}), sec["id"]: {"id": sec["id"], "title": sec["title"], "goal": sec["goal"], "confidence": conf, "blocks": blocks, "sources": cited}}
            self.store.update_report(rid, flags={**flags, "draft": draft})
            self.store.mark_section_done(rid, sec["id"])

    async def _review(self, rid: str, scope: ResearchScope, meter: Meter) -> None:
        self._stage(rid, "reviewing", "Writing the summary and limits")
        r = self.store.get_report(rid)
        draft = r["flags"].get("draft", {})
        sections = [draft[s["id"]] for s in r["outline"] if s["id"] in draft]
        old = r["report"] if r["version"] else {}
        summary, limits, title = old.get("summary") or [], old.get("limitations") or [], old.get("title") or r["title"]
        if not summary or r["flags"].get("summary_stale"):
            digest = "\n\n".join(f"Section: {s['title']} (confidence {s['confidence']})\n" + "\n".join(_texts(s["blocks"])[:6]) for s in sections)
            prompt = prompts.render(prompts.load("research.summary"), topic=scope.topic, lens=scope.lens, sections=digest[:14000])
            got, _ = await self.llm.ask_json("research_summary", prompt, _parse_summary, tiers=JSON_TIERS, ref=rid, meter=meter)
            notes = self.store.notes(rid)
            summary, _d = E.guard_blocks((got or {}).get("summary", []), notes, allowed=SUMMARY_BLOCKS) if got else ([], 0)
            summary = summary or _fallback_summary(scope.topic, sections)
            limits = [str(x)[:300] for x in (got or {}).get("limitations", []) if isinstance(x, str) and x.strip()][:5]
            title = (got or {}).get("title") or r["title"]
        limits = [*limits, *self._computed_limits(r, sections)]
        version = r["version"] + 1
        used = {n for s in sections for n in s["sources"]} | E.cited_numbers(summary)
        report = {"title": str(title)[:160] or f"Research report: {scope.topic}", "topic": scope.topic, "lens": scope.lens, "depth": scope.depth, "version": version,
                  "summary": summary, "sections": sections, "limitations": list(dict.fromkeys(limits)),
                  "sources": [s for s in self.store.sources(rid) if s["n"] in used] or self.store.sources(rid)}
        self.store.update_report(rid, title=report["title"], report=report, markdown=E.to_markdown(report), version=version,
                                 flags={**r["flags"], "summary_stale": False, "extra": {}})
        self.store.set_step(rid, "Ready")
        self.store.move(rid, "ready")
        self._publish(rid, "ready", "Ready")
        if self.bus is not None:
            with contextlib.suppress(Exception):
                self.bus.publish("research_ready", {"id": rid, "title": report["title"]})

    @staticmethod
    def _computed_limits(r: dict, sections: list[dict]) -> list[str]:
        out = []
        empty = [u["question"] for u in r["units"] if u["status"] in ("empty", "failed")]
        if empty:
            out.append(f"No usable sources were found for {len(empty)} question(s), for example: {empty[0][:120]}")
        low = [s["title"] for s in sections if s["confidence"] == "low"]
        if low:
            out.append("Thin evidence (fewer than two independent sources): " + ", ".join(low[:5]))
        out.extend(r["flags"].get("notes", []))
        return out


# ---- parsing helpers -----------------------------------------------------------------------------------------------
def _parse_blocks(text: str):
    d = extract_json(text)
    blocks = d.get("blocks") if isinstance(d, dict) else d if isinstance(d, list) else None
    return blocks if isinstance(blocks, list) and blocks else None


def _parse_summary(text: str):
    d = extract_json(text)
    if isinstance(d, dict) and isinstance(d.get("summary"), list) and d["summary"]:
        return {"title": str(d.get("title") or "")[:160], "summary": d["summary"], "limitations": d.get("limitations") if isinstance(d.get("limitations"), list) else []}
    return None


def _texts(blocks: list[dict]) -> list[str]:
    out = []
    for b in blocks:
        if b["type"] in ("keypoints", "timeline"):
            out += [i.get("text") or i.get("title", "") for i in b["items"]]
        elif b["type"] in ("markdown", "callout", "headline", "quote"):
            out.append(b["text"])
    return [t[:400] for t in out if t]


def _fallback_blocks(notes: list[dict]) -> list[dict]:
    """No model text survived the guard: the section lists what the sources said, each with its source mark."""
    if not notes:
        return [{"type": "callout", "tone": "warn", "text": "The search found nothing usable for this section."}]
    return [{"type": "keypoints", "items": [{"text": n["text"], "cite": [n["n"]]} for n in notes[:8]]}]


def _fallback_summary(topic: str, sections: list[dict]) -> list[dict]:
    items = []
    for s in sections:
        for b in s["blocks"]:
            if b["type"] == "keypoints" and b["items"]:
                items.append({"text": b["items"][0]["text"], "cite": b["items"][0].get("cite", [])})
                break
    return [{"type": "headline", "text": f"Findings on {topic}"}, *([{"type": "keypoints", "items": items[:7]}] if items else [])]

