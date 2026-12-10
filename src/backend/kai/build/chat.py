"""Chat side of the build job (SPEC-build BD-1, BD-5, BD-T3 / PBD-06): `/build <idea>`, `/task` for app-sized work, control words
for the build this chat owns (go, changes: ..., pause, stop, resume, status), and the cards posted at gates and when it stops."""
from __future__ import annotations

import logging
import re

from ..errors import AppError
from ..research.tools import control_intent
from ..usage import job_meta
from .store import ACTIVE, STOPPED, WAITING

log = logging.getLogger("kai.build.chat")

# "/task make me a todo web app" is app-sized work; "/task rename these files" stays on the old task path
APP_WORDS = re.compile(r"\b(?:app|apps|application|applications|website|web ?site|web ?app|dashboard|platform|saas|game|games|api|cli|bot|product|startup|mvp|prototype)\b", re.I)
IDEA_LEAD = re.compile(r"^\s*(?:i have an idea|i want to build|i want to develop|i'd like to build|help me (?:build|develop|create)|let'?s build)\b", re.I)
_CHANGES = re.compile(r"^\s*(?:please\s+)?(?:request\s+)?(?:changes?|revise|redo|rework)\s*[:\-]\s*(.+)$", re.I | re.S)


def looks_like_app(text: str) -> bool:
    t = (text or "").strip()
    return len(t.split()) >= 3 and bool(APP_WORDS.search(t) or IDEA_LEAD.search(t))


def _meta(jid: str, status: str) -> dict:
    return {"agent": "build", "build_job": jid, "status": status, "link": f"/build/{jid}", "work": {"source": "build", "id": jid}}


async def run_build_command(service, text: str, session: str | None = None) -> tuple[str, dict]:
    """`/build <idea>`, the brain's pick of `build_app`, and `/task` for app-sized work."""
    idea = (text or "").strip()
    if not idea:
        return ("Usage: /build <idea>, e.g. /build a todo web app with login. I write the brief, PRD and architecture, split the work into stories, "
                "build them one by one, and stop for your approval at each gate. Track it on the Build page."), {}
    try:
        jid = await service.start(idea, service.default_workspace(idea), session=session or "")
        j = service.get(jid)
    except AppError as e:
        return f"I could not start the build: {e.message}{(' ' + e.hint) if e.hint else ''}", {}
    except Exception as e:  # noqa: BLE001
        log.warning("build start failed: %s", e, exc_info=True)
        return f"I could not start the build: {e}", {}
    gates = service.gates()
    gate_note = f" I will stop for your approval after: {', '.join(gates)}." if gates else " Approval gates are off, so it will run straight through."
    reply = (f"🛠️ Started building **{j['title']}** (job `{jid}`) in `{j['workspace']}`.{gate_note}\n\n"
             f"Follow it on the Build page: /build/{jid}. Say **pause**, **stop** or **status** any time.")
    return reply, _meta(jid, j["status"])


# ---- control words -----------------------------------------------------------------------------------------------------------
def latest_for(service, session: str | None) -> dict | None:
    if not session:
        return None
    mine = [j for j in service.list(30) if j["session"] == session]
    return mine[0] if mine else None


def control_target(service, session: str | None, text: str) -> tuple[dict, str, str] | None:
    """(job, intent, extra) when `text` controls this chat's newest build, else None. `extra` is the comment of `changes: ...`."""
    j = latest_for(service, session)
    if j is None:
        return None
    s = j["status"]
    if s == "awaiting_approval" and (m := _CHANGES.match(text or "")):
        return j, "changes", m.group(1).strip()
    intent = control_intent(text)
    if intent is None:
        return None
    ok = {
        "pause": s in ACTIVE,
        "stop": s in (*ACTIVE, *WAITING),
        "resume": s in STOPPED and s != "awaiting_approval",
        "approve": s == "awaiting_approval",
        "status": s != "cancelled",
    }[intent]
    return (j, intent, "") if ok else None


async def control_reply(service, j: dict, intent: str, extra: str = "") -> tuple[str, dict]:
    jid, name = j["id"], f"**{j['title']}**"
    try:
        if intent == "pause":
            row = await service.pause(jid)
            return f"Pausing the build of {name} after the step it is on. Say **resume** to continue.", _meta(jid, row["status"])
        if intent == "stop":
            row = await service.cancel(jid)
            return f"Stopped the build of {name}. The files and documents stay in the project folder.", _meta(jid, row["status"])
        if intent == "approve":
            gate = j["flags"].get("gate", "")
            row = await service.approve(jid)
            return f"Approved{f' the {gate}' if gate else ''}. Continuing the build of {name}.", _meta(jid, row["status"])
        if intent == "changes":
            row = await service.request_changes(jid, extra)
            return f"Got it. I am revising the {j['phase']} with your comment, then I will ask again.", _meta(jid, row["status"])
        if intent == "resume":
            row = await service.resume(jid)
            return f"Continuing the build of {name} from where it stopped.", _meta(jid, row["status"])
    except AppError as e:
        return f"{e.message}{(' ' + e.hint) if e.hint else ''}", _meta(jid, j["status"])
    try:
        b = await service.board_of(jid)
        stories = f" {b['done'] + len([c for col in b['columns'] if col['id'] == 'review' for c in col['cards']])}/{b['total']} stories built." if b["total"] else ""
    except Exception:  # noqa: BLE001 - BMAD may not be set up yet
        stories = ""
    return (f"The build of {name} is {j['status'].replace('_', ' ')} ({j['phase']}: {j['step'] or 'waiting'}).{stories} ${j['cost']:.2f} spent. "
            f"Details: /build/{jid}"), _meta(jid, j["status"])


# ---- chat cards ----------------------------------------------------------------------------------------------------------------
async def on_build_started(chat, row: dict) -> None:
    sid = row.get("session")
    if not sid:
        return
    try:
        await chat._final(sid, "text", f"🛠️ Started building **{row['title']}** (job `{row['id']}`). Follow it at /build/{row['id']}.",  # noqa: SLF001
                          meta={**_meta(row["id"], row["status"]), **await job_meta(getattr(chat, "ledger", None), row["id"])})
    except Exception:  # noqa: BLE001
        log.warning("posting the build start card failed", exc_info=True)


GATE_TEXT = {"prd": "the PRD", "architecture": "the architecture", "stories": "the story breakdown", "epic": "the finished stories"}


def finished_text(row: dict) -> str:
    link, title, status = f"/build/{row['id']}", row["title"], row["status"]
    if status == "awaiting_approval":
        what = GATE_TEXT.get(row["flags"].get("gate", ""), "this step")
        return (f"**{title}**: {what} is ready for your review. Read it at {link}. Say **go** to approve, or **changes: what to change** to have it revised "
                f"({row['flags'].get('counters', {}).get('rev:' + row['phase'], 0)} of 3 revisions used).")
    if status == "done":
        s = row["flags"].get("summary") or {}
        return (f"**{title}** is built: {s.get('done', 0)} of {s.get('stories', 0)} stories done, ${row['cost']:.2f} spent. Everything is in `{row['workspace']}`"
                f"{' on branch `' + s['branch'] + '`' if s.get('branch') else ''}. Nothing was pushed. The hand-over (how to run it) is in the Documents tab: {link}")
    return f"The build of **{title}** stopped: {row.get('error') or status}. Fix what it names, then say **resume**. Details: {link}"


async def on_build_finished(chat, row: dict) -> None:
    """Post the gate to approve, the result, or the reason it stopped into the chat that asked. Never raises."""
    sid = row.get("session")
    if not sid:
        return
    try:
        await chat._final(sid, "text", finished_text(row), meta={**_meta(row["id"], row["status"]), **await job_meta(getattr(chat, "ledger", None), row["id"])})  # noqa: SLF001
        await chat.st.a.set_session_unread(sid, True)
        bus = getattr(chat, "event_bus", None)
        if bus is not None:
            label = {"done": "built", "awaiting_approval": "needs your approval"}.get(row["status"], "stopped")
            bus.publish("notification", {"title": f"Build {label}", "body": row["title"], "kind": "info"})
            bus.publish("chat_turn_done", {"session_id": sid})
    except Exception:  # noqa: BLE001
        log.warning("posting the build result to chat failed", exc_info=True)
