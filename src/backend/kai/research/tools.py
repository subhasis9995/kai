"""Deep research tool, `/research` command and chat intents (R-5, R-6 / PR-09).

A research job belongs to the chat that asked for it: the chat shows its progress card (work board), a plan to approve for deep runs,
and the finished summary. In that chat short messages control the job (pause, stop, resume, go, status) and later questions are
answered from its evidence (ask) or grow it (deepen)."""
from __future__ import annotations

import datetime
import logging
import re

from pydantic import BaseModel, Field

from .. import aio
from ..tools_registry import Risk, Tool, ToolRegistry
from ..turnctx import current_session
from ..usage import job_meta
from ..xcall import xcall
from . import engine as E
from .service import COVERED_AT, ResearchService

log = logging.getLogger("kai.research.tools")
WINDOW = datetime.timedelta(hours=48)       # a finished report is the subject of follow-up questions for two days


class ResearchArgs(BaseModel):
    topic: str = Field(..., description="The subject to research in depth")
    lens: str = Field("", description="market (competitors, pricing), academic (literature review) or explainer (everything about it); blank = infer")
    depth: str = Field("", description="quick, standard or deep; blank = infer")


def _meta(rid: str, status: str) -> dict:
    return {"agent": "research", "research_report": rid, "status": status, "work": {"source": "research", "id": rid}}


async def run_research_command(service: ResearchService, text: str, session: str | None = None, lens: str = "", depth: str = "") -> tuple[str, dict]:
    """`/research <topic>` and the brain's strong match."""
    topic = (text or "").strip()
    if not topic:
        return ("Usage: /research <topic>, e.g. /research the EV battery market in India. I plan the questions, read the web for each, "
                "write a cited report with tables and charts, and post it here. Say pause, resume or stop at any time."), {}
    try:
        rid = await service.start(topic, session=session or "", lens=lens, depth=depth)
        r = service.get(rid)
    except Exception as e:  # noqa: BLE001
        log.warning("research start failed: %s", e, exc_info=True)
        return f"I could not start the research: {getattr(e, 'message', None) or e}", {}
    gate = " For a deep run I will show you the plan first and wait for your go." if depth == "deep" or r["depth"] == "deep" else ""
    reply = (f"🔎 Started {r['depth']} research on **{r['topic']}** ({r['lens']} lens, job id `{rid}`).{gate}\n\n"
             "I plan the questions, read sources for each, write every section from the evidence, and post the report here. "
             "You can say **pause**, **resume**, **stop** or **status** any time, and ask follow-up questions when it is done.")
    return reply, _meta(rid, r["status"])


# ---- chat intents -----------------------------------------------------------------------------------------------------------
_TAIL = r"(?:\s+(?:it|that|this|the|my|research|report|job|please|now|for now))*\s*[.!]*"
_CONTROL = {
    "pause": re.compile(rf"^(?:please\s+)?(?:pause|hold on|hold|wait|freeze){_TAIL}$", re.I),
    "stop": re.compile(rf"^(?:please\s+)?(?:stop|cancel|abort|kill|quit|drop){_TAIL}$", re.I),
    "resume": re.compile(rf"^(?:please\s+)?(?:resume|continue|carry on|keep going|go on|unpause|restart|retry|try again){_TAIL}$", re.I),
    "approve": re.compile(rf"^(?:ok(?:ay)?[, ]*|yes[, ]*|yep[, ]*)?(?:go|go ahead|approve|approved|start|begin|proceed|do it|looks good|go with the plan|run it){_TAIL}$", re.I),
    "status": re.compile(rf"^(?:what(?:'s| is) the |how(?:'s| is) the )?(?:status|progress|how far|how is it going|how's it going|update|where are we){_TAIL}\??$", re.I),
}
_DEEPEN = re.compile(r"\b(?:go deeper|dig deeper|dive deeper|deeper on|add (?:a )?section|add (?:more )?(?:detail|depth)|also research|research more|more (?:detail|depth|research) (?:on|about)|"
                     r"expand (?:on|the)|look (?:further )?into|cover (?:also|more)|include (?:a )?(?:section|more)|compare (?:it )?(?:with|to|against))\b", re.I)
_QUESTION = re.compile(r"^(?:what|who|whom|whose|when|where|why|how|which|is|are|was|were|do|does|did|can|could|should|would|will|tell me|explain|summari[sz]e)\b", re.I)


def control_intent(text: str) -> str | None:
    t = (text or "").strip()
    if not t or len(t.split()) > 6:
        return None
    return next((k for k, rx in _CONTROL.items() if rx.match(t)), None)


def latest_for(service: ResearchService, session: str | None) -> dict | None:
    """The newest report started in this chat, or None."""
    if not session:
        return None
    mine = [r for r in service.list(30) if r["session"] == session]
    return mine[0] if mine else None


def _fresh(r: dict) -> bool:
    try:
        return datetime.datetime.now(datetime.UTC) - datetime.datetime.fromisoformat(r["updated_at"]) <= WINDOW
    except ValueError:
        return False


def _topic_terms(r: dict) -> set[str]:
    return E._terms(" ".join([r["topic"], r.get("title", ""), *[s["title"] for s in r["outline"]]]))  # noqa: SLF001


def control_target(service: ResearchService, session: str | None, text: str) -> tuple[dict, str] | None:
    """(report, intent) when `text` is a control word that makes sense for this chat's newest report, else None."""
    intent = control_intent(text)
    r = latest_for(service, session)
    if intent is None or r is None:
        return None
    ok = {
        "pause": r["status"] in ("scoping", "planning", "researching", "synthesizing", "reviewing"),
        "stop": r["status"] in ("scoping", "planning", "researching", "synthesizing", "reviewing", "paused", "awaiting_plan"),
        "resume": r["status"] in ("paused", "failed", "interrupted", "awaiting_plan"),
        "approve": r["status"] == "awaiting_plan",
        "status": r["status"] not in ("cancelled",) and (r["status"] != "ready" or _fresh(r)),
    }[intent]
    return (r, intent) if ok else None


def follow_up_target(service: ResearchService, session: str | None, text: str) -> tuple[dict, str] | None:
    """(report, 'deepen' | 'ask') for a message about this chat's finished report, else None."""
    r = latest_for(service, session)
    t = (text or "").strip()
    if r is None or r["status"] != "ready" or not t or len(t.split()) > 60:
        return None
    if _DEEPEN.search(t) and len(t.split()) <= 40 and _fresh(r):
        return r, "deepen"
    if t.endswith("?") or _QUESTION.match(t):   # PCH-07: a question about this chat's report is about it however old the report is
        shared = _topic_terms(r) & E._terms(t)  # noqa: SLF001
        if shared or E.top_notes(service.store.notes(r["id"]), t)[1] >= COVERED_AT:
            return r, "ask"
    return None


async def control_reply(service: ResearchService, r: dict, intent: str) -> tuple[str, dict]:
    rid, name = r["id"], f"**{r['title'] or r['topic']}**"
    if intent == "pause":
        row = await service.pause(rid)
        return f"Pausing the research on {name} after the step it is on. Nothing is lost; say **resume** to continue.", _meta(rid, row["status"])
    if intent == "stop":
        row = await service.cancel(rid)
        return f"Stopped the research on {name}. What was found is kept in the report page, but this run will not continue.", _meta(rid, row["status"])
    if intent in ("resume", "approve"):
        row = await (service.approve(rid) if r["status"] == "awaiting_plan" else service.resume(rid))
        return f"{'Plan approved. ' if intent == 'approve' or r['status'] == 'awaiting_plan' else ''}Continuing the research on {name}; finished questions are kept.", _meta(rid, row["status"])
    done = sum(1 for u in r["units"] if u["status"] in ("done", "empty", "failed"))
    line = f"{r['status'].replace('_', ' ')}: {r['step']}" if r["step"] else r["status"]
    return f"Research on {name} is {line}. {done}/{len(r['units'])} questions answered, ${r['cost']:.2f} spent.", _meta(rid, r["status"])


async def follow_up_reply(service: ResearchService, r: dict, kind: str, text: str) -> tuple[str, dict]:
    rid = r["id"]
    if kind == "deepen":
        row = await service.deepen(rid, text)
        return (f"Adding that to the report on **{r['title'] or r['topic']}**: I research only the new questions and rewrite the sections they touch. "
                "The current version stays readable until the new one is ready."), _meta(rid, row["status"])
    out = await service.answer_question(rid, text)
    meta = {"agent": "research", "research_report": rid}
    if out["cites"]:
        by = {s["n"]: s for s in service.sources(rid)}
        meta["sources"] = [{"n": n, "title": by[n]["title"] or by[n]["url"], "url": by[n]["url"]} for n in out["cites"] if n in by][:8]
    return out["answer"], meta


# ---- chat cards -------------------------------------------------------------------------------------------------------------
async def on_research_started(chat, row: dict) -> None:
    """A report started by a tool call inside a chat: put the progress card in that chat. Never raises."""
    sid = row.get("session")
    if not sid:
        return
    try:
        await chat._final(sid, "text", f"🔎 Started {row['depth']} research on **{row['topic']}** (job id `{row['id']}`). I will post the report here when it is ready.",  # noqa: SLF001
                          meta={**_meta(row["id"], row["status"]), **await job_meta(getattr(chat, "ledger", None), row["id"])})
    except Exception:  # noqa: BLE001
        log.warning("posting the research start card failed", exc_info=True)


def _plan_text(row: dict) -> str:
    by = {u["id"]: u for u in row["units"]}
    lines = []
    for s in row["outline"]:
        lines.append(f"**{s['title']}**")
        lines += [f"- {by[x]['question']}" for x in s["units"] if x in by]
    return "\n".join(lines)


def _summary_text(row: dict) -> str:
    rep = row["report"]
    out = [E.block_markdown(b) for b in rep.get("summary", [])]
    if rep.get("limitations"):
        out.append("**Limits:** " + " ".join(rep["limitations"][:2]))
    return "\n\n".join(out)


async def on_research_finished(chat, row: dict) -> None:
    """Post the plan (deep runs), the finished report summary, or the reason it stopped into the chat that asked. Never raises."""
    sid = row.get("session")
    if not sid:
        return
    try:
        title = row.get("title") or row.get("topic")
        if row["status"] == "awaiting_plan":
            body = (f"Here is my research plan for **{title}**. Say **go** to start, or open the report page to remove or add questions first.\n\n{_plan_text(row)}")
        elif row["status"] == "ready" and row.get("error"):
            body = f"{row['error']} The previous version of the report is unchanged."
        elif row["status"] == "ready":
            n = len(row["report"].get("sources", []))
            body = (f"# {title}\n\n{_summary_text(row)}\n\n---\n{len(row['report'].get('sections', []))} sections from {n} sources, version {row['version']}. "
                    "Open the full report below for the tables, charts and every source. Ask me anything about it, or say \"go deeper on ...\".")
        else:
            body = f"The research on {row.get('topic', 'the topic')} stopped: {row.get('error') or row.get('status')}. Say **resume** to continue from where it stopped."
        await chat._final(sid, "text", body, meta={**_meta(row["id"], row["status"]), "agent": "research", **await job_meta(getattr(chat, "ledger", None), row["id"])})  # noqa: SLF001
        await chat.st.a.set_session_unread(sid, True)
        bus = getattr(chat, "event_bus", None)
        if bus is not None:
            label = {"ready": "ready", "awaiting_plan": "plan to approve"}.get(row["status"], "stopped")
            bus.publish("notification", {"title": f"Research {label}", "body": title, "kind": "info"})
            bus.publish("chat_turn_done", {"session_id": sid})
    except Exception:  # noqa: BLE001
        log.warning("posting the research result to chat failed", exc_info=True)


# ---- tool + composition -------------------------------------------------------------------------------------------------------
def register_research_tools(registry: ToolRegistry, service: ResearchService) -> list[str]:
    @aio.dual
    async def deep_research(topic: str, lens: str = "", depth: str = ""):
        sid = current_session.get() or ""
        rid = await service.start(topic, session=sid, lens=lens, depth=depth)
        if sid and service.on_start is not None:
            await xcall(service.on_start, service.get(rid))
        return f"Started deep research on '{topic}' (job id: {rid}). Track it on the work board or at /research/{rid}; the report is posted in its chat."

    registry.register(Tool(
        name="deep_research",
        description="Plans and runs a deep, cited research report on any topic (competitor/market analysis, PhD-style literature review, or everything about a subject).",
        params=ResearchArgs, risk=Risk.WRITE_LOCAL, handler=deep_research,
    ), replace=True)
    return ["deep_research"]


def build_research(svc) -> ResearchService:
    from ..study.tools import _web  # noqa: PLC0415 - the web stack loads only when research is built

    search, fetch = _web()
    service = ResearchService(svc.st, llm=svc.llm, bus=getattr(svc, "bus", None), search_fn=search, fetch_fn=fetch, make_session=svc.st.create_session)
    service.ledger = getattr(svc, "ledger", None)
    if getattr(svc, "hands", None) is not None:
        register_research_tools(svc.hands.registry, service)
    return service
