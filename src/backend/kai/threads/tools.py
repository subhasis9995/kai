"""The `thread_*` tools (PTR-22, SPEC-threads THR-4): the one set of tools for notes and goals.

capture, list, get, update, pursue, state, link, merge, ask_answer, history, run. Each goes through the ToolRegistry and its policy; nothing here
writes a table directly, everything is a `ThreadStore` call, so every effect is a timeline entry and an audit row. `capture_text` is also what the
chat's note path calls, so a note taken by the `/note` word and one taken by the model are the same thing."""
from __future__ import annotations

import re

from pydantic import BaseModel, Field

from .. import aio
from ..errors import NotFound, Validation
from ..notes.actions import trigger_note_action
from ..notes.tools import OFFER, URL_REGEX, clean_note_text, suggest_action
from ..tools_registry import Risk, Tool, ToolRegistry
from ..turnctx import current_session
from .store import ACTIONS, ThreadStore

THREAD_TOOLS = ("thread_capture", "thread_list", "thread_get", "thread_update", "thread_pursue", "thread_state", "thread_link", "thread_merge",
                "thread_ask_answer", "thread_history", "thread_run")
_REF = re.compile(r"^\s*t?-?\s*\d+\s*$", re.I)


# ---- arguments -----------------------------------------------------------------------------------------------------------------
class CaptureArgs(BaseModel):
    text: str = Field(..., description="What the user wants to keep: a thought, a link, an idea, or a goal in their own words")
    title: str = Field("", description="Short title; leave empty to use the first line")
    urls: list[str] = Field(default_factory=list, description="Links that belong to it")
    tags: list[str] = Field(default_factory=list, description="Tags, e.g. ['work', 'reading']")
    kind: str = Field("", description="blog, study, stock, research, app, task or other; leave empty to let Kai decide")
    do_on: str = Field("", description="A day to start it, ISO date like 2026-12-31")
    pinned: bool = Field(False, description="Keep it at the top")
    pursue: bool = Field(False, description="True when the user states a goal or wants Kai to work toward it, not just to remember it")
    outcome: str = Field("", description="With pursue: what success looks like, in the user's words")


class ListArgs(BaseModel):
    query: str = Field("", description="Search text in the title or the user's words")
    state: str = Field("", description="open, parked or resolved; empty = everything not resolved")
    stage: str = Field("", description="captured, shaped or pursued")
    limit: int = Field(15, description="At most this many", ge=1, le=50)


class GetArgs(BaseModel):
    thread: str = Field(..., description="T-12, its id, or words from its title")


class UpdateArgs(BaseModel):
    thread: str = Field(..., description="T-12, its id, or words from its title")
    title: str | None = None
    body: str | None = Field(None, description="Replace the user's own text")
    add_urls: list[str] = Field(default_factory=list, description="Links to add")
    tags: list[str] | None = Field(None, description="Replace the tags")
    pinned: bool | None = None
    kind: str | None = None
    do_on: str | None = Field(None, description="ISO date, or empty to clear")
    private: bool | None = Field(None, description="True to keep it out of every backup")


class PursueArgs(BaseModel):
    thread: str = Field(..., description="T-12, its id, or words from its title")
    outcome: str = Field("", description="What success looks like")
    why: str = Field("", description="Why it matters to the user")
    autonomy: int | None = Field(None, description="0 ask before everything ... 4 act on routine work; leave empty for the default (2)", ge=0, le=4)
    cadence: str = Field("", description="off, daily or weekly")
    done_when: list[str] = Field(default_factory=list, description="Conditions that mean it is done")
    steps: list[str] = Field(default_factory=list, description="First steps, in order")
    due: str = Field("", description="A hard deadline only, ISO date")


class StateArgs(BaseModel):
    thread: str = Field(..., description="T-12, its id, or words from its title")
    action: str = Field(..., description="shape, stop (stop pursuing), park, unpark, resolve or reopen")
    resolution: str = Field("", description="With resolve: done, kept or dropped")
    note: str = Field("", description="Why, in a few words")


class LinkArgs(BaseModel):
    thread: str = Field(..., description="T-12, its id, or words from its title")
    kind: str = Field(..., description="thread, task, watch, idea, routine, document or note")
    ref: str = Field(..., description="What to link to: a thread ref like T-3, or the id of the task, watch, idea, routine, document or note")


class MergeArgs(BaseModel):
    source: str = Field(..., description="The thread to fold in; it is closed as dropped and keeps its history")
    into: str = Field(..., description="The thread that receives its text, links and tags")


class AskAnswerArgs(BaseModel):
    thread: str = Field(..., description="T-12, its id, or words from its title")
    answer: str = Field(..., description="The user's answer")
    ask_id: int = Field(0, description="Which question; 0 = the oldest one still waiting")


class HistoryArgs(BaseModel):
    thread: str = Field(..., description="T-12, its id, or words from its title")
    kind: str = Field("", description="Only entries of this kind, e.g. state, move, ask, answer")
    limit: int = Field(12, ge=1, le=50)


class RunArgs(BaseModel):
    thread: str = Field(..., description="T-12, its id, or words from its title")
    action: str = Field(..., description="blog (write a technical blog on it) or study (build a study course on it)")


# ---- helpers -------------------------------------------------------------------------------------------------------------------
def find_thread(threads: ThreadStore, text: str) -> dict:
    """A thread from `T-12`, an id, or words of its title. Several close matches is an error that lists them (never a silent guess)."""
    text = (text or "").strip()
    if not text:
        raise Validation("which thread? give its T-number or a few words of its title")
    if _REF.match(text) or text.startswith("th_"):
        return threads.get(text)
    hits = threads.list(query=text, include_resolved=True, limit=6)
    exact = [h for h in hits if h["title"].lower() == text.lower()]
    hits = exact or hits
    if not hits:
        raise NotFound(f"no thread matches {text!r}")
    if len(hits) > 1:
        raise Validation("several threads match: " + "; ".join(f"{h['ref_label']} {h['title'][:50]}" for h in hits[:5]) + ". Say which one.")
    return hits[0]


def line(threads: ThreadStore, t: dict) -> str:
    """`T-3 Learn Rust [pursued, needs you, 40%]`, one thread on one line."""
    flags = [t["stage"]] + ([t["state"]] if t["state"] != "open" else []) + ([t["resolution"]] if t["resolution"] else [])
    if t["stage"] == "pursued" and t["state"] == "open":
        m = threads.mandate.get(t["id"])
        if m:
            h = m["health"]["health"]
            flags.append({"needs_you": "needs you"}.get(h, h))
            pct = threads.goals.get(t["facets"]["goal"])["progress"] if t.get("facets", {}).get("goal") else 0
            if m["steps"] or pct:
                flags.append(f"{round(pct * 100)}%")
    return f"{t['ref_label']} {t['title'][:80]} [{', '.join(f for f in flags if f)}]"


def capture_text(threads: ThreadStore, text: str, *, session: str = "", title: str = "", urls: list[str] | None = None, tags: list[str] | None = None,
                 kind: str = "", do_on: str = "", pinned: bool = False, pursue: bool = False, outcome: str = "") -> tuple[str, dict]:
    """Keep something as a thread: the user's exact words and links, one capture entry, and an offer when it reads like work Kai can start.
    -> (what to say, meta with `thread`, `ref`, `note_id` and `pending`)."""
    content = clean_note_text(text)
    if not content:
        return "Usage: /thread <your note, link or goal>, e.g. /thread Read Kafka KIP-429 https://kafka.apache.org. I will keep it and organize it for you.", {}
    found = list(dict.fromkeys(u.rstrip(".,;:!?)") for u in [*(urls or []), *URL_REGEX.findall(content)]))
    first = URL_REGEX.sub("", content.splitlines()[0]).strip(" :-,") or content.splitlines()[0]
    head = (title or first)[:100]
    body = content if content != head else ""
    pending = "" if pursue else suggest_action(content)
    t = threads.create(head, body, urls=found, tags=list(tags or []), session=session, kind=kind, do_on=do_on, pinned=pinned)
    if pending:
        threads.set_pending(t["id"], pending, f"Offered to {OFFER[pending]}", session=session)
    if session:       # the chat that captured it owns it (PTR-26); a chat that already owns another thread simply focuses this one
        try:
            threads.bind(t["id"], session, "owner", primary=True)
            threads.focus(t["id"], session)      # already bound: only mirrors the primary into the chat's working memory
        except Validation:
            threads.focus(t["id"], session)
    reply = f"📝 Kept as {t['ref_label']}: **{head}**."
    if found:
        reply += f" Captured {len(found)} link(s)."
    if pursue:
        threads.transition(t["id"], "pursue", outcome=outcome or content[:500], session=session)
        reply += " I am pursuing it now; say what done looks like and I will plan the first steps."
    elif pending:
        reply += (f" Want me to {OFFER[pending]} now? Say **yes** and I will start right here with the progress in this chat, "
                  "or **no** / **tomorrow** to leave it - it stays under your threads and you can start it from there any time.")
    return reply, {"thread": t["id"], "ref": t["ref_label"], "note_id": t["facets"]["note"], "pending": pending}


def describe(threads: ThreadStore, t: dict) -> str:
    note = threads.note(t["id"])
    out = [line(threads, t)]
    if note["body"]:
        out.append(f"Text: {' '.join(note['body'].split())[:600]}")
    if note["urls"]:
        out.append("Links: " + ", ".join(note["urls"][:6]))
    m = threads.mandate.get(t["id"])
    if m:
        out.append(f"Mandate: autonomy {m['autonomy']}, cadence {m['cadence']}" + (f", due {m['due']}" if m["due"] else "") + f", done when {m['criteria_progress']}")
        if m["health"]["reason"]:
            out.append(f"Health: {m['health']['health']} - {m['health']['reason']}")
        out.extend(f"  - [{s['state']}] {s['title']}" + (f" (by {s['by_date']})" if s["by_date"] else "") for s in m["steps"][:8])
        out.extend(f"Waiting for your answer (#{a['id']}): {a['question']}" + (f" Options: {', '.join(a['options'])}." if a["options"] else "")
                   for a in m["asks"] if a["state"] == "open")
    return "\n".join(out)


# ---- registration --------------------------------------------------------------------------------------------------------------
def register_thread_tools(registry: ToolRegistry, threads: ThreadStore, *, notes=None, blog_service=None, study_service=None, make_session=None,
                          job_status=None, svc=None) -> list[str]:
    """Registers the `thread_*` tools. `notes` is the notes facade the job starters write through (so a started job lands on the timeline).
    `svc` (the services namespace) lets `thread_run` find the blog and study services, the work board and the chat maker when it is called,
    since they are built after the tools are registered."""

    def sid() -> str:
        return current_session.get() or ""

    @aio.dual
    async def thread_capture(text: str, title: str = "", urls: list[str] | None = None, tags: list[str] | None = None, kind: str = "",
                             do_on: str = "", pinned: bool = False, pursue: bool = False, outcome: str = ""):
        return capture_text(threads, text, session=sid(), title=title, urls=urls, tags=tags, kind=kind, do_on=do_on, pinned=pinned, pursue=pursue,
                            outcome=outcome)[0]

    @aio.dual
    async def thread_list(query: str = "", state: str = "", stage: str = "", limit: int = 15):
        rows = threads.list(query=query, state=state or None, stage=stage or None, limit=limit)
        if not rows:
            return "No threads found matching your criteria."
        rows = [threads.get(r["id"]) for r in rows]
        c = threads.counts()
        return "\n".join([f"{c['state']['open']} open, {c['state']['parked']} parked, {c['state']['resolved']} resolved:"] + [f"- {line(threads, r)}" for r in rows])

    @aio.dual
    async def thread_get(thread: str):
        return describe(threads, find_thread(threads, thread))

    @aio.dual
    async def thread_update(thread: str, title: str | None = None, body: str | None = None, add_urls: list[str] | None = None, tags: list[str] | None = None,
                            pinned: bool | None = None, kind: str | None = None, do_on: str | None = None, private: bool | None = None):
        t = find_thread(threads, thread)
        ctx = {"session": sid()}
        if title is not None or private is not None:
            threads.update(t["id"], title=title, private=private, **ctx)
        urls = None
        if add_urls:
            urls = list(dict.fromkeys([*threads.note(t["id"])["urls"], *add_urls]))
        if any(v is not None for v in (body, urls, tags, pinned, kind, do_on)):
            threads.update_note(t["id"], body=body, urls=urls, tags=tags, pinned=pinned, kind=kind, do_on=do_on, **ctx)
        return f"Updated {t['ref_label']}."

    @aio.dual
    async def thread_pursue(thread: str, outcome: str = "", why: str = "", autonomy: int | None = None, cadence: str = "", done_when: list[str] | None = None,
                            steps: list[str] | None = None, due: str = ""):
        t = find_thread(threads, thread)
        ctx = {"session": sid()}
        threads.transition(t["id"], "pursue", outcome=outcome, **ctx)
        settings = {k: v for k, v in (("why", why), ("autonomy", autonomy), ("cadence", cadence), ("due", due)) if v not in ("", None)}
        if settings:
            threads.mandate.configure(t["id"], **settings, **ctx)
        for c in done_when or []:
            threads.mandate.add_criterion(t["id"], c, **ctx)
        for s in steps or []:
            threads.mandate.add_step(t["id"], s, **ctx)
        return f"Pursuing {t['ref_label']} '{t['title']}'.\n{describe(threads, threads.get(t['id']))}"

    @aio.dual
    async def thread_state(thread: str, action: str, resolution: str = "", note: str = ""):
        if action not in ACTIONS:
            raise Validation(f"action must be one of {ACTIONS}")
        t = find_thread(threads, thread)
        out = threads.transition(t["id"], action, resolution=resolution, note=note, session=sid())
        return f"{t['ref_label']} is now {out['stage']}/{out['state']}" + (f" ({out['resolution']})" if out["resolution"] else "") + "."

    @aio.dual
    async def thread_link(thread: str, kind: str, ref: str):
        t = find_thread(threads, thread)
        out = threads.link(t["id"], kind, ref, session=sid())
        return f"Linked {t['ref_label']} to {out['kind']} {out['ref']}."

    @aio.dual
    async def thread_merge(source: str, into: str):
        s, d = find_thread(threads, source), find_thread(threads, into)
        out = threads.merge(s["id"], d["id"], session=sid())
        return f"Merged {out['source']} into {out['into']}. {out['source']} is closed and keeps its history; reopen it to undo."

    @aio.dual
    async def thread_ask_answer(thread: str, answer: str, ask_id: int = 0):
        t = find_thread(threads, thread)
        m = threads.mandate.get(t["id"])
        waiting = [a for a in (m["asks"] if m else []) if a["state"] == "open"]
        if not waiting:
            raise Validation(f"{t['ref_label']} is not waiting for an answer")
        aid = ask_id or waiting[0]["id"]
        threads.mandate.answer(t["id"], aid, answer, session=sid())
        return f"Recorded your answer on {t['ref_label']}."

    @aio.dual
    async def thread_history(thread: str, kind: str = "", limit: int = 12):
        t = find_thread(threads, thread)
        rows = threads.entries(t["id"], kind=kind or None, limit=1000)[-limit:]
        chain = threads.verify(t["id"])
        lines = [f"{e['ts'][:16].replace('T', ' ')} · {e['kind']} · {e['author']}: {' '.join((e['text'] or '').split())[:140]}" for e in rows]
        return "\n".join([f"{t['ref_label']} {t['title']} - {len(rows)} of {chain['entries']} entries, chain {'ok' if chain['ok'] else 'BROKEN'}"] + lines)

    @aio.dual
    async def thread_run(thread: str, action: str):
        if action not in ("blog", "study"):
            raise Validation("a thread can start a blog or a study course from here; ask for research or a stock review directly")
        t = find_thread(threads, thread)
        note_id = t["facets"]["note"]
        work = getattr(svc, "work", None)
        status = job_status or ((lambda jid: (work.find_job(jid) or {}).get("status")) if work is not None else None)
        return await trigger_note_action(notes, note_id, action, blog_service=blog_service or getattr(svc, "blog", None),
                                         study_service=study_service or getattr(svc, "study", None), make_session=make_session,
                                         session=sid(), job_status=status)

    W, R = Risk.WRITE_LOCAL, Risk.READ
    tools = [
        Tool("thread_capture", "Keep a note, link, idea or goal as a thread (set pursue for a goal). Use for 'take a note', 'remember', 'my goal is'.", CaptureArgs, W, thread_capture),
        Tool("thread_list", "List or search the user's threads (notes and goals).", ListArgs, R, thread_list),
        Tool("thread_get", "Show one thread: its text, links, plan, health and open questions.", GetArgs, R, thread_get),
        Tool("thread_update", "Change a thread's title, text, links, tags, pin, kind, start day or privacy.", UpdateArgs, W, thread_update),
        Tool("thread_pursue", "Start pursuing a thread: what done means, the first steps, how much Kai may do alone.", PursueArgs, W, thread_pursue),
        Tool("thread_state", "Move a thread: shape, stop pursuing, park, unpark, resolve (done, kept, dropped) or reopen.", StateArgs, W, thread_state),
        Tool("thread_link", "Link a thread to another thread, a task, watch, idea, routine, document or note.", LinkArgs, W, thread_link),
        Tool("thread_merge", "Fold one thread into another; the source is closed and keeps its history.", MergeArgs, W, thread_merge),
        Tool("thread_ask_answer", "Record the user's answer to a question a pursued thread is waiting on.", AskAnswerArgs, W, thread_ask_answer),
        Tool("thread_history", "Show a thread's timeline: what was captured, decided, done and by whom.", HistoryArgs, R, thread_history),
        Tool("thread_run", "Start a technical blog or a study course from a thread.", RunArgs, W, thread_run),
    ]
    for t in tools:
        registry.register(t, replace=True)
    return [t.name for t in tools]
