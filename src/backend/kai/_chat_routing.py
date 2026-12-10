"""ChatEngine mixin: slash-command / free-text routing and the local router-role LLM call (part of the chat.py
split, see chat.py). `_skill_cmd` (the `/skill*` command family) lives here too since it is dispatch's job."""

from __future__ import annotations

import logging
import re
from contextlib import aclosing

from . import aio
from . import chat as _c
from .blog.tools import resume_reply, revise_reply, run_blog_command
from .build.chat import control_reply as build_control_reply
from .build.chat import looks_like_app, run_build_command
from .errors import AppError
from .jobfocus import BlogJobControl, BuildJobControl, JobFocus, ResearchJobControl, StockJobControl, StudyJobControl, ThreadControl
from .notes.actions import start_note
from .notes.kinds import parse_do_on
from .onebrain.brain import Brain, Decision, rule_tree
from .onebrain.catalog import Catalog
from .onebrain.request import Request
from .research.tools import control_reply, follow_up_reply, run_research_command
from .skills import SkillError
from .study.tools import reply_for, run_study_command
from .threads.brief import threads_brief
from .threads.command import is_capture, thread_command, thread_focus_reply
from .threads.tools import capture_text
from .turnctx import current_session
from .xcall import xcall

log = logging.getLogger("kai.chat")
_THREAD_CMD = re.compile(r"^/thread(?:s)?(?:\s+(.*))?$", re.S | re.I)   # the one thread command; `/threads` is the same as `/thread`
_CARD_WORDS = ("mail", "agenda")
_GOAL_WORD = re.compile(r"[a-z0-9]{3,}")


_SKILL_RUN = re.compile(r"^/skill\s+run\s+([a-z0-9][a-z0-9_-]*)\s*(.*)$", re.S | re.I)


class _ChatRoutingMixin:
    async def _dispatch(self, text, sid, history):
        """One door (ADR-015, SPEC-onebrain OB-1): every message becomes a `Request` and the brain decides the plan. Slash commands are
        hints the brain reads, not routes; this method only (1) runs the perceive resolvers that belong to this conversation's state,
        (2) builds the request, (3) hands the brain's decision to `_execute`, which runs it with the chat's own executors."""
        sess = await self.st.a.get_session(sid) or {}
        tm = _THREAD_CMD.match((text or "").strip())
        if tm and getattr(self, "threads", None) is not None:   # /thread: deterministic, SQL only (PTR-23)
            arg = (tm.group(1) or "").strip()
            if getattr(self, "triager", None) is not None and is_capture(arg):
                reply, meta = await self._triaged_capture(arg, sid)
            else:
                reply, meta = await aio.run_blocking(lambda: thread_command(self.threads, arg, session=sid, triager=getattr(self, "triager", None)))
            yield await self._final(sid, "text", reply, meta=meta or None)
            return
        resumed = await self._resolve_pending(text, sid, history)  # perceive: the answer to a question the assistant asked last turn
        if isinstance(resumed, dict) and resumed.get("type") == "_replay":   # a confirmed correction: the original request, fixed, from the top
            async with aclosing(self._dispatch(resumed["text"], sid, history)) as stream:
                async for ev in stream:
                    yield ev
            return
        if resumed is not None:
            yield resumed
            return
        refined = await self._card_followup(text, sid, history)  # perceive: "only unread" right after /mail
        if refined is not None:
            yield refined
            return
        req = self._request(text, sid, history)
        decision = None
        if not req.hints and not req.mode:
            decision = await self._chat_shape(req, sid, sess, history)
        async with aclosing(self._get_brain().handle(req, lambda d: self._execute(d, sid, history), history, decision=decision)) as stream:
            async for ev in stream:
                yield ev

    def _request(self, text, sid, history) -> Request:
        req = Request.from_text(text, session=sid, history=history)
        run = _SKILL_RUN.match(text.strip())   # PSK-21: `/skill run <name> <input>` = the request <input> with that skill pinned
        if run and self.skills is not None:
            req = Request(text=run.group(2).strip() or run.group(1), origin="slash", session=sid, history=history, hints=(f"skill:{run.group(1)}",),
                          slash="skill", raw=text.strip())
        req.meta["bang"] = bool(req.slash) and text.startswith(f"/{req.slash}!")
        # a hint whose executor is not wired in this install is plain text, exactly as before (no skills lib, no cards, no stocks)
        unwired = (
            (req.mode == "admin" and self.skills is None)
            or (req.slash in _CARD_WORDS and (self.card_commands is None or not self.card_commands.match(text)))
            or (req.slash == "stock" and self.stocks is None)
            or (req.slash == "study" and self.study is None)
            or (req.slash == "blog" and getattr(self, "blog", None) is None)
            or (req.slash == "research" and getattr(self, "research", None) is None)
            or (req.slash == "thread" and getattr(self, "threads", None) is None)
            or (req.slash == "build" and getattr(self, "build", None) is None)
            or (req.slash == "team" and getattr(self, "teamchat", None) is None)
        )
        if unwired:
            req = Request(text=text, session=sid, history=history)
        return req

    async def _chat_shape(self, req, sid, sess, history):
        """Perceive, chat-only context that decides how a plain message is read before capabilities are selected: a task-bound chat,
        attached files, a page left open by /browse, a question about the last run, or 'open <site>' with an unsure name.
        Returns the Decision (the brain decides itself when none of these apply)."""
        text = req.text
        job = await self._get_job_focus().handle(sid, text, req)
        if job is not None:
            return job
        if sess.get("task_id"):
            return Decision(
                req,
                "task_qa",
                text,
                capability="task_status",
                arg=str(sess["task_id"]),
                plan=rule_tree(text, "task_status", "task_status"),
                reason="this chat is about one task",
            )
        ctx = await xcall(self.attachments.context, sid, text) if self.attachments is not None else ""
        if ctx:
            return Decision(req, "grounded", text, arg=ctx, plan=rule_tree(text, "reply", "reply"), reason="answer from the attached files")
        live = await self._page_action(text, sid)   # "search iphone" while the browser is on a site: act there, do not just read the page
        if live:
            req.meta["session_id"] = live
            return Decision(req, "agent", text, capability="browser_run", arg=text, plan=rule_tree(text, "agent", "browser_run"),
                            reason="an instruction for the browser session this chat left open")
        page = await self._live_page_ctx(sid)
        if page:
            return Decision(req, "page", text, arg=page, plan=rule_tree(text, "reply", "reply"), reason="follow-up about the open page")
        q = _c.parse_task_query(text)
        if not q and await self._asks_about_run(text, sid):  # PI-12: any phrasing of "how did that go", via working memory
            q = {"kind": "status", "ids": [], "latest": True}
        if q:
            d = Decision(
                req, "task_status", text, capability="task_status", plan=rule_tree(text, "task_status", "task_status"), reason="question about a task or run"
            )
            d.arg = q
            return d
        site_q = await self._free_text_site_check(text, sid)  # PI-20: "open messo" without /browse
        if site_q is not None:
            d = Decision(req, "site_check", text, plan=rule_tree(text, "ask_user"), reason="unsure which site was meant")
            d.arg = site_q
            return d
        return await self._get_brain().decide(req, history)

    def _get_job_focus(self) -> JobFocus:
        if getattr(self, "_job_focus", None) is None:
            self._job_focus = JobFocus([
                StudyJobControl(self),
                BlogJobControl(self),
                ResearchJobControl(self),
                BuildJobControl(self),
                ThreadControl(self),
                StockJobControl(self),   # PCH-07
            ])
        return self._job_focus

    async def _study_shape(self, req, sid):
        return await StudyJobControl(self).handle(sid, req.text, req)

    async def _note_shape(self, req, sid):
        return await ThreadControl(self).handle(sid, req.text, req)

    async def _start_note_job(self, nid: str, sid: str):
        """Start a pending note in THIS chat. Returns (reply, meta, seed): blog / study start their pipeline here (the work card is the reply);
        any other kind returns `seed`, the first message the brain then works on in this same turn."""
        notes = self.notes
        work = getattr(self, "work", None)
        res = await start_note(
            notes, nid, blog_service=getattr(self, "blog", None), study_service=self.study, seed_only=True,
            job_status=(lambda jid: (work.find_job(jid) or {}).get("status")) if work is not None else None,
        )
        note = res["note"]
        job = note["linked_job_id"]
        meta = {"note_id": nid}
        if job and note["kind"] == "blog":
            meta.update({"agent": "blog", "blog_post": job, "work": {"source": "blog", "id": job}})
        elif job and note["kind"] == "study":
            meta["study_course"] = job
        return res["message"] if "seed" not in res else f"Starting on your note: {note['title']}", meta, res.get("seed")

    async def _blog_shape(self, req, sid):
        return await BlogJobControl(self).handle(sid, req.text, req)

    async def _research_shape(self, req, sid):
        return await ResearchJobControl(self).handle(sid, req.text, req)

    def _get_brain(self):
        """The services' brain (set by webapp); a test harness without services gets one over its own hands and model."""
        if getattr(self, "onebrain", None) is None:
            self.onebrain = Brain(self.llm, catalog_fn=self._catalog, has_ladder=self.ladder is not None)
            if self.skills is not None and hasattr(self.skills, "subscribe"):
                self.skills.subscribe(self.onebrain.refresh_now)   # PSK-02: skill changes are callable on the next message
        return self.onebrain

    def _catalog(self):
        reg = self.card_commands.h.registry if self.card_commands is not None else None
        agents = {"browser_run": True, "task_status": True, "reply": True, "skill_author": getattr(self, "skillstudio", None) is not None,
                  "team_run": getattr(self, "teamchat", None) is not None,
                  "agent_author": getattr(getattr(self, "teamchat", None), "agentchat", None) is not None}
        return Catalog.build(reg, skills_dir=getattr(self.skills, "skills_dir", None), agents=agents) if reg is not None else Catalog.build()

    async def _execute(self, d, sid, history):
        """Run one brain decision with the chat's executors (they save messages and stream). Shapes: see onebrain.brain."""
        req, shape, text = d.request, d.shape, d.query
        gen = None
        current_session.set(sid)      # a tool the loop calls (blog_write) learns which chat it works for
        if shape == "admin":
            studio = getattr(self, "skillstudio", None)
            teamchat = getattr(self, "teamchat", None)
            if teamchat is not None and teamchat.handles(req.raw):   # PTM-35: /agent list
                reply, meta = await teamchat.command(req.raw, sid, history)
                yield await self._final(sid, "text", reply, meta=meta or None)
                return
            if studio is not None and studio.handles(req.raw):   # PSK-21: new/delete/restore/approve/try/rollback/trash/edit <change>
                reply, meta = await studio.command(req.raw)
                yield await self._final(sid, "text", reply, meta=meta or None)
                return
            yield await self._final(sid, "text", await aio.run_blocking(self._skill_cmd, req.raw))
            return
        if shape == "agent" and d.capability == "skill_author" and getattr(self, "skillstudio", None) is not None:   # PSK-21: plain words
            reply, meta = await self.skillstudio.request(req.text)
            yield await self._final(sid, "text", reply, meta=meta or None)
            return
        if d.capability.startswith("skill:") and getattr(self, "teamchat", None) is not None and (pb := self.teamchat.svc.skill_team(d.capability)):   # PTM-54: a skill with `team:` runs as that team
            reply, meta = await self.teamchat.request(req.text, sid, forced=True, playbook=pb)
            yield await self._final(sid, "text", reply, meta=meta or None)
            return
        if shape == "agent" and d.capability == "agent_author" and getattr(getattr(self, "teamchat", None), "agentchat", None) is not None:   # PTM-72: plain words
            reply, meta = await self.teamchat.agentchat.request(req.text)
            yield await self._final(sid, "text", reply, meta=meta or None)
            return
        if shape == "agent" and d.capability == "team_run" and getattr(self, "teamchat", None) is not None:   # PTM-35: /team <task> or plain words
            reply, meta = await self.teamchat.request(req.text, sid, forced=True if req.slash == "team" else None)
            yield await self._final(sid, "text", reply, meta=meta or None)
            return
        if shape == "site_check":
            yield d.arg
            return
        if shape == "unavailable":  # honest capabilities: what was asked, why it cannot be done here, where to turn it on
            cap = self._get_brain().catalog().get(d.capability)
            what = (cap.description.rstrip(".") if cap else d.capability).lower()
            yield await self._final(sid, "text", f"I can't do that here yet ({what}): {d.arg}.", meta={"unavailable": d.capability})
            return
        if shape == "task_qa":
            gen = self._task_qa(int(d.arg), req.text, sid, history)
        elif shape == "grounded":  # the user attached files: answer from them first, and say when they do not contain the answer
            gen = self._stream_reply(
                "chat",
                f"{d.arg}\n\nConversation so far:\n{history}\n\nUser: {req.text}\n\nAnswer from the excerpts. If they do not contain the answer, say so.",
                sid,
            )
        elif shape == "page":  # a /browse run left its page open in this chat: follow-ups are about that page
            gen = self._stream_reply(
                "chat",
                f"{d.arg}\n\nConversation so far:\n{history}\n\nUser: {req.text}\n\n"
                "If the question is about the web page above, answer from its text and say if it is not there. Otherwise answer normally.",
                sid,
            )
        elif shape == "task_status":
            q = d.arg if isinstance(d.arg, dict) else (_c.parse_task_query(req.text) or {"kind": "status", "ids": [], "latest": True})
            gen = self._task_query(q, req.raw or text, sid, history)
        elif shape == "card":
            yield await self._cards(*self.card_commands.match(req.raw), sid, history)
            return
        elif shape == "study_answer":
            row = await self.study.answer(d.arg, req.text)
            reply, meta = reply_for(row)
            yield await self._final(sid, "text", reply, meta=meta or None)
            return
        elif shape == "study":
            reply, meta = await self.study.tutor.respond(req.text, d.arg, history)
            yield await self._final(sid, "text", reply, meta=meta or None)
            return
        elif shape == "agent" and d.capability == "study_course":
            reply, meta = await run_study_command(self.study, d.arg, session=sid, history=history)
            yield await self._final(sid, "text", reply, meta=meta or None)
            return
        elif shape == "agent" and d.capability == "stock_analysis":  # PS-18: Kai-native stock review as a background job
            yield await self._start_stock(d.arg, sid)
            return
        elif shape == "note_confirm":
            try:
                reply, meta, seed = await self._start_note_job(d.arg, sid)
            except AppError as e:
                reply, meta, seed = f"I could not start that: {e.message}", {}, None
            yield await self._final(sid, "text", reply, meta=meta or None)
            if seed:        # not a blog or a course: the brain works on the note right here, as if it had been said now
                async with aclosing(self._dispatch(seed, sid, history)) as stream:
                    async for ev in stream:
                        yield ev
            return
        elif shape in ("thread_focus_list", "thread_switch", "thread_new", "thread_add"):
            reply, meta = await aio.run_blocking(thread_focus_reply, self.threads, shape, d.arg, sid)
            yield await self._final(sid, "text", reply, meta=meta or None)
            return
        elif shape == "note_decline":
            await aio.run_blocking(self.notes.update_note, d.arg, pending="")
            day = parse_do_on(req.text)
            if day:
                await aio.run_blocking(self.notes.update_note, d.arg, do_on=day)
            when = f" I set it for {day}." if day else ""
            yield await self._final(sid, "text", f"Okay, it stays in your notes as pending.{when} Open Notes > Pending and press Start whenever you want to begin; it will continue in this chat.")
            return
        elif shape == "agent" and d.capability == "thread_capture" and getattr(self, "threads", None) is not None:
            if getattr(self, "triager", None) is not None:
                reply, meta = await self._triaged_capture(d.arg, sid)
            else:
                reply, meta = await aio.run_blocking(capture_text, self.threads, d.arg, session=sid)
            seed = None
            if meta.get("pending") and await aio.run_blocking(self.st.get_setting, "notes.auto_start", False):
                started, smeta, seed = await self._start_note_job(meta["note_id"], sid)
                reply, meta = f"{reply.split(' It is saved as pending')[0]} Starting it now. {started}", smeta
            yield await self._final(sid, "text", reply, meta=meta or None)
            if seed:
                async with aclosing(self._dispatch(seed, sid, history)) as stream:
                    async for ev in stream:
                        yield ev
            return
        elif shape == "research_control":
            reply, meta = await control_reply(self.research, d.arg[0], d.arg[1])
            yield await self._final(sid, "text", reply, meta=meta or None)
            return
        elif shape == "research_follow_up":
            reply, meta = await follow_up_reply(self.research, d.arg[0], d.arg[1], req.text)
            yield await self._final(sid, "text", reply, meta=meta or None)
            return
        elif shape == "agent" and d.capability == "deep_research":
            reply, meta = await run_research_command(self.research, d.arg, session=sid)
            yield await self._final(sid, "text", reply, meta=meta or None)
            return
        elif shape == "build_control":
            reply, meta = await build_control_reply(self.build, d.arg[0], d.arg[1], d.arg[2])
            yield await self._final(sid, "text", reply, meta=meta or None)
            return
        elif (shape == "agent" and d.capability == "build_app") or (
                shape == "proposal" and req.slash == "task" and getattr(self, "build", None) is not None and looks_like_app(text)
                and await aio.run_blocking(self.st.get_setting, "build.on_task", True)):
            reply, meta = await run_build_command(self.build, d.arg or text, session=sid)
            yield await self._final(sid, "text", reply, meta=meta or None)
            return
        elif shape == "blog_revise":
            reply, meta = await revise_reply(self.blog, d.arg, req.text)
            yield await self._final(sid, "text", reply, meta=meta or None)
            return
        elif shape == "blog_resume":
            reply, meta = await resume_reply(self.blog, d.arg)
            yield await self._final(sid, "text", reply, meta=meta or None)
            return
        elif shape == "agent" and d.capability == "blog_write":
            reply, meta = await run_blog_command(self.blog, d.arg, session=sid)
            yield await self._final(sid, "text", reply, meta=meta or None)
            return
        elif shape == "agent" and d.capability == "browser_run":
            cont = req.meta.get("session_id")   # a follow-up on the open page: same session, no questions, no plan card
            yield await self._browse(d.arg, sid, fresh=bool(req.meta.get("bang")) or bool(cont), history=history,
                                     clarify=not (req.meta.get("bang") or cont), plan_first=not (req.meta.get("bang") or cont), session_id=cont)
            return
        elif shape == "proposal" and req.slash == "task":
            gen = self._task(text, sid, history)
        elif shape == "proposal":
            ask = await self._task_clarification(text, sid, history)  # PI-13: ask once when the request is too vague to plan
            yield ask or await self._final(sid, "proposal", text)
            return
        elif shape == "search":
            if self.ladder is not None and text:
                gen = self._ladder(text, sid, history, force_web=True)
            else:
                gen = self._search(text, sid, history)
        elif shape == "think":
            if self.cognition is not None and text:
                gen = self._think_command(text, sid, history)
            elif self.ladder is not None and text:  # PO-52: the legacy ADK chat path is gone; Cognition (runner adk|loop) is the brain
                gen = self._ladder(text, sid, history, force_web=True)
            elif text:  # no brain wired (bare harness): a plain answer
                gen = self._stream_reply("chat", f"Conversation so far:{chr(10)}{history}{chr(10)}{chr(10)}User: {text}", sid)
            else:
                yield await self._final(sid, "text", f"Please provide a query after /{req.slash or 'think'}.")
                return
        else:
            u = d.understood
            if u is not None and u.rewritten:
                self._turn_text.set(text)
            if u is not None and (u.rewritten or u.multi):
                yield {"type": "status", "text": f"Understood as: {text[:160]}"}
            if shape == "reply":
                goals_line = await self._threads_line()
                gen = self._stream_reply(
                    "chat",
                    (f"{goals_line}{chr(10)}{chr(10)}" if goals_line else "") + f"Conversation so far:{chr(10)}{history}{chr(10)}{chr(10)}User: {text}",
                    sid,
                    meta={"understood": u.as_meta(), "steps": [u.line()]} if u is not None and u.source != "rule" else None,
                )
            elif shape == "ladder":
                gen = self._ladder(text, sid, history, understood=u)
            else:  # loop | decompose: the tool-calling brain over the selected capabilities, planned into sub-questions when several
                intent = getattr(u, "intent", "answer")
                # tools/playbook go as arguments, not context variables: a Stop closes this generator from another context
                playbook_block = (f"{d.playbook}\n\n{d.lessons}".strip() if getattr(d, "lessons", "") else d.playbook) if d.playbook else (getattr(d, "lessons", "") or "")
                catalog = getattr(self._get_brain(), "catalog", None) if getattr(d, "capability", None) else None
                cap = catalog().get(d.capability) if callable(catalog) else None
                scope = getattr(cap, "scope", None)   # PRF-52: a card with an AgentScope narrows the loop; the executor enforces it
                async with aclosing(
                    self._agent_chat(text, sid, history, "search" if intent == "lookup" else "chat", understood=u, tools=d.tools, playbook=playbook_block,
                                     **({"scope": scope} if scope is not None else {}))
                ) as stream:
                    async for ev in stream:
                        yield ev
                return
        if gen is not None:
            async with aclosing(gen) as stream:
                async for ev in stream:
                    yield ev

    # ------------------------------------------------------------ threads
    async def _triaged_capture(self, text: str, sid: str) -> tuple[str, dict]:
        """Keep it through the triager: read, match to an existing thread, link, resolve by intent; the receipt carries the undo (PTR-30..32)."""
        focus = tuple(h["ref_label"] for h in await aio.run_blocking(self.threads.threads_of_session, sid))
        reply, meta = await self.triager.capture(text, session=sid, focus=focus)
        if meta.get("thread"):
            t = await aio.run_blocking(self.threads.get, meta["thread"])
            from .threads.cards import thread_card  # noqa: PLC0415
            meta = {**meta, "cards": [await aio.run_blocking(thread_card, self.threads, t)], "thread_refs": [meta["ref"]]}
        return reply, meta

    async def _threads_line(self) -> str:
        """One compact line of the user's threads for the plain reply path; '' when unavailable (cheap SQL, never fails a reply)."""
        conn = getattr(self.st, "conn", None)
        if conn is None:
            return ""
        try:
            return await aio.run_blocking(lambda: threads_brief(conn, "", compact=True))
        except Exception:  # noqa: BLE001 - context is a help, never a requirement
            log.warning("threads line failed", exc_info=True)
            return ""

    # ------------------------------------------------------------ skill tools
    def _skill_cmd(self, text) -> str:
        """/skills [reload] | /skill <name> | /skill edit|add <name> + SKILL.md text | /skill enable|disable <name>
        Plain sync (disk IO on the skill library): callers run it via `aio.run_blocking`."""
        lib = self.skills
        head, _, body = text.partition("\n")
        parts = head.split()
        try:
            if parts[0] == "/skills":
                if len(parts) > 1 and parts[1] == "reload":
                    return f"Skills reloaded from disk: {len(lib.all_skills())} found."
                rows = lib.all_skills()
                if not rows:
                    return "No skills yet. Add one: /skill add <name> then the SKILL.md text on the next lines."
                lines = "\n".join(
                    f"- {s['name']} · {s['status']} · v{s['version']} · {s['uses']} uses"
                    + (f" ({round(s['success_rate'] * 100)}% worked, last {str(s.get('last_used', ''))[:10]})" if s.get("uses") else "")
                    + (f" · risk {s['max_risk']}" if s.get("max_risk") else "") + f" · {s['description']}" for s in rows)
                return f"{len(rows)} skill{'s' if len(rows) != 1 else ''}:\n{lines}\n\nView: /skill <name>"
            if len(parts) == 2 and parts[1] not in ("edit", "add", "enable", "disable"):
                m = lib._meta(parts[1])
                return f"{parts[1]} · {m['status']} · v{m['version']}\n\n{lib.read_skill(parts[1])}"
            if len(parts) == 3 and parts[1] in ("enable", "disable"):
                lib.set_status(parts[2], "active" if parts[1] == "enable" else "disabled")
                return f"Skill {parts[2]} {'enabled' if parts[1] == 'enable' else 'disabled'}."
            if len(parts) == 3 and parts[1] in ("edit", "add"):
                if not body.strip():
                    return f"Put the SKILL.md text on the lines after `/skill {parts[1]} {parts[2]}`."
                if parts[1] == "edit":
                    v = lib.edit_skill(parts[2], body.strip() + "\n")
                    return f"Skill {parts[2]} updated to v{v} (previous version kept in history). Live now."
                lib.add_skill(parts[2], body.strip() + "\n")
                return f"Skill {parts[2]} added and active."
        except SkillError as e:
            return f"Skill error: {e}"
        return "Usage: /skills · /skills reload · /skill <name> · /skill edit|add <name> + text · /skill enable|disable <name>"
