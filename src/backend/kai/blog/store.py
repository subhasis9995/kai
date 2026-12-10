"""Blog post persistence and state transitions (BW-2 / PBW-02, PBW-11).

Same lifecycle as study courses: a restart marks unfinished posts `interrupted`, each finished stage is checkpointed in `stage_done`,
and a terminal post (`ready`, `cancelled`) can never be moved again, so a late stage of a cancelled run cannot revive it."""
from __future__ import annotations

import datetime
import json
import secrets
from typing import Any

from ..errors import Conflict, NotFound, Validation
from ..store import dbcall, ensure_column

SCHEMA = """
create table if not exists blog_post(
  id text primary key,
  session text not null default '',
  slug text not null,
  title text not null default '',
  topic text not null,
  blog_type text not null default 'deep_dive',
  stack text not null default '',
  audience text not null default 'engineers',
  status text not null default 'scoping',
  research_summary text not null default '',
  visual_prompts text not null default '{}',
  code_snippets text not null default '[]',
  draft_markdown text not null default '',
  final_markdown text not null default '',
  cost real not null default 0.0,
  error text not null default '',
  step text not null default '',
  stage_done text not null default '[]',
  flags text not null default '{}',
  created_at text not null,
  updated_at text not null
);
create index if not exists idx_blog_post_status on blog_post(status);
create index if not exists idx_blog_post_created on blog_post(created_at desc);
"""

STATUSES = {"scoping", "researching", "visuals", "coding", "writing", "editing", "ready", "failed", "cancelled", "interrupted"}

ACTIVE = ("scoping", "researching", "visuals", "coding", "writing", "editing")
STOPPED = ("failed", "cancelled", "interrupted")
TERMINAL = ("ready", "cancelled")

ORDER = {"scoping": 0, "researching": 1, "visuals": 2, "coding": 3, "writing": 4, "editing": 5, "ready": 6}


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


def _decode(row) -> dict[str, Any]:
    d = dict(row)
    d["visual_prompts"] = json.loads(d["visual_prompts"] or "{}")
    d["code_snippets"] = json.loads(d["code_snippets"] or "[]")
    d["stage_done"] = json.loads(d.get("stage_done") or "[]")
    d["flags"] = json.loads(d.get("flags") or "{}")
    return d


class BlogStore:
    def __init__(self, store):
        self.st = store
        with self.st.conn:
            self.st.conn.executescript(SCHEMA)
            for col, decl in (("step", "text not null default ''"), ("stage_done", "text not null default '[]'"), ("flags", "text not null default '{}'")):
                ensure_column(self.st.conn, "blog_post", col, decl)

    @dbcall
    def create_post(self, topic: str, slug: str, blog_type: str = "deep_dive", stack: str = "", audience: str = "engineers", session: str = "") -> str:
        bid = f"blog_{secrets.token_hex(6)}"
        now = _now()
        with self.st.conn:
            self.st.conn.execute(
                """insert into blog_post(
                    id, session, slug, title, topic, blog_type, stack, audience,
                    status, research_summary, visual_prompts, code_snippets,
                    draft_markdown, final_markdown, cost, error, created_at, updated_at
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (bid, session, slug, "", topic, blog_type, stack, audience, "scoping", "", "{}", "[]", "", "", 0.0, "", now, now),
            )
        return bid

    @dbcall
    def get_post(self, bid: str) -> dict[str, Any]:
        row = self.st.conn.execute("select * from blog_post where id=?", (bid,)).fetchone()
        if not row:
            raise NotFound(f"blog post {bid} not found")
        return _decode(row)

    @dbcall
    def update_post(self, bid: str, **fields) -> None:
        row = self.st.conn.execute("select id from blog_post where id=?", (bid,)).fetchone()
        if not row:
            raise NotFound(f"blog post {bid} not found")
        now = _now()
        fields["updated_at"] = now
        if "visual_prompts" in fields and isinstance(fields["visual_prompts"], (dict, list)):
            fields["visual_prompts"] = json.dumps(fields["visual_prompts"])
        for k in ("code_snippets", "stage_done", "flags"):
            if k in fields and isinstance(fields[k], (dict, list)):
                fields[k] = json.dumps(fields[k])
        sets = ", ".join(f"{k}=?" for k in fields)
        vals = list(fields.values()) + [bid]
        with self.st.conn:
            self.st.conn.execute(f"update blog_post set {sets} where id=?", vals)

    @dbcall
    def move(self, bid: str, new_status: str, error: str = "") -> None:
        if new_status not in STATUSES:
            raise Validation(f"unknown status: {new_status}")
        curr = self.get_post(bid)
        old_status = curr["status"]
        if old_status in TERMINAL and new_status != old_status:
            raise Conflict(f"post is {old_status}; it cannot move to {new_status}")
        if old_status in ORDER and new_status in ORDER:
            if ORDER[new_status] < ORDER[old_status] and old_status not in ("cancelled", "failed", "interrupted"):
                raise Conflict(f"cannot move backwards from {old_status} to {new_status}")
        self.update_post(bid, status=new_status, error=error or curr.get("error", ""))

    @dbcall
    def list_posts(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.st.conn.execute("select * from blog_post order by created_at desc limit ?", (limit,)).fetchall()
        return [_decode(r) for r in rows]

    @dbcall
    def mark_stage_done(self, bid: str, stage: str) -> None:
        done = self.get_post(bid)["stage_done"]
        if stage not in done:
            self.update_post(bid, stage_done=[*done, stage])

    @dbcall
    def set_step(self, bid: str, step: str) -> None:
        self.update_post(bid, step=step[:200])

    @dbcall
    def reopen(self, bid: str) -> None:
        """Resume: a stopped post goes back to the start of its pipeline; finished stages stay checkpointed."""
        with self.st.conn:
            self.st.conn.execute("update blog_post set status='scoping', error='', step='Waiting to start', updated_at=? where id=?", (_now(), bid))

    @dbcall
    def mark_interrupted(self) -> int:
        """Startup: unfinished posts stop where they are; the user decides whether to resume (spending money again)."""
        ph = ",".join("?" for _ in ACTIVE)
        with self.st.conn:
            cur = self.st.conn.execute(
                f"update blog_post set status='interrupted', error='app restarted', updated_at=? where status in ({ph})",  # noqa: S608 - fixed names
                (_now(), *ACTIVE),
            )
        return cur.rowcount

    @dbcall
    def begin_revision(self, bid: str) -> None:
        """A ready post is being rewritten: it shows as `editing` while the old text stays readable."""
        with self.st.conn:
            self.st.conn.execute("update blog_post set status='editing', error='', step=?, updated_at=? where id=? and status='ready'", ("Applying your change", _now(), bid))

    @dbcall
    def restore_ready(self, bid: str, error: str = "") -> None:
        """The revision ended (failed or cancelled): the post is back to `ready` with its previous text."""
        with self.st.conn:
            self.st.conn.execute("update blog_post set status='ready', error=?, step='Ready', updated_at=? where id=?", (error, _now(), bid))
