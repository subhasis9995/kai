"""Blog writing tools and slash command integration (BW-5 / PBW-07, PBW-14)."""
from __future__ import annotations

import datetime
import logging
import re

from pydantic import BaseModel, Field

from .. import aio
from ..paths import state_dir
from ..tools_registry import Risk, Tool, ToolRegistry
from ..turnctx import current_session
from ..usage import job_meta
from ..xcall import xcall
from .service import BlogWriterService

log = logging.getLogger("kai.blog.tools")


class BlogArgs(BaseModel):
    topic: str = Field(..., description="The subject or topic for the technical blog post")
    stack: str = Field("", description="Technologies, programming languages or frameworks involved")
    audience: str = Field("", description="Target audience: engineers, architects, or tech_leads (blank = infer)")
    blog_type: str = Field("", description="Format: tutorial, deep_dive, architecture, postmortem, or benchmark (blank = infer)")


async def run_blog_command(service: BlogWriterService, text: str, session: str | None = None) -> tuple[str, dict]:
    """Slash command handler for `/blog <topic>`."""
    topic = text.strip()
    if not topic:
        return (
            "Usage: /blog <topic>, e.g. /blog Kafka cooperative rebalancing. I research it, design architecture diagrams with image prompts, write code, and deliver the draft.",
            {},
        )
    try:
        bid = await service.start(topic, session=session or "")
        post = service.store.get_post(bid)
        meta = {"blog_post": bid, "status": post["status"], "work": {"source": "blog", "id": bid}}
        reply = (
            f"🚀 Started technical blog on **{post['topic']}** (job id: `{bid}`).\n\n"
            f"**Pipeline:** Research ➔ Architecture & Image Prompts ➔ Verified Code ➔ Full Draft ➔ Editorial Review.\n"
            f"I will deliver the complete article right here as soon as editing finishes!"
        )
        return reply, meta
    except Exception as e:
        log.warning(f"blog start failed: {e}", exc_info=True)
        return f"I could not start the blog post: {e}", {}


_RESUME = re.compile(r"^(?:please\s+)?(?:resume|retry|continue|restart|try again)(?:\s+(?:it|that|this|again|the|my|blog|post|writing|article))*\s*[.!]*$", re.IGNORECASE)


def is_resume_request(text: str) -> bool:
    """A short "resume / retry / try again" message (PBW-14); only meaningful when this chat has a stopped post."""
    return bool(_RESUME.match((text or "").strip()))


def stopped_post_for(service: BlogWriterService, session: str | None) -> dict | None:
    """The newest blog post of this chat, when it is stopped (failed or interrupted) and so can be resumed."""
    if not session:
        return None
    mine = [p for p in service.list(30) if p["session"] == session]
    return mine[0] if mine and mine[0]["status"] in ("failed", "interrupted") else None


_REVISE_VERB = r"(?:make|rewrite|shorten|lengthen|expand|add|remove|cut|redo|change|fix|tighten|simplify|trim|polish|update|rework)"
_REVISE_NOUN = r"\bthe (?:blog|post|article|draft|intro|introduction|conclusion|summary|code(?: samples?)?|section|diagram|title|tone)\b"
_REVISE_PRONOUN = r"\b(?:it|this|that)\b"
_REVISE_MANNER = r"\b(?:\w+er|more \w+|less \w+|concise|brief|formal|casual|technical|detailed|beginner\w*)"
_REVISE_NOT = re.compile(r"\b(?:todo|to-do|task|remind|reminder|note|calendar|event|meeting|email|mail)\b", re.IGNORECASE)
REVISE_WINDOW = datetime.timedelta(hours=2)


def is_revise_request(text: str) -> bool:
    """A short change request about the post just delivered ("make it shorter", "rewrite the introduction"); only meaningful in a chat with a fresh ready post."""
    t = (text or "").strip()
    if not t or len(t.split()) > 25 or _REVISE_NOT.search(t):
        return False
    if not re.match(rf"^(?:please\s+)?{_REVISE_VERB}\b", t, re.IGNORECASE):
        return False
    if re.search(_REVISE_NOUN, t, re.IGNORECASE):
        return True
    return bool(re.search(_REVISE_PRONOUN, t, re.IGNORECASE) and re.search(_REVISE_MANNER, t, re.IGNORECASE))     # "make it rain" is not about the post


def revise_target(service: BlogWriterService, session: str | None) -> dict | None:
    """The newest blog post of this chat, when it is ready and was finished in the last two hours."""
    if not session:
        return None
    mine = [p for p in service.list(30) if p["session"] == session]
    if not mine or mine[0]["status"] != "ready":
        return None
    try:
        age = datetime.datetime.now(datetime.UTC) - datetime.datetime.fromisoformat(mine[0]["updated_at"])
    except ValueError:
        return None
    return mine[0] if age <= REVISE_WINDOW else None


async def revise_reply(service: BlogWriterService, bid: str, instruction: str) -> tuple[str, dict]:
    post = await service.revise(bid, instruction)
    reply = f"Applying your change to **{post['title'] or post['topic']}** (job id: `{bid}`). I will post the updated article here when it is done; the old version stays until then."
    return reply, {"blog_post": bid, "status": post["status"], "work": {"source": "blog", "id": bid}}


async def resume_reply(service: BlogWriterService, bid: str) -> tuple[str, dict]:
    post = await service.resume(bid)
    reply = (
        f"Resuming the technical blog on **{post['topic']}** (job id: `{bid}`). "
        f"Finished stages are kept, so it continues where it stopped. Watch it on the work board or at /blog/{bid}."
    )
    return reply, {"blog_post": bid, "status": post["status"], "work": {"source": "blog", "id": bid}}


async def on_blog_started(chat, row: dict) -> None:
    """A post started by a tool call inside a chat: put the same progress card in that chat that `/blog` shows. Never raises."""
    sid = row.get("session")
    if not sid:
        return
    try:
        await chat._final(sid, "text", f"🚀 Started technical blog on **{row['topic']}** (job id: `{row['id']}`). I will post the article here when it is ready.",  # noqa: SLF001
                          meta={"agent": "blog", "blog_post": row["id"], "work": {"source": "blog", "id": row["id"]}})
    except Exception:  # noqa: BLE001
        log.warning("posting the blog start card failed", exc_info=True)


async def on_blog_finished(chat, row: dict) -> None:
    """Post the finished (or failed) blog post into the chat that asked for it, mark it unread, notify once. Never raises."""
    sid = row.get("session")
    if not sid:
        return
    try:
        if row["status"] == "ready" and row.get("error"):
            body = f"{row['error']} The previous version of the post is unchanged."
        elif row["status"] == "ready":
            final_md = row.get("final_markdown", "").strip()
            title = row.get("title") or f"Technical Blog: {row.get('topic')}"
            header = f"# {title}"
            body_content = final_md if final_md.startswith("# ") else f"{header}\n\n{final_md}"
            body = f"{body_content}\n\n---\n📁 *Saved to workspace:* `workspace/blogs/{row.get('slug', '')}/README.md`"
        else:
            body = f"I could not finish writing the technical blog on {row.get('topic', 'the topic')}: {row.get('error') or row.get('status')}"
        await chat._final(sid, "text", body, meta={"agent": "blog", "blog_post": row["id"], "status": row["status"], **await job_meta(getattr(chat, "ledger", None), row["id"])})  # noqa: SLF001
        await chat.st.a.set_session_unread(sid, True)
        bus = getattr(chat, "event_bus", None)
        if bus is not None:
            bus.publish(
                "notification",
                {
                    "title": "Blog post " + ("ready" if row["status"] == "ready" else "failed"),
                    "body": row.get("title") or row.get("topic", "blog"),
                    "kind": "info",
                },
            )
            bus.publish("chat_turn_done", {"session_id": sid})
    except Exception:  # noqa: BLE001
        log.warning("posting the blog post to chat failed", exc_info=True)


def register_blog_tools(registry: ToolRegistry, service: BlogWriterService) -> list[str]:
    """Registers `blog_write` into the ToolRegistry."""

    @aio.dual
    async def blog_write(topic: str, stack: str = "", audience: str = "", blog_type: str = ""):
        sid = current_session.get() or ""
        bid = await service.start(topic, session=sid, stack=stack, audience=audience, blog_type=blog_type)
        if sid and service.on_start is not None:
            await xcall(service.on_start, service.store.get_post(bid))        # the chat gets the progress card
        return f"Started writing technical blog on '{topic}' (job id: {bid}). Track it on the work board or at /blog/{bid}; the finished article is posted in its chat."

    tool = Tool(
        name="blog_write",
        description="Researches and authors a publication-grade technical blog post with visual layout prompts and code examples.",
        params=BlogArgs,
        risk=Risk.WRITE_LOCAL,
        handler=blog_write,
    )
    registry.register(tool, replace=True)
    return ["blog_write"]


def build_blog(svc) -> BlogWriterService:
    web_search = None
    if getattr(svc, "hands", None) is not None:
        reg = svc.hands.registry
        t = reg.get("web_search")
        if t is not None:
            web_search = t.handler

    async def web_fetch(url: str) -> str:
        from ..tools import fetch_page  # noqa: PLC0415 - the web stack loads only when a post reads a saved link

        r = await fetch_page(url, max_chars=6000, timeout=12)
        return r.value["text"] if r.ok else ""

    blog_svc = BlogWriterService(svc.st, llm=svc.llm, bus=getattr(svc, "bus", None), workspace_root=state_dir(svc.cfg.home) / "workspace", web_search_fn=web_search, make_session=svc.st.create_session, web_fetch_fn=web_fetch)
    if getattr(svc, "hands", None) is not None:
        register_blog_tools(svc.hands.registry, blog_svc)
    return blog_svc
