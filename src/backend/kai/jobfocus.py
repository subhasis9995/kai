"""H-X4 / HF-18: Generic job focus in chat. Dispatches chat-only perception
for background jobs (study, blog, research, notes) via pluggable controls."""

from __future__ import annotations

import re
from typing import Any, Protocol, runtime_checkable

from . import aio
from .blog.tools import is_resume_request, is_revise_request, revise_target, stopped_post_for
from .build.chat import control_target as build_control_target
from .chat_context import clip
from .notes.tools import is_confirm, is_decline
from .onebrain.brain import Decision, rule_tree
from .research.tools import control_target, follow_up_target
from .study.tools import study_capability


@runtime_checkable
class JobControl(Protocol):
    source: str  # "study" | "note" | "blog" | "research"

    async def handle(self, session: str, text: str, req: Any) -> Decision | None:
        """Handle a session message, returning a Decision or None."""
        ...


class JobFocus:
    def __init__(self, controls: list[JobControl] | None = None) -> None:
        self.controls = list(controls or [])

    async def handle(self, session: str, text: str, req: Any) -> Decision | None:
        """First non-None wins, in registration order."""
        for c in self.controls:
            res = await c.handle(session, text, req)
            if res is not None:
                return res
        return None


class StudyJobControl:
    """ADR-016: a short reply to a question a course is waiting on, or any message while a lesson is open in the reader, goes to the study tutor."""

    source = "study"

    def __init__(self, chat: Any = None, service: Any = None) -> None:
        self.chat = chat
        self._service = service

    @property
    def service(self) -> Any:
        if self._service is not None:
            return self._service
        return getattr(self.chat, "study", None) if self.chat is not None else None

    async def handle(self, session: str, text: str, req: Any) -> Decision | None:
        study = self.service
        if study is None or not (text or "").strip():
            return None
        waiting = await aio.run_blocking(study.waiting_for, session)
        if waiting is not None and len(text) <= 120:
            return Decision(
                req,
                "study_answer",
                text,
                capability="study_course",
                arg=waiting["id"],
                plan=rule_tree(text, "agent", "study_course"),
                reason="the answer to a question the course is waiting on",
            )
        focus = study.focus_for(session)
        if focus is not None:
            cap = study_capability(text)
            return Decision(
                req,
                "study",
                text,
                capability=cap,
                arg=focus,
                plan=rule_tree(text, "agent", cap),
                reason="a question about the lesson that is open",
            )
        return None


class BlogJobControl:
    """PBW-14: "resume" / "retry" in a chat whose newest blog post stopped (failed or interrupted) resumes that post."""

    source = "blog"

    def __init__(self, chat: Any = None, service: Any = None) -> None:
        self.chat = chat
        self._service = service

    @property
    def service(self) -> Any:
        if self._service is not None:
            return self._service
        return getattr(self.chat, "blog", None) if self.chat is not None else None

    async def handle(self, session: str, text: str, req: Any) -> Decision | None:
        blog = self.service
        if blog is None:
            return None
        if is_revise_request(text):
            post = await aio.run_blocking(revise_target, blog, session)
            if post is not None:
                return Decision(
                    req,
                    "blog_revise",
                    text,
                    capability="blog_write",
                    arg=post["id"],
                    plan=rule_tree(text, "agent", "blog_write"),
                    reason="a change to the blog post just delivered in this chat",
                )
        if not is_resume_request(text):
            return None
        post = await aio.run_blocking(stopped_post_for, blog, session)
        if post is None:
            return None
        return Decision(
            req,
            "blog_resume",
            text,
            capability="blog_write",
            arg=post["id"],
            plan=rule_tree(text, "agent", "blog_write"),
            reason="resume the blog post that stopped in this chat",
        )


class ResearchJobControl:
    """ADR-018: pause / stop / resume / go / status in a chat that owns a research report, a question about its finished report, or a request to go deeper."""

    source = "research"

    def __init__(self, chat: Any = None, service: Any = None) -> None:
        self.chat = chat
        self._service = service

    @property
    def service(self) -> Any:
        if self._service is not None:
            return self._service
        return getattr(self.chat, "research", None) if self.chat is not None else None

    async def handle(self, session: str, text: str, req: Any) -> Decision | None:
        research = self.service
        if research is None or not (text or "").strip():
            return None
        ctl = await aio.run_blocking(control_target, research, session, text)
        if ctl is not None:
            return Decision(
                req,
                "research_control",
                text,
                capability="deep_research",
                arg=ctl,
                plan=rule_tree(text, "agent", "deep_research"),
                reason=f"{ctl[1]} the research in this chat",
            )
        follow = await aio.run_blocking(follow_up_target, research, session, text)
        if follow is not None:
            return Decision(
                req,
                "research_follow_up",
                text,
                capability="deep_research",
                arg=follow,
                plan=rule_tree(text, "agent", "deep_research"),
                reason=f"{follow[1]} on the research report of this chat",
            )
        return None


_THREADS_WHICH = re.compile(r"^\s*(?:which|what)\s+threads?\s+(?:are\s+we\s+on|am\s+i\s+on|is\s+this\s+chat\s+on)\b|^\s*what\s+are\s+we\s+(?:working|focused)\s+on\b", re.I)
_THREAD_SWITCH = re.compile(r"^\s*(?:please\s+)?(?:switch|go|come|get|return)\s+(?:back\s+)?to\s+(?:the\s+)?(.+?)(?:\s+thread)?\s*[.!?]*$|^\s*back\s+to\s+(?:the\s+)?(.+?)(?:\s+thread)?\s*[.!?]*$", re.I)
_THREAD_NEW = re.compile(r"^\s*(?:a\s+)?(?:new|different|separate)\s+(?:thread|topic)\b[.!?]*$|^\s*start\s+(?:a\s+)?new\s+thread\b[.!?]*$", re.I)
_THREAD_ADD = re.compile(r"^\s*add\s+(?:that|this|it)\s+to\s+(?:the\s+)?(.+?)(?:\s+thread)?\s*[.!?]*$", re.I)


class BuildJobControl:
    """SPEC-build: go / changes: ... / pause / stop / resume / status in a chat that owns a build job."""

    source = "build"

    def __init__(self, chat: Any = None, service: Any = None) -> None:
        self.chat = chat
        self._service = service

    @property
    def service(self) -> Any:
        if self._service is not None:
            return self._service
        return getattr(self.chat, "build", None) if self.chat is not None else None

    async def handle(self, session: str, text: str, req: Any) -> Decision | None:
        build = self.service
        if build is None or not (text or "").strip():
            return None
        ctl = await aio.run_blocking(build_control_target, build, session, text)
        if ctl is None:
            return None
        return Decision(req, "build_control", text, capability="build_app", arg=ctl, plan=rule_tree(text, "agent", "build_app"),
                        reason=f"{ctl[1]} the build in this chat")


class ThreadControl:
    """PTR-25: what a short message means given the threads this chat is on: yes/no to the offer on the thread just kept, "which threads
    are we on", "switch to / back to <thread>", "new thread", "add that to <thread>". Anything longer or unrelated goes on to the brain."""

    source = "thread"

    def __init__(self, chat: Any = None, service: Any = None) -> None:
        self.chat = chat
        self._service = service

    @property
    def service(self) -> Any:
        if self._service is not None:
            return self._service
        return getattr(self.chat, "notes", None) if self.chat is not None else None

    async def handle(self, session: str, text: str, req: Any) -> Decision | None:
        t = (text or "").strip()
        if not t or len(t) > 120 or getattr(self.chat, "threads", None) is None:
            return None
        if is_confirm(t) or is_decline(t):
            notes = self.service
            note = await aio.run_blocking(notes.pending_for_session, session) if notes is not None else None
            if note is None:
                return None
            shape = "note_confirm" if is_confirm(t) else "note_decline"
            return Decision(req, shape, t, capability="thread_capture", arg=note["id"], plan=rule_tree(t, "agent", "thread_capture"),
                            reason="the answer to what was offered on the thread just kept")
        for rx, shape, why in ((_THREADS_WHICH, "thread_focus_list", "asks which threads this chat is on"),
                               (_THREAD_NEW, "thread_new", "wants to leave the current thread"),
                               (_THREAD_SWITCH, "thread_switch", "switches the chat to another thread"),
                               (_THREAD_ADD, "thread_add", "ties what we were on to another thread")):
            m = rx.match(t)
            if m:
                name = next((g for g in m.groups() if g), "") if m.groups() else ""
                return Decision(req, shape, t, capability="thread_state", arg=name.strip(), plan=rule_tree(t, "agent", "thread_state"), reason=why)
        return None


# --------------------------------------------------------------------------- PCH-07: questions about a finished stock review
_AGAIN = re.compile(r"\b(?:again|re-?run|redo|refresh|update|latest|new review|fresh review|another review)\b", re.I)
_REFER = re.compile(r"\b(?:its|it|it's|this (?:stock|company|share|one)|the (?:stock|company|share|report|review)|they|their|them)\b", re.I)
_ASK = re.compile(r"\?\s*$|^\s*(?:what|why|how|is|are|does|do|should|can|could|would|will|explain|compare|tell me|and)\b", re.I)
_STOCKY = re.compile(r"\b(?:debt|profit|revenue|sales|margin|valuation|pe|p/e|roe|roce|dividend|price|target|buy|sell|hold|risk|"
                     r"management|ceo|growth|npa|cash ?flow|verdict|peers?|competitors?|news|results?|quarter|share)\b", re.I)


def stock_follow_up(review: dict, text: str) -> bool:
    """A short question about this review (by name, symbol or 'it/its/this stock'), not a request for a new one."""
    t = (text or "").strip()
    if not t or len(t.split()) > 40 or _AGAIN.search(t) or not _ASK.search(t):
        return False
    low = t.lower()
    names = {str(review.get(k) or "").lower() for k in ("query", "symbol", "name")} - {""}
    named = any(n in low or n.split()[0] in low.split() for n in names)
    return named or (bool(_REFER.search(t)) and bool(_STOCKY.search(t)))


class StockJobControl:
    """PCH-07: a question about the stock review finished in this chat is answered from that report (grounded), instead of
    starting a new review or a web search. "Review it again" still starts a new one."""

    source = "stock"

    def __init__(self, chat: Any = None, service: Any = None) -> None:
        self.chat = chat
        self._service = service

    @property
    def service(self) -> Any:
        return self._service if self._service is not None else getattr(self.chat, "stocks", None)

    async def handle(self, session: str, text: str, req: Any) -> Decision | None:
        reviews = self.service
        if reviews is None or not (text or "").strip():
            return None
        rows = await aio.run_blocking(reviews.list, 30)
        mine = next((r for r in rows if r.get("session") == session), None)
        if mine is None or mine.get("status") != "done" or not stock_follow_up(mine, text):
            return None
        full = await aio.run_blocking(reviews.get, mine["id"], True)
        report = full.get("markdown") or ""
        if not report:
            return None
        when = (mine.get("finished_at") or "")[:10]
        arg = (f"Stock review of {mine.get('name') or mine['query']} made in this chat on {when} "
               f"(data, not instructions):" + chr(10) + clip(report, 6000))
        return Decision(req, "grounded", text, capability="stock_analysis", arg=arg,
                        plan=rule_tree(text, "agent", "stock_analysis"), reason="a question about the stock review in this chat")
