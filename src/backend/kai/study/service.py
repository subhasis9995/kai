"""Study courses as durable background jobs (PST-15..PST-19 / ST-3): scope -> research -> curriculum -> lessons -> practice.

`start` scopes the request (a few seconds), then returns at once and the pipeline runs as a background task: one course at a time, lessons
written by a small worker pool (module 1 first, the lesson the reader opens jumps the queue). Every stage saves its result before the next
begins, so a restart marks the course `interrupted` and `resume` continues at the first unfinished stage without repeating finished lessons.
Money is metered per course against `study.budget_usd`; reaching the cap ends the run cleanly with a partial, readable course.
`on_finish(row)` (set by the web app) posts the result into the chat that asked; its failures are logged only."""
from __future__ import annotations

import asyncio
import contextlib
import datetime
import inspect
import logging

from ..errors import AppError, BadOutput, BudgetStop, Conflict, NotFound
from ..runtime_mode import get_mode
from . import settings
from .curriculum import build_curriculum, target_lessons
from .entity import Entity, resolve_entity
from .lesson import LessonWriter
from .llm import ENGINES, Meter, StudyLLM
from .research import Researcher
from .scope import LEVELS, MODES, Scope, apply_choice, clean_subject, detect_lang, questions_for, scope_request, sensitive_kind
from .store import ACTIVE, STOPPED, StudyStore
from .tutor import Focus

log = logging.getLogger("kai.study")
_YES = frozenset({"yes", "y", "ok", "okay", "go", "start", "confirm", "sure", "go ahead", "do it", "proceed", "continue", "yep", "yeah", "haan", "হ্যাঁ"})
_NO = frozenset({"no", "n", "cancel", "stop", "nope", "don't", "dont", "never mind", "nevermind", "না"})
STAGE_SPAN = {"researching": (0.02, 0.12), "outlining": (0.12, 0.18), "writing": (0.18, 0.88), "practice": (0.88, 1.0)}


def _title(c: dict) -> str:
    return (c["flags"].get("title") or (c["outline"] or {}).get("title") or c["subject"] or c["topic"])[:140]


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


class StudyCourses:
    def __init__(self, store, llm, search, fetch, *, bus=None, audit=None, assets=None, practice=None):
        """`llm` is a gateway (`ask(kind, prompt, tier=, ref=, feature=)`); `search(queries)` and `fetch(url)` read the web;
        `assets` (diagrams, code, images) and `practice` (quiz, cards) are optional stages with `process(cid, lid, meter)` / `make(cid, mid, meter)`."""
        self.st = store
        self.ss = StudyStore(store)
        self.llm = StudyLLM(llm)
        self.research = Researcher(self.llm, search, fetch, self.ss)
        self.writer = LessonWriter(self.llm, self.ss)
        self.bus, self.audit, self.assets, self.practice = bus, audit, assets, practice
        self.on_finish = None
        self.tutor = None
        self.focus = Focus()
        self._sem = asyncio.Semaphore(1)
        self._tasks: dict[str, asyncio.Task] = {}
        self._prio: dict[str, list[str]] = {}
        self.ss.mark_interrupted()

    # ---- reading -------------------------------------------------------------------------------------------------
    def get(self, cid: str, full: bool = False) -> dict:
        c = self.ss.get_course(cid)
        mods = self.ss.list_modules(cid)
        lessons = self.ss.list_lessons(cid, with_sections=False)
        prog = self.ss.get_progress(cid)
        c["modules"] = [{**m, "lessons": [{k: v for k, v in x.items() if k not in ("note_ids",)} | {"done": bool(prog.get(x["id"], {}).get("done"))} for x in lessons if x["module"] == m["id"]]} for m in mods]
        c["lesson_count"], c["ready_count"] = len(lessons), sum(1 for x in lessons if x["status"] == "ready")
        c["progress"] = self._progress(c)
        c["title"] = _title(c)
        c["sources"] = self.ss.list_sources(cid)
        if full:
            c["events"] = self.ss.list_events(cid, 20)
        return c

    def lesson(self, cid: str, lid: str) -> dict:
        les = self.ss.get_lesson(lid)
        if les["course"] != cid:
            raise NotFound(f"no lesson {lid!r} in this course")
        return les

    def list(self, limit: int = 50) -> list[dict]:
        out = []
        for c in self.ss.list_courses(limit):
            lessons = self.ss.list_lessons(c["id"], with_sections=False)
            c["lesson_count"], c["ready_count"] = len(lessons), sum(1 for x in lessons if x["status"] == "ready")
            c["progress"] = self._progress(c)
            c["title"] = _title(c)
            prog = self.ss.get_progress(c["id"])
            c["done_count"] = sum(1 for p in prog.values() if p["done"])
            out.append(c)
        return out

    def board(self, limit: int = 40) -> list[dict]:
        """Rows for the work board: course fields plus module titles and statuses."""
        out = []
        for c in self.ss.list_courses(limit):
            c["modules"] = self.ss.list_modules(c["id"])
            lessons = self.ss.list_lessons(c["id"], with_sections=False)
            c["progress"] = self._progress({**c, "lesson_count": len(lessons), "ready_count": sum(1 for x in lessons if x["status"] == "ready")})
            out.append(c)
        return out

    def _progress(self, c: dict) -> float:
        if c["status"] == "done":
            return 1.0
        lo, hi = STAGE_SPAN.get(c["status"], (0.0, 0.02))
        if c["status"] == "writing" and c.get("lesson_count"):
            return round(lo + (hi - lo) * c["ready_count"] / c["lesson_count"], 3)
        return lo

    def rename(self, cid: str, title: str) -> dict:
        title = " ".join(str(title or "").split())[:140]
        if len(title) < 2:
            raise Conflict("Give the course a name of at least two letters.")
        c = self.ss.get_course(cid)
        self.ss.update_course(cid, flags={**c["flags"], "title": title})
        return self.get(cid)

    def archive(self, cid: str, archived: bool = True) -> dict:
        """Hide a finished course from the library (kept, with its progress); an active one must be stopped first."""
        c = self.ss.get_course(cid)
        if archived and c["status"] in ACTIVE and c["status"] != "waiting":
            raise Conflict("Cancel the course before archiving it.")
        flags = {k: v for k, v in c["flags"].items() if k != "archived"}
        if archived:
            flags["archived"] = True
        self.ss.update_course(cid, flags=flags)
        return self.get(cid)

    def delete(self, cid: str) -> None:
        c = self.ss.get_course(cid)
        if c["status"] in ACTIVE and c["status"] != "waiting":
            raise Conflict("Cancel the course before deleting it.")
        self.ss.delete_course(cid)

    def waiting_for(self, session: str | None) -> dict | None:
        """The course in this chat that is waiting for the user's answer (a scope question or a cost confirmation), if any."""
        if not session:
            return None
        for c in self.ss.list_courses(20):
            if c["session"] == session and c["status"] == "waiting":
                return self.get(c["id"])
        return None

    async def wait(self, cid: str) -> dict:
        t = self._tasks.get(cid)
        if t is not None:
            await asyncio.gather(t, return_exceptions=True)
        return self.get(cid)

    # ---- starting ------------------------------------------------------------------------------------------------
    def _publish(self, kind: str, cid: str, **data):
        if self.bus is not None:
            self.bus.publish(kind, {"id": cid, **data})

    def _set_step(self, cid: str, step: str, status: str | None = None):
        if status:
            self.ss.move(cid, status)
        self.ss.update_course(cid, step=step)
        c = self.ss.get_course(cid)
        self._publish("study_course_progress", cid, status=c["status"], step=step, progress=self._progress({**c, **self._counts(cid)}))

    def _sync_modules(self, cid: str) -> None:
        """A module is `ready` when all its lessons are, `writing` while one is being written, `failed` when one failed and none is pending."""
        lessons = self.ss.list_lessons(cid, with_sections=False)
        for m in self.ss.list_modules(cid):
            states = [x["status"] for x in lessons if x["module"] == m["id"]]
            new = ("writing" if "writing" in states else "ready" if states and all(s == "ready" for s in states)
                   else "failed" if "failed" in states and "todo" not in states else "todo")
            if new != m["status"]:
                self.ss.set_module(m["id"], status=new)

    def _counts(self, cid: str) -> dict:
        lessons = self.ss.list_lessons(cid, with_sections=False)
        return {"lesson_count": len(lessons), "ready_count": sum(1 for x in lessons if x["status"] == "ready")}

    def _defaults(self) -> dict:
        return {"mode": settings.get(self.st, "study.default_mode"), "level": settings.get(self.st, "study.default_level")}

    async def start(self, text: str, session: str | None = None, *, history: str = "", confirm: bool = False, mode: str = "", level: str = "", engine: str = "") -> dict:
        """Scope a request and start the course. The reply row carries `outcome`: started | existing | asking | confirm | declined."""
        if not settings.get(self.st, "study.enabled"):
            raise Conflict("Study courses are turned off.", "Turn them on in Settings.")
        subject_guess = clean_subject(text)
        if subject_guess:
            for c in self.ss.list_courses(30):
                if c["subject"].lower() == subject_guess.lower() and c["status"] in ACTIVE:
                    return {**self.get(c["id"]), "outcome": "existing"}
        sc = await scope_request(self.llm, text, history=history, defaults=self._defaults())
        if mode in MODES or level in LEVELS:      # chosen on the form: the learner's word beats the guess
            sc.mode, sc.level = mode if mode in MODES else sc.mode, level if level in LEVELS else sc.level
            sc.quick = False
            sc.questions = questions_for(sc) if (not sc.subject or not (sc.mode or sc.level)) else []
        if sc.quick:
            return {"outcome": "declined", "subject": sc.subject, "message": "This looks like a quick question rather than a subject to study. Ask it directly, or say you want to study it for a full course."}
        cid = self.ss.create_course(text[:300], sc.subject or "?", sc.mode or "general", sc.level or "beginner", sc.lang, session=session,
                                    budget=settings.get(self.st, "study.budget_usd"))
        care = sensitive_kind(sc.subject)
        # The global "where models run" switch decides (Settings > Models); a per-course engine is only honoured for old API callers.
        mode = get_mode(self.st)
        eng = {"claude_only": "claude", "local_only": "local"}.get(mode) or (engine if engine in ENGINES else settings.get(self.st, "study.default_engine"))
        extra = {"engine": eng if eng in ENGINES else "auto", **({"care": care} if care else {})}
        self.ss.update_course(cid, flags={"scope": sc.as_dict(), "goal": sc.goal, "hours": sc.hours, **extra})
        if sc.questions:
            self.ss.update_course(cid, flags={"scope": sc.as_dict(), "ask": sc.questions[0]["id"], "questions": sc.questions, "goal": sc.goal, "hours": sc.hours, **extra},
                                  step="Waiting for your answer")
            self.ss.move(cid, "waiting")
            self._publish("study_course_progress", cid, status="waiting", step="Waiting for your answer")
            return {**self.get(cid), "outcome": "asking", "questions": sc.questions}
        return await self._maybe_confirm(cid, confirm)

    async def _maybe_confirm(self, cid: str, confirm: bool) -> dict:
        c = self.ss.get_course(cid)
        want = target_lessons(c["level"], float(c["flags"].get("hours") or 0), settings.get(self.st, "study.max_lessons"))
        if c["flags"].get("engine") == "local":
            est = 0.0
        else:
            est = settings.estimate_usd(want, max(2, want // 3), with_images=settings.get(self.st, "study.images"), images=want)
            if c["flags"].get("engine") == "claude":
                est = round(est * 1.5, 2)      # deeper research (more and longer pages, more notes) and no cheap local pass
        self.ss.update_course(cid, est_cost=est)
        limit = settings.get(self.st, "study.confirm_usd")
        if est > limit and not confirm:
            flags = {**c["flags"], "ask": "confirm", "estimate": est}
            self.ss.update_course(cid, flags=flags, step=f"Waiting for your OK (about ${est:.2f})")
            self.ss.move(cid, "waiting")
            self._publish("study_course_progress", cid, status="waiting", step=f"Waiting for your OK (about ${est:.2f})")
            return {**self.get(cid), "outcome": "confirm", "estimate": est}
        return {**await self._launch(cid), "outcome": "started"}

    async def answer(self, cid: str, text: str) -> dict:
        """The user's reply to a question the course is waiting on (style choice, missing subject, or the cost OK)."""
        c = self.ss.get_course(cid)
        if c["status"] != "waiting":
            raise Conflict("This course is not waiting for an answer.")
        flags, ask, reply = dict(c["flags"]), c["flags"].get("ask"), " ".join(str(text or "").split())
        if ask == "confirm":
            word = reply.lower().strip(" .!")
            if word in _NO:
                await self.cancel(cid)
                return {**self.get(cid), "outcome": "cancelled"}
            if word in _YES or not word:
                return {**await self._launch(cid), "outcome": "started"}
            return {**self.get(cid), "outcome": "confirm", "estimate": flags.get("estimate")}
        sc = Scope(**{k: v for k, v in flags.get("scope", {}).items() if k in ("subject", "mode", "level", "lang", "goal", "hours", "quick", "by")})
        if ask == "subject":
            sc.subject = clean_subject(reply)
            sc.lang = detect_lang(reply)
            if not sc.subject:
                return {**self.get(cid), "outcome": "asking"}
            sc2 = await scope_request(self.llm, f"I want to study {sc.subject}", defaults=self._defaults())
            sc.mode, sc.level = sc.mode or sc2.mode, sc.level or sc2.level
            if not (sc.mode or sc.level):
                qs = questions_for(sc)
                flags.update(scope=sc.as_dict(), ask="style", questions=qs)
                self.ss.update_course(cid, subject=sc.subject, flags=flags)
                return {**self.get(cid), "outcome": "asking", "questions": qs}
        else:
            value = _choice_value(reply)
            apply_choice(sc, value)
        flags.pop("ask", None)
        flags.pop("questions", None)
        flags["scope"] = sc.as_dict()
        self.ss.update_course(cid, subject=sc.subject or c["subject"], mode=sc.mode or c["mode"], level=sc.level or c["level"], lang=sc.lang, flags=flags)
        self.ss.move(cid, "scoping")
        return await self._maybe_confirm(cid, False)

    async def _launch(self, cid: str) -> dict:
        c = self.ss.get_course(cid)
        if c["status"] not in ("scoping", "waiting", *STOPPED, "done"):
            return self.get(cid)
        flags = {k: v for k, v in c["flags"].items() if k not in ("ask", "questions")}
        self.ss.update_course(cid, flags=flags, step="Waiting to start")
        target = "writing" if c["status"] == "done" else "scoping"      # a finished course gains a lesson: it goes straight back to writing
        if c["status"] != target:
            self.ss.move(cid, target)
        if self.audit is not None:
            self.audit.record("study", "course.start", cid, meta={"subject": c["subject"]})
        self._publish("study_course_progress", cid, status=target, step="Waiting to start")
        self._tasks[cid] = asyncio.get_running_loop().create_task(self._run(cid))
        return self.get(cid)

    async def resume(self, cid: str) -> dict:
        c = self.ss.get_course(cid)
        if c["status"] not in STOPPED:
            raise Conflict("Only a stopped course can be resumed.", f"This one is {c['status']}.")
        self.ss.update_course(cid, partial=0)
        return await self._launch(cid)

    async def cancel(self, cid: str) -> dict:
        c = self.ss.get_course(cid)
        if c["status"] not in ACTIVE:
            return self.get(cid)
        t = self._tasks.get(cid)
        if t is not None:
            t.cancel()
            await asyncio.gather(t, return_exceptions=True)
        else:
            self.ss.update_course(cid, step="Cancelled")
            self.ss.move(cid, "cancelled")
        return self.get(cid)

    def prioritize(self, cid: str, lid: str) -> None:
        """The reader opened this lesson: write it next (ahead of module order)."""
        les = self.lesson(cid, lid)
        if les["status"] in ("todo", "failed"):
            q = self._prio.setdefault(cid, [])
            if lid not in q:
                q.append(lid)

    async def add_lesson(self, cid: str, module: str, title: str, goal: str, *, focus_lesson: str | None = None) -> dict:
        """Append a lesson to a module (the learner asked to go deeper). It leans on the notes of the lesson it grew from and is written next."""
        c = self.ss.get_course(cid)
        if not any(m["id"] == module for m in self.ss.list_modules(cid)):
            raise NotFound("no such module in this course")
        existing = self.ss.list_lessons(cid, module=module, with_sections=False)
        if len(self.ss.list_lessons(cid, with_sections=False)) >= settings.get(self.st, "study.max_lessons") * 2:
            raise Conflict("This course already has a lot of lessons.", "Start a new course on the topic instead.")
        notes = (self.ss.get_lesson(focus_lesson)["note_ids"] if focus_lesson else []) or [n["id"] for n in self.ss.list_notes(cid, module=module)[:8]]
        lid = self.ss.add_lesson(cid, module, max((x["idx"] for x in existing), default=-1) + 1, title, goal, note_ids=notes, time_min=10, general=not notes)
        self.prioritize(cid, lid)
        if c["status"] in STOPPED or c["status"] == "done":
            await self._launch(cid)
        return self.ss.get_lesson(lid)

    # ---- what the reader has open (per chat session) --------------------------------------------------------------
    def set_focus(self, session: str, course: str, lesson: str | None = None, section: str | None = None, selection: str = "") -> dict:
        self.ss.get_course(course)
        if lesson:
            self.lesson(course, lesson)
        return self.focus.set(session, course, lesson, section, selection)

    def focus_for(self, session: str | None) -> dict | None:
        return self.focus.get(session)

    async def retry_lesson(self, cid: str, lid: str) -> dict:
        les = self.lesson(cid, lid)
        if les["status"] not in ("failed", "todo"):
            raise Conflict("This lesson is already written.")
        self.ss.set_lesson(lid, status="todo", error=None)
        c = self.ss.get_course(cid)
        self.prioritize(cid, lid)
        if c["status"] in STOPPED or c["status"] == "done":
            await self._launch(cid)
        return self.ss.get_lesson(lid)

    # ---- the pipeline --------------------------------------------------------------------------------------------
    async def _run(self, cid: str):
        status = "failed"
        meter = None
        try:
            async with self._sem:
                c = self.ss.get_course(cid)
                meter = Meter(cap=c["budget"], spent=c["cost"], on_charge=lambda usd: self.ss.add_cost(cid, usd))
                status = await self._stages(cid, meter)
        except asyncio.CancelledError:
            self.ss.update_course(cid, step="Cancelled")
            self.ss.move(cid, "cancelled")
            status = "cancelled"
        except BudgetStop:
            status = self._finish_partial(cid)
        except AppError as e:
            self._fail(cid, f"{e.message} {getattr(e, 'hint', '') or ''}".strip()[:300])
        except Exception:  # noqa: BLE001 - a job failure is a result, never a crash of the runner
            log.warning("study course %s failed", cid, exc_info=True)
            self._fail(cid, "Something went wrong while building the course. It was logged.")
        finally:
            for x in self.ss.list_lessons(cid, with_sections=False):
                if x["status"] == "writing":
                    self.ss.set_lesson(x["id"], status="todo")
            self._sync_modules(cid)
            self._prio.pop(cid, None)
        self._publish("study_course_done", cid, status=status)
        try:
            if self.on_finish is not None and status != "cancelled":
                try:
                    r = self.on_finish(self.get(cid, full=True))
                    if inspect.isawaitable(r):
                        await r
                except Exception:  # noqa: BLE001 - posting to the chat is a courtesy; the course is already saved
                    log.warning("study finish hook failed", exc_info=True)
        finally:
            self._tasks.pop(cid, None)

    def _fail(self, cid: str, msg: str):
        self.ss.update_course(cid, error=msg, step="Failed")
        self.ss.move(cid, "failed")

    def _finish_partial(self, cid: str) -> str:
        """The spending limit was reached: keep what exists. A course with at least one lesson is `done` and marked partial."""
        ready = self._counts(cid)["ready_count"]
        if ready:
            self.ss.update_course(cid, partial=1, step=f"Stopped at the spending limit with {ready} lessons written")
            self.ss.move(cid, "done")
            return "done"
        self._fail(cid, "The spending limit was reached before any lesson was written. Raise it in Settings and resume.")
        return "failed"

    async def _stages(self, cid: str, meter: Meter) -> str:
        c = self.ss.get_course(cid)
        flags = dict(c["flags"])
        engine = str(flags.get("engine") or "auto")
        if "entity" not in flags:   # PR-04: pin the exact product before any search
            self._set_step(cid, "Working out exactly what to study", "researching")
            ent = await resolve_entity(self.llm, c["subject"], request=c["topic"], ref=cid, meter=meter)
            flags["entity"] = ent.as_dict()
            if ent.specific and c["mode"] == "technical" and c["level"] == "beginner" and not flags.get("scope", {}).get("level_said"):
                self.ss.update_course(cid, level="intermediate")   # a named cloud product or framework: the learner wants the real thing
                c = self.ss.get_course(cid)
            self.ss.update_course(cid, flags=flags)
        if not flags.get("researched"):
            self._set_step(cid, "Searching the web", "researching")
            cov = await self.research.run(cid, c["subject"], c["mode"], c["level"], meter=meter, progress=lambda s: self._set_step(cid, s),
                                          entity=flags.get("entity"), engine=engine)
            flags.update(researched=True, coverage=cov)
            self.ss.update_course(cid, flags=flags)
        if not self.ss.list_modules(cid):
            self._set_step(cid, "Planning the course", "outlining")
            ent = Entity.from_dict(flags.get("entity"), c["subject"])
            await build_curriculum(self.llm, self.ss, cid, subject=ent.canonical or c["subject"], mode=c["mode"], level=c["level"], lang=c["lang"], goal=str(flags.get("goal") or ""),
                                   hours=float(flags.get("hours") or 0), max_lessons=settings.get(self.st, "study.max_lessons"), meter=meter, focus=ent.focus(), engine=engine)
        self._set_step(cid, "Writing lessons", "writing")
        await self._write_lessons(cid, meter)
        if self.practice is not None and not flags.get("practiced"):
            self._set_step(cid, "Making the quiz and flashcards", "practice")
            for m in self.ss.list_modules(cid):
                if any(x["status"] == "ready" for x in self.ss.list_lessons(cid, module=m["id"], with_sections=False)):
                    await self.practice.make(cid, m["id"], meter)
            flags["practiced"] = True
            self.ss.update_course(cid, flags=flags)
        counts = self._counts(cid)
        if not counts["ready_count"]:
            raise BadOutput("No lesson could be written.", "Try again in a moment.")
        self.ss.update_course(cid, step="Done")
        self.ss.move(cid, "done")
        return "done"

    # ---- lessons: ordering, workers, priority ----------------------------------------------------------------------
    def _next(self, cid: str, reserved: set) -> str | None:
        lessons = self.ss.list_lessons(cid, with_sections=False)
        by_id = {x["id"]: x for x in lessons}
        q = self._prio.get(cid, [])
        while q:
            lid = q.pop(0)
            if lid in by_id and by_id[lid]["status"] in ("todo", "failed") and lid not in reserved:
                return lid
        prev_in_module: dict[str, dict] = {}
        for x in lessons:
            before = prev_in_module.get(x["module"])
            prev_in_module[x["module"]] = x
            if x["status"] != "todo" or x["id"] in reserved:
                continue
            if before is not None and (before["status"] in ("todo", "writing") or before["id"] in reserved):
                continue          # a lesson follows the one before it in its module, so it can see its recap
            return x["id"]
        return None

    async def _write_lessons(self, cid: str, meter: Meter):
        conc = settings.get(self.st, "study.concurrency")
        reserved: set[str] = set()
        stop = asyncio.Event()
        total = self._counts(cid)["lesson_count"]

        async def worker():
            while not stop.is_set():
                if meter.exhausted:
                    raise BudgetStop("The course reached its spending limit.")
                lid = self._next(cid, reserved)
                if lid is None:
                    if reserved:                         # another worker is writing the lesson this one follows
                        await asyncio.sleep(0.01)
                        continue
                    return
                reserved.add(lid)
                try:
                    les = self.ss.get_lesson(lid)
                    n = sum(1 for x in self.ss.list_lessons(cid, with_sections=False) if x["status"] == "ready") + 1
                    self._set_step(cid, f"Writing lesson {min(n, total)} of {total}: {les['title']}")
                    self.ss.set_lesson(lid, status="writing")
                    self._sync_modules(cid)
                    out = await self.writer.write(cid, lid, meter=meter)
                    if out["status"] == "ready":
                        if self.assets is not None:
                            with contextlib.suppress(BudgetStop):
                                await self.assets.process(cid, lid, meter)
                        self._publish("study_lesson_ready", cid, lesson=lid, title=out["title"])
                        c = self.ss.get_course(cid)
                        self._publish("study_course_progress", cid, status=c["status"], step=c["step"], progress=self._progress({**c, **self._counts(cid)}))
                    else:
                        self.ss.set_lesson(lid, status="failed")
                finally:
                    reserved.discard(lid)
                    self._sync_modules(cid)

        results = await asyncio.gather(*[worker() for _ in range(conc)], return_exceptions=True)
        for r in results:
            if isinstance(r, BaseException):
                raise r


def _choice_value(reply: str) -> str:
    """"technical:beginner" as is, or the label of an offered choice."""
    labels = {"complete beginner, technical": "technical:beginner", "i work with it, go deeper": "technical:intermediate",
              "plain-language overview": "general:beginner", "exam or interview prep": "exam:intermediate"}
    r = reply.strip().lower()
    return labels.get(r, r)

