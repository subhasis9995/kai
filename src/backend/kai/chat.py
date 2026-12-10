"""Chat front door.

* Local model routes free text to chat | search | task (router role, D10).
* Task questions (status / list / result / "why did #2 fail?") are answered from real DB data.
* Replies stream as events; every user message may carry a client_id so repeats are idempotent.
* Auto-detected tasks need a click (proposal -> confirm); `/task` submits immediately.

Stream events: user | delta | final   (final carries the saved message row)

`ChatEngine` is composed from three mixins, one per concern (routing/skill-commands, task Q&A, answer generation) -
see `_chat_routing.py` / `_chat_tasks.py` / `_chat_answer.py`. They import module constants and `parse_task_query`
back from this module (`from . import chat as _c`, never `from .chat import NAME`), the same defensive pattern used
for the BrowserManager split, so a monkeypatch on e.g. `kai.chat.INTENTS` still takes effect wherever it is read."""

import asyncio
import contextvars
import logging
import re
from contextlib import aclosing

from . import aio
from . import log as _log
from .runs import RunStore
from .store import Store
from .xcall import xcall

log = logging.getLogger("kai.chat")
INTENTS = {"chat", "search", "task"}
HISTORY = 10
TERMINAL = ("Done", "Failed")
# Kinds that are the assistant's own reply text, safe to caveman-compress under the "terse replies" identity switch.
# Never "proposal"/"ask_location": those echo the USER's own words back for confirmation, not an assistant reply.
TERSE_KINDS = {"text", "task", "tasklist"}

_ID = re.compile(r"(?:#|\btask\s*(?:id\s*)?#?|\bid\s*)(\d+)", re.I)
_LIST = re.compile(
    r"\b(list|show|see|view)\b.*\btasks\b"
    r"|\b(my|all|recent|running|pending|queued|open|current|active)\b.*\btasks\b"
    r"|\btasks\b.*\b(running|pending|queued|in progress)\b",
    re.I,
)
_STATUS = re.compile(
    r"\b(status|progress|done yet|any update|is it (?:done|ready|finished|complete|running)|is anything running|what is running|are you (?:done|finished)|did you (?:finish|complete)|what(?:'s| is) the status)\b",
    re.I,
)
_RESULT = re.compile(r"\b(result|outcome|output)\b", re.I)
_LATEST = re.compile(r"\b(latest|last|recent|previous|newest)\s+task\b", re.I)
_QUESTION = re.compile(r"^(why|what|how|when|where|who|explain|show|tell|status|did|is|has|does|can|could|give|summar)", re.I)


def parse_task_query(text: str):
    """Deterministic detection of task questions. Returns None for ordinary text."""
    t = text.strip()
    ids = [int(x) for x in _ID.findall(t)]
    if not ids and _LIST.search(t):
        return {"kind": "list"}
    is_question = bool(_QUESTION.match(t)) or t.endswith("?")
    if ids:
        if not (is_question or _STATUS.search(t) or _RESULT.search(t)):
            return None  # e.g. "please refactor #3 module" is work, not a query
        kind = "result" if _RESULT.search(t) else "status" if _STATUS.search(t) else "qa"
        return {"kind": kind, "ids": ids}
    if _LATEST.search(t) or _STATUS.search(t) or (_RESULT.search(t) and re.search(r"\btask\b", t, re.I)):
        return {"kind": "result" if _RESULT.search(t) and not _STATUS.search(t) else "status", "ids": [], "latest": True}
    return None


from ._chat_agent import _ChatAgentMixin  # noqa: E402
from ._chat_answer import _ChatAnswerMixin  # noqa: E402 - after the constants/parse_task_query the mixins read back via `_c`
from ._chat_routing import _ChatRoutingMixin  # noqa: E402
from ._chat_tasks import _ChatTasksMixin  # noqa: E402


class ChatEngine(_ChatRoutingMixin, _ChatTasksMixin, _ChatAnswerMixin, _ChatAgentMixin):
    def __init__(self, store: Store, llm, search, session="default", skills=None, ladder=None, cognitive_agent=None, event_bus=None, cognition=None):
        self.st, self.llm, self.search, self.session = store, llm, search, session
        self.skills = skills
        self.ladder = ladder  # answer ladder (local -> web -> Claude); None = legacy router behaviour
        self.cognitive_agent = cognitive_agent
        self.decomposer = None  # decompose.Decomposer (set by webapp): plan -> sub-questions -> merged answer for list/route/compare questions (PI-65)
        self.cognition = cognition  # PC-17: Cognition brain (supersedes cognitive_agent for /think /brain /react)
        self.event_bus = event_bus
        # PC-22 (C-R4): the same `agent_run` table PC-19/20/21/23 already use, tagged kind="chat". Guarded by
        # hasattr because a handful of tests build ChatEngine on a bare stand-in store (no `.conn`) that never
        # pauses and never touches self.runs - see test_chat_ladder.py.
        self.runs = RunStore(store, bus=event_bus) if hasattr(store, "conn") else None
        self.ledger = None  # usage.Ledger (set by webapp): per-turn local/Claude token tally on every reply
        self.agent_runner = None  # AgentRunner (set by webapp, PRF-50): a paused chat run's steps are logged and resumed through it
        self._turn_mark = contextvars.ContextVar("turn_mark", default=None)
        self._turn_text = contextvars.ContextVar("turn_text", default=None)  # the user message, for the presenter
        self.presenter_ask = None  # gateway ask (set by webapp): local-model layout of long replies (ADR-013)
        self._view_tasks: set = set()
        self.delegate_router = None  # delegate_router.Router (set by webapp): suggests/starts a Claude Code job (PX-13)
        self.suggest = None  # didyoumean.Suggesters (set by webapp): known names for "did you mean ...?" when a search finds nothing
        self.delegate = None  # delegate.Delegate (set by webapp)
        self.teamchat = None  # teams.chat.TeamChat (set by webapp): /team, /agent and plain-words team runs (PTM-35)
        self.skillstudio = None  # skillstudio.chat.SkillChat (set by webapp): /skill new|edit|delete|restore|approve|try and plain-words skill authoring (PSK-21)
        self.stocks = None  # stocks.StockAnalyst (set by webapp): powers /stock (PS-05)
        self.blog = None  # blog.BlogWriterService (set by webapp): /blog and the follow-ups of a delivered post
        self.research = None  # research.ResearchService (set by webapp): /research, control words and follow-ups of a report (ADR-018)
        self.build = None  # build.BuildService (set by webapp): /build, /task for app-sized work, gates and control words of a BMAD build (ADR-024)
        self.threads = None  # threads.ThreadStore (set by webapp): notes and goals are threads; a capture in a chat binds the chat to it (PTR-22)
        self.triager = None  # threads.triage.Triager: reads, matches and resolves a capture (PTR-30)
        self.notes = None  # notes.NotesStore (set by webapp): a note taken in a chat stays in that chat and may start a job there (PNT-11)
        self.study = None  # study.StudyCourses (set by webapp): powers /study and the in-lesson tutor (ADR-016)
        self.cortex = None  # MemoryCortex (set by webapp): confirmed aliases + episodic memory of what chat did
        self.turns = None  # TurnRunner (set by chat_api): detached turns, what is running per session
        self.on_turn = None  # optional fn(session, user_text, answer) after each ladder answer (async or plain)
        self.browser_runs = None  # BrowserRuns (set by webapp): powers /browse
        self.attachments = None  # Attachments (set by services): files the user attached to a chat, used to ground answers
        self.card_commands = None  # CardCommands (set by webapp): /mail /agenda /finance /docs /reviews /goals

    # ------------------------------------------------------------------ public
    @aio.dual
    async def handle(self, text: str, session=None) -> list[dict]:
        """Non-streaming convenience: run to completion, return the saved assistant messages."""
        async with aclosing(self._stream(text, session)) as events:
            return [e["message"] async for e in events if e["type"] == "final"]

    async def _stream(self, text: str, session=None, client_id=None):
        """One chat turn as events. Closing the stream (client stop / disconnect / task cancel) saves the partial
        reply marked "(stopped)"; the generator never swallows the cancellation."""
        text = (text or "").strip()
        if not text:
            return
        sid = session or self.session
        if client_id:
            prev = await self.st.a.get_chat_by_client(sid, client_id)
            if prev:  # duplicate send: replay what was stored, compute nothing
                yield {"type": "user", "message": prev}
                for m in await self.st.a.get_chat(sid, after_id=prev["id"]):
                    if m["role"] != "assistant":
                        break
                    yield {"type": "final", "message": m}
                return
        self._turn_text.set(text)
        # AG-11: a turn id, stamped on every model call of this turn (usage.cid); the reply's token tally is `since(turn id)`,
        # so a concurrent background job (research, dream, another chat) is never counted in this turn
        self._turn_mark.set(_log.new_turn("turn") if self.ledger is not None else None)
        history = await self._history(sid)
        mid = await self.st.a.add_chat(sid, "user", "text", text, client_id=client_id)
        yield {"type": "user", "message": await self.st.a.get_chat_message(mid)}
        try:
            answers = []
            async with aclosing(self._dispatch(text, sid, history)) as events:
                async for ev in events:
                    if ev.get("type") == "final":
                        answers.append(ev["message"])
                    yield ev
            await self._after_turn(sid, text, answers)
            self._spawn(self._retitle(sid))   # PCH-06: in the background, after the reply
            offer = await self._delegate_offer(text, sid)
            if offer:
                yield offer
        except Exception as e:  # noqa: BLE001 - surface model/search failures inside the chat
            log.exception("chat turn failed")
            if self.ladder is not None:
                yield await self._final(sid, "text", "Something went wrong while answering. It was logged; please try again.", meta={"error": True})
            else:
                yield await self._final(sid, "text", f"Sorry, something failed: {e}", meta={"error": True})

    def _spawn(self, coro) -> None:
        """Fire-and-forget work after a turn; the task is held so it is not garbage-collected mid-flight."""
        bg = self.__dict__.setdefault("_bg", set())
        t = asyncio.get_running_loop().create_task(coro)
        bg.add(t)
        t.add_done_callback(bg.discard)

    async def _after_turn(self, sid, text, answers):
        """One post-turn hook for every path (command, card, browse, task, free text): let the memory learner see the message
        (the ladder path already did), and record an episode when the turn ran a command. Never raises."""
        try:
            if self.on_turn is not None and not getattr(self, "_learned", None) == (sid, text):
                await xcall(self.on_turn, sid, text, None)
            if text.startswith("/") and answers:
                await self._remember_turn(sid, text, (answers[-1].get("content") or "")[:200])
        except Exception:  # noqa: BLE001 - memory is a courtesy, never part of the reply
            log.debug("after-turn hook failed", exc_info=True)

    async def _delegate_offer(self, text: str, sid: str):
        """After the normal answer: for a heavy request, a suggestion card ("Run this in Claude Code?") - or, when the user
        switched on `delegate.auto.<category>` and a folder is allowed, a started plan-mode job (X-D8). Never raises."""
        router = self.delegate_router
        if router is None:
            return None
        try:
            d = await aio.run_blocking(router.decide, text)
            if d["action"] == "none":
                return None
            if d["action"] == "auto" and self.delegate is not None:
                roots = self.delegate.roots()
                if roots:
                    job = await self.delegate.submit(text, roots[0], mode="plan")
                    return await self._final(sid, "text", "Started in Claude Code (read-only plan mode).", meta={"delegate_job": job["id"]})
            meta = {"delegate_suggestion": {"prompt": text[:2000], "category": d["category"], "est_usd": d["est_usd"]}}
            return await self._final(sid, "text", d["message"], meta=meta)
        except Exception:  # noqa: BLE001 - a suggestion is a courtesy; it must never break the chat turn
            log.warning("delegate offer failed", exc_info=True)
            return None

    stream = aio.dual_stream(_stream)  # `async for ev in chat.stream(...)`; legacy threads may `for ev in ...`

    @aio.dual
    async def confirm(self, message_id: int) -> int:
        """Turn a proposal message into a real task (idempotent)."""
        m = await self.st.a.get_chat_message(message_id)
        if m is None or m["kind"] not in ("proposal", "task"):
            raise ValueError("not a task proposal")
        if m["task_id"]:
            return m["task_id"]
        tid = await self.st.a.create_task("web", "me", m["content"])
        await self.st.a.update_chat(message_id, kind="task", task_id=tid)
        return tid

    @aio.dual
    async def ask_location(self, message_id: int):
        """Turn a proposal into a 'where should the output go?' card (no task yet)."""
        m = await self.st.a.get_chat_message(message_id)
        if m is None or m["kind"] not in ("proposal", "ask_location"):
            raise ValueError("not a task proposal")
        await self.st.a.update_chat(message_id, kind="ask_location")

    @aio.dual
    async def start(self, message_id: int, path=None) -> int:
        """Create the task for an ask_location card, storing output in `path` (default: settings folder)."""
        m = await self.st.a.get_chat_message(message_id)
        if m is None or m["kind"] not in ("ask_location", "proposal", "task"):
            raise ValueError("not a task proposal")
        if m["task_id"]:
            return m["task_id"]
        tid = await self.st.a.create_task("web", "me", m["content"], workspace=path, context=(m.get("meta") or {}).get("context"))
        await self.st.a.update_chat(message_id, kind="task", task_id=tid)
        return tid

    @aio.dual
    async def sync_notices(self, sid) -> list[dict]:
        """Post one 'finished/failed' notice per task card in this chat (never in task-bound chats)."""
        sess = await self.st.a.get_session(sid)
        if not sess or sess["task_id"]:
            return []
        new = []
        msgs = await self.st.a.get_chat(sid)
        for tid in dict.fromkeys(m["task_id"] for m in msgs if m["kind"] == "task" and m["task_id"]):
            t = await self.st.a.get_task(tid)
            key = f"notice:{tid}"
            if not t or t["status"] not in TERMINAL or await self.st.a.get_chat_by_client(sid, key):
                continue
            body = (
                f"Task #{tid} finished.\n\nResult:\n{t['result'] or '(no summary)'}"
                if t["status"] == "Done"
                else f"Task #{tid} failed.\n\n{t['result'] or 'No reason recorded.'}"
            )
            mid = await self.st.a.add_chat(sid, "assistant", "text", body, client_id=key)
            new.append(await self.st.a.get_chat_message(mid))
        return new
