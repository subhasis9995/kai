"""Send any finished item into a chat as grounded context (PR-02).

A research report, a study course, a blog post or a note becomes (1) an attachment of the chat, so the normal
"answer from the attached files" path grounds every follow-up in it, and (2) a seed message that says what was added.
Each feature registers a `ShareSource(kind, load)`; `load(ref)` returns {"title", "summary", "markdown"} or raises
NotFound. The text is the user's own generated content but may quote web pages, so it stays untrusted data in prompts
(Attachments.context already marks it so)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from fastapi import APIRouter
from pydantic import BaseModel, Field

from . import aio
from .errors import NotFound, Validation

LABEL = {"research": "Research", "study": "Study course", "blog": "Blog post", "note": "Note", "document": "Document"}


@dataclass
class ShareSource:
    kind: str
    load: Callable[[str], dict]


def _clean_name(kind: str, title: str) -> str:
    base = " ".join(str(title or kind).split())[:90] or kind
    return f"{LABEL.get(kind, kind.title())} - {base}.md"


def share_to_chat(store, attachments, source: ShareSource, ref: str, session: str = "") -> dict:
    item = source.load(ref)   # NotFound propagates
    text = (item.get("markdown") or "").strip()
    if not text:
        raise Validation(f"This {LABEL.get(source.kind, source.kind).lower()} has no text yet.", "Wait until it has finished.")
    title = " ".join(str(item.get("title") or ref).split())[:80]
    sid = session or ""
    if sid and store.get_session(sid) is None:
        raise NotFound("That chat does not exist any more.")
    if not sid:
        sid = store.create_session(title=title[:60] or "Shared item")
    att = attachments.add_text(sid, _clean_name(source.kind, title), text)
    label = LABEL.get(source.kind, source.kind.title())
    summary = (item.get("summary") or "").strip()
    body = (f"Added the {label.lower()} **{title}** to this chat. Ask me anything about it and I will answer from its text, "
            "saying when it does not cover your question." + (f"\n\n{summary[:1200]}" if summary else ""))
    store.add_chat(sid, "assistant", "text", body, client_id=f"share-{source.kind}-{ref}-{att['id']}",
                   meta={"shared": {"kind": source.kind, "ref": ref, "attachment": att["id"], "title": title}})
    return {"session_id": sid, "attachment": att["id"], "duplicate": bool(att.get("duplicate"))}


class ShareIn(BaseModel):
    kind: str = Field(..., max_length=20)
    ref: str = Field(..., min_length=1, max_length=80)
    session: str = Field("", max_length=40)


def make_share_api(store, attachments, sources: list[ShareSource]) -> APIRouter:
    by_kind = {s.kind: s for s in sources}
    r = APIRouter(prefix="/api/chat/share")

    @r.get("/kinds")
    async def kinds():
        return {"kinds": sorted(by_kind)}

    @r.post("")
    async def share(body: ShareIn):
        src = by_kind.get(body.kind)
        if src is None:
            raise Validation(f"Cannot add a '{body.kind}' to chat.", f"Use one of: {', '.join(sorted(by_kind))}.")
        return await aio.run_blocking(share_to_chat, store, attachments, src, body.ref, body.session)

    return r


# ---- loaders for the built-in features -------------------------------------------------------------------------------

def research_source(svc) -> ShareSource:
    def load(rid: str) -> dict:
        row = svc.get(rid)
        report = row.get("report") or {}
        summary = ""
        if isinstance(report, dict) and isinstance(report.get("summary"), list):
            from .research.engine import block_markdown  # noqa: PLC0415 - research loads only when a report is shared
            parts = []
            for b in report["summary"]:
                try:
                    parts.append(block_markdown(b) if isinstance(b, dict) else str(b))
                except (KeyError, TypeError):
                    continue
            summary = "\n\n".join(p for p in parts if p)
        return {"title": row.get("title") or row.get("topic"), "summary": summary or "", "markdown": row.get("markdown") or ""}
    return ShareSource("research", load)


def study_source(svc) -> ShareSource:
    from .study.export import to_markdown  # noqa: PLC0415 - study loads only when a course is shared

    def load(cid: str) -> dict:
        c = svc.ss.get_course(cid)
        md = to_markdown(c, svc.ss.list_modules(cid), svc.ss.list_lessons(cid), svc.ss.list_sources(cid))
        return {"title": c.get("title") or c.get("subject"), "summary": c.get("summary") or "", "markdown": md}
    return ShareSource("study", load)


def blog_source(svc) -> ShareSource:
    def load(bid: str) -> dict:
        p = svc.get(bid)
        return {"title": p.get("title") or p.get("topic"), "summary": "", "markdown": p.get("final_markdown") or p.get("draft_markdown") or ""}
    return ShareSource("blog", load)


def note_source(notes) -> ShareSource:
    def load(nid: str) -> dict:
        n = notes.get_note(nid)
        urls = "\n".join(f"- {u}" for u in (n.get("urls") or []))
        md = f"# {n.get('title')}\n\n{n.get('body') or ''}" + (f"\n\nLinks:\n{urls}" if urls else "")
        return {"title": n.get("title"), "summary": "", "markdown": md if (n.get("body") or urls or n.get("title")) else ""}
    return ShareSource("note", load)
