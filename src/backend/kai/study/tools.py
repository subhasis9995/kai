"""Study courses inside Kai (PST-20..PST-23): the `/study` command, the tools the brain can pick, wiring to the web, the sandbox and the chat.

The work is done by `kai.study` (research, curriculum, lessons, practice) as a durable background job. Every model call goes through the normal
gateway; the tools below go through the ToolRegistry and its policy like every other side effect."""
import importlib.util
import logging
import re
from pathlib import Path

from pydantic import BaseModel, Field

from .. import aio
from ..errors import AppError
from ..paths import state_dir
from ..tools_registry import Risk, Tool, Untrusted
from ..usage import job_meta
from .assets import Assets
from .practice import Practice
from .service import StudyCourses
from .tutor import CAPABILITY, Tutor, classify

log = logging.getLogger("kai.study")
__all__ = ["CAPABILITY", "StudyArgs", "build_study", "classify", "on_study_finished", "register_study_tools", "reply_for", "run_study_command", "study_capability"]


async def run_study_command(courses: StudyCourses, text: str, session: str | None = None, history: str = "") -> tuple[str, dict]:
    """`/study <topic>` or "I want to study X" -> (reply text, message meta). Failures are plain sentences, never a stack trace."""
    if not text.strip():
        return "Usage: /study <what you want to learn>, for example /study Docker networking. I research it, then write the lessons one by one.", {}
    try:
        row = await courses.start(text, session=session, history=history)
    except AppError as e:
        return f"I could not start the course: {e.message} {getattr(e, 'hint', '') or ''}".strip(), {}
    except Exception:  # noqa: BLE001 - always answer in chat
        log.warning("study start failed", exc_info=True)
        return "I could not start the course: something went wrong. It was logged.", {}
    return reply_for(row)


def study_capability(text: str) -> str:
    """Which in-lesson capability a message asks for: study_ask, study_simplify, study_example, study_quiz_me, study_add_lesson or study_define."""
    return CAPABILITY[classify(text)]


def reply_for(row: dict) -> tuple[str, dict]:
    """The chat reply and message meta for a start/answer outcome (`started`, `existing`, `asking`, `confirm`, `declined`, `cancelled`)."""
    out, cid = row.get("outcome"), row.get("id")
    meta = {"study_course": cid, "status": row.get("status"), "work": {"source": "study", "id": cid}} if cid else {}
    if out == "declined":
        return row["message"], {}
    if out == "cancelled":
        return "OK, I cancelled that course.", meta
    if out == "existing":
        return f"A course on **{row['title']}** is already in progress. Open it any time; lessons appear as they are written.", meta
    if out == "asking":
        q = row["questions"][0]
        if q["id"] == "subject":
            return "What would you like to study?", meta
        labels = [o["label"] if isinstance(o, dict) else o for o in q.get("options") or q.get("items") or []]
        return f"Before I start on **{row['subject']}**: {q.get('prompt') or q.get('question')}\n\n" + "\n".join(f"- {x}" for x in labels), {**meta, "study_ask": {"question": q.get("prompt"), "items": labels}}
    if out == "confirm":
        return (f"A full course on **{row['subject']}** will use the model for research and every lesson, roughly **${row['estimate']:.2f}**. "
                "Reply **yes** to start or **no** to cancel."), meta
    return (f"Started your course on **{row['subject']}**. I'm researching it first, then writing the lessons one by one. "
            "You can open it and start reading as soon as the first lesson is ready."), meta


async def on_study_finished(chat, row: dict) -> None:
    """Post the finished (or failed) course into the chat that asked for it, mark it unread, notify once. Never raises."""
    sid = row.get("session")
    if not sid:
        return
    try:
        if row["status"] == "done":
            note = " It stopped at the spending limit, so some lessons are missing." if row.get("partial") else ""
            body = (f"Your course **{row['title']}** is ready: {row['ready_count']} lessons in {len(row['modules'])} modules, with a quiz and flashcards for each module.{note} "
                    f"Open it in Study: /study/{row['id']}")
        else:
            body = f"I could not finish the course on {row['subject']}: {row.get('error') or row['status']}"
        await chat._final(sid, "text", body, meta={"agent": "study", "study_course": row["id"], "status": row["status"], **await job_meta(getattr(chat, "ledger", None), row["id"])})  # noqa: SLF001
        await chat.st.a.set_session_unread(sid, True)
        bus = getattr(chat, "event_bus", None)
        if bus is not None:
            bus.publish("notification", {"title": "Course " + ("ready" if row["status"] == "done" else "failed"), "body": row["title"], "kind": "info"})
            bus.publish("chat_turn_done", {"session_id": sid})
    except Exception:  # noqa: BLE001 - the course is saved; this is only the courtesy post
        log.warning("posting the course to chat failed", exc_info=True)


class StudyArgs(BaseModel):
    request: str = Field(min_length=2, max_length=600, description="What the user wants to study, in their words, e.g. 'Docker networking for a beginner'")


class OpenArgs(BaseModel):
    name: str = Field(default="", max_length=120, description="Part of the course name; empty means the most recent course")


class QuizArgs(BaseModel):
    name: str = Field(default="", max_length=120, description="Part of the course name; empty means the most recent course")
    lesson: str = Field(default="", max_length=120, description="Part of a lesson title; empty means the weakest or next lesson")


class NoArgs(BaseModel):
    pass


def _match(courses: list[dict], name: str) -> dict | None:
    words = [w for w in re.findall(r"\w+", name.lower()) if len(w) > 2]
    if not words:
        return courses[0] if courses else None
    scored = [(sum(w in f"{c['title']} {c['subject']} {c['topic']}".lower() for w in words), c) for c in courses]
    best = max(scored, key=lambda x: x[0], default=(0, None))
    return best[1] if best[0] else None


def register_study_tools(reg, courses: StudyCourses, probe=None) -> list[str]:
    """`study_course` starts a course (WRITE_LOCAL + network: it spends model tokens and reads the web, so a run holding untrusted text must have it
    reviewed); `study_open` and `study_due` read the learner's own courses and cards."""

    async def study_course(request):
        row = await courses.start(request)
        if row.get("outcome") in ("declined",):
            return {"started": False, "note": row["message"]}
        return {"course_id": row.get("id"), "outcome": row.get("outcome"), "status": row.get("status"),
                "note": "Running in the background; the learner can open /study/" + str(row.get("id")) + " as soon as the first lesson is written."}

    def study_open(name=""):
        c = _match(courses.list(30), name)
        if c is None:
            return {"found": False, "note": "No study course matches that name."}
        nxt = next((x for m in courses.get(c["id"])["modules"] for x in m["lessons"] if x["status"] == "ready" and not x["done"]), None)
        weak = courses.practice.weak_lessons(c["id"], 1) if courses.practice else []
        return Untrusted("study", f"course {c['id']} [{c['status']}] {c['title']}: {c['ready_count']}/{c['lesson_count']} lessons written, {c['done_count']} finished. "
                                   f"Link: /study/{c['id']}" + (f". Next lesson: {nxt['title']}" if nxt else "") + (f". Worth another look: {weak[0]['title']}" if weak else ""))

    async def study_quiz_me(name="", lesson=""):
        c = _match(courses.list(30), name)
        if c is None:
            return Untrusted("study", "No study course matches that name.")
        full = courses.get(c["id"])
        rows = [x for m in full["modules"] for x in m["lessons"] if x["status"] == "ready"]
        words = [w for w in re.findall(r"\w+", lesson.lower()) if len(w) > 2]
        pick = next((x for x in rows if words and all(w in x["title"].lower() for w in words)), None)
        if pick is None:
            weak = courses.practice.weak_lessons(c["id"], 1) if courses.practice else []
            pick = next((x for x in rows if weak and x["id"] == weak[0]["lesson"]), None) or next((x for x in rows if not x["done"]), rows[0] if rows else None)
        if pick is None:
            return Untrusted("study", f"The course {c['title']} has no written lesson to quiz on yet.")
        made = await courses.practice.quiz_lesson(c["id"], pick["id"], 3)
        link = f"/study/{c['id']}/quiz?lesson={pick['id']}"
        return Untrusted("study", f"Quiz on lesson {pick['title']!r} of {c['title']}: {made} new question(s) added. Open it at {link}" if made else f"No new questions could be made for {pick['title']!r}. Open the quiz at {link}")

    def study_due():
        cards = courses.practice.due(None, 200) if courses.practice else []
        by: dict[str, int] = {}
        for c in cards:
            by[c["course"]] = by.get(c["course"], 0) + 1
        titles = {c["id"]: c["title"] for c in courses.list(100)}
        return {"due": len(cards), "courses": [{"course": titles.get(k, k), "due": v, "link": f"/study/{k}/cards"} for k, v in by.items()]}

    tools = [
        Tool("study_course", "Research a subject and write a full study course (lessons with diagrams, code samples, quiz and flashcards) the user reads on the Study page. "
             "Runs in the background and returns a course id.", StudyArgs, Risk.WRITE_LOCAL, study_course, tags=("network",),
             preview_fn=lambda a: f"Study course: {str(a.get('request'))[:80]} (web research and many model calls)"),
        Tool("study_open", "Find one of the user's study courses and say how far they are and what to read next.", OpenArgs, Risk.READ, study_open, untrusted_output=True),
        Tool("study_quiz_me", "Make a short quiz for one lesson of the user's study course (the weakest or next one unless named) and say where to take it.", QuizArgs, Risk.WRITE_LOCAL,
             study_quiz_me, untrusted_output=True, preview_fn=lambda a: f"Quiz questions for {str(a.get('name') or 'the latest course')[:60]} (one model call)"),
        Tool("study_due", "How many study flashcards are due for review today, by course.", NoArgs, Risk.READ, study_due),
    ]
    names = []
    for t in tools:
        registered = reg.register(t, replace=True, probe=probe if t.name == "study_course" else None,
                                  degraded_reason="web search is not installed, so a course cannot be researched" if t.name == "study_course" else "")
        if registered is not None:
            names.append(registered.name)
    return names


WEB_PAGE_CHARS = 20000   # PR-03/PR-05: docs pages put 3-5k chars of navigation before the content


def _web():
    from ..tools import fetch_page, multi_search  # noqa: PLC0415 - the web stack loads only when a course is built

    async def search(queries):
        r = await multi_search(queries, n=6)
        return [{"url": it["url"], "title": it.get("title", ""), "body": it.get("snippet", "")} for it in r.value] if r.ok else []

    async def fetch(url):
        r = await fetch_page(url, max_chars=WEB_PAGE_CHARS, timeout=15)
        return r.value["text"] if r.ok else ""
    return search, fetch


_OG = re.compile(r"""<meta[^>]+(?:property|name)=["'](?:og:image|twitter:image)["'][^>]*content=["']([^"']+)["']|<meta[^>]+content=["']([^"']+)["'][^>]+(?:property|name)=["'](?:og:image|twitter:image)["']""", re.I)


def _page_image():
    """The picture a source page names for itself (og:image), fetched with the same safe client as every page read: http/https only, size and type checked later."""
    from urllib.parse import urljoin  # noqa: PLC0415

    from .. import net  # noqa: PLC0415
    from ..tools import _safe_url_async  # noqa: PLC0415

    async def get(page_url):
        client = net.client()
        r = await client.get(page_url, timeout=12, follow_redirects=True)
        m = _OG.search(r.text[:200_000])
        img = urljoin(page_url, (m.group(1) or m.group(2)) if m else "")
        if not m or not img.startswith(("http://", "https://")):
            return None
        await _safe_url_async(img)
        pic = await client.get(img, timeout=15, follow_redirects=True)
        return pic.content if pic.status_code == 200 and len(pic.content) <= 3_000_000 else None
    return get


def _runner(svc):
    computer = getattr(svc, "computer", None)
    if computer is None:
        return None

    async def run(lang, code):
        argv = ["python", "-c", code] if lang == "python" else ["node", "-e", code]
        res = await computer.run(argv, timeout=15)
        return {"ok": bool(res.get("ok")), "stdout": res.get("stdout", ""), "stderr": res.get("stderr", "")}
    return run


def _imager(svc):
    """Real pictures only when an image backend passed its probe (the registry lists the tool); the placeholder generator is never used."""
    reg = getattr(getattr(svc, "hands", None), "registry", None)
    tool = None if reg is None else next((t for t in reg.list() if t.name == "image_generate"), None)
    if tool is None:
        return None

    async def make(prompt):
        res = tool.handler(prompt)
        path = res.get("path") if isinstance(res, dict) else None
        return await aio.run_blocking(_read_file, path) if path else None
    return make


def _read_file(path: str) -> bytes | None:
    p = Path(path)
    return p.read_bytes() if p.is_file() else None


def build_study(svc) -> StudyCourses:
    """Composition for `services._COMPONENTS_POST`: the course service on the shared model gateway, its stages and its tools."""
    search, fetch = _web()
    courses = StudyCourses(svc.st, svc.llm, search, fetch, bus=getattr(svc, "bus", None), audit=getattr(svc, "audit", None))
    courses.assets = Assets(courses.llm, courses.ss, runner=_runner(svc), imager=_imager(svc), page_image=_page_image(), root=state_dir(svc.cfg.home) / "data" / "study")
    courses.practice = Practice(courses.llm, courses.ss)
    courses.tutor = Tutor(courses.llm, courses.ss, courses.practice, courses)
    if getattr(svc, "hands", None) is not None:
        register_study_tools(svc.hands.registry, courses, probe=lambda: importlib.util.find_spec("ddgs") is not None)
    return courses
