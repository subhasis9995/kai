"""Unified search facade (A-C/A-M): one box over cards, memory, chats and tasks, plus goals, notes, research reports, study
courses, blog posts and documents. The extra sources are read straight from their tables (same database), each guarded so
an install without that feature (no table yet) simply has no hits for it. Every extra hit has kind, id, title, snippet, open."""
import sqlite3

from fastapi import APIRouter

from . import aio


def _like(q):
    return "%" + q.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _snip(text, q, width=140):
    text = text or ""
    i = text.lower().find(q.lower())
    if i < 0:
        return text[:width]
    a = max(0, i - 40)
    return ("..." if a else "") + text[a:a + width]


# kind -> (sql with N `?` like-placeholders then a limit, how many like args, id->open route). The query selects id, title, body.
_E = "escape '\\'"
SOURCES = {
    "goals": ("select id, title, coalesce(description, '') body from goal where status!='archived' and "
              f"(lower(title) like ? {_E} or lower(coalesce(description,'')) like ? {_E}) order by updated_at desc limit ?",
              2, lambda i: "/goals"),
    "notes": ("select id, title, body from note where status!='archived' and "
              f"(lower(title) like ? {_E} or lower(body) like ? {_E}) order by pinned desc, updated_at desc limit ?",
              2, lambda i: "/notes"),
    "research": ("select id, coalesce(nullif(title,''), topic) title, markdown body from research_report where "
                 f"lower(title) like ? {_E} or lower(topic) like ? {_E} or lower(markdown) like ? {_E} order by updated_at desc limit ?",
                 3, lambda i: f"/research/{i}"),
    "study": ("select id, topic title, summary body from study_course where "
              f"lower(topic) like ? {_E} or lower(subject) like ? {_E} or lower(summary) like ? {_E} order by updated desc limit ?",
              3, lambda i: f"/study/{i}"),
    "blog": ("select id, coalesce(nullif(title,''), topic) title, coalesce(nullif(final_markdown,''), draft_markdown) body from blog_post where "
             f"lower(title) like ? {_E} or lower(topic) like ? {_E} or lower(final_markdown) like ? {_E} or lower(draft_markdown) like ? {_E} "
             "order by updated_at desc limit ?",
             4, lambda i: f"/blog/{i}"),
    "documents": ("select id, name title, text body from document where "
                  f"lower(name) like ? {_E} or lower(text) like ? {_E} order by created desc limit ?",
                  2, lambda i: "/documents"),
}
KIND = {"goals": "goal", "notes": "note", "research": "research", "study": "study", "blog": "blog", "documents": "document"}


def _extra(st, kind, q, like, limit) -> list[dict]:
    sql, n, route = SOURCES[kind]
    try:
        rows = st.conn.execute(sql, (*([like] * n), limit)).fetchall()
    except sqlite3.OperationalError:   # that feature is not installed / its table does not exist yet
        return []
    return [{"kind": KIND[kind], "id": r["id"], "title": str(r["title"] or "")[:160], "snippet": _snip(str(r["body"] or ""), q),
             "open": route(r["id"])} for r in rows]


def search_all(st, cards, memory, q, limit=8) -> dict:
    q = (q or "").strip()
    out = {"cards": [], "memories": [], "chats": [], "tasks": [], **{k: [] for k in SOURCES}, "results": [], "total": 0}
    if not q:
        return out
    like = _like(q)
    if cards is not None:
        out["cards"] = [{"id": c["id"], "day": c["day"], "kind": c["kind"], "title": c["title"], "snippet": _snip(c["body"], q)}
                        for c in cards.list(q=q, limit=limit)]
    if memory is not None:
        out["memories"] = [{"id": m["id"], "text": m["text"], "kind": m["kind"]} for m in memory.list(q=q, limit=limit)]
    rows = st.conn.execute(
        "select m.id, m.session, m.role, m.content, s.title from chat_message m join chat_session s on s.id=m.session "
        "where m.kind in ('text','search') and lower(m.content) like ? escape '\\' order by m.id desc limit ?", (like, limit)).fetchall()
    out["chats"] = [{"id": r["id"], "session": r["session"], "title": r["title"], "role": r["role"], "snippet": _snip(r["content"], q)}
                    for r in rows]
    trows = st.conn.execute(
        "select id, status, message from task where lower(message) like ? escape '\\' or lower(coalesce(result,'')) like ? escape '\\' "
        "order by id desc limit ?", (like, like, limit)).fetchall()
    out["tasks"] = [{"id": r["id"], "status": r["status"], "message": r["message"]} for r in trows]
    for kind in SOURCES:
        out[kind] = _extra(st, kind, q, like, limit)
        out["results"] += out[kind]
    out["total"] = sum(len(out[k]) for k in ("cards", "memories", "chats", "tasks")) + len(out["results"])
    return out


def make_search_api(st, cards, memory) -> APIRouter:
    r = APIRouter()

    @r.get("/api/search")
    async def api(q: str = "", limit: int = 8):
        return await aio.run_blocking(search_all, st, cards, memory, q, min(max(limit, 1), 30))   # sqlite reads

    return r
