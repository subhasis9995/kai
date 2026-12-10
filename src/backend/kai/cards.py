"""Cards + day-wise archive (A-C). Briefs, AI news, ideas, pinned answers are all cards."""
from __future__ import annotations

import datetime
import json
import re

from .errors import NotFound, Validation
from .store import dbcall

KINDS = {"greeting", "news", "ai", "idea", "answer", "plan", "compare", "info"}
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_BODY, MAX_TITLE = 20000, 200

SCHEMA = """
create table if not exists card(
  id integer primary key autoincrement, uid text unique, day text not null, kind text not null,
  category text not null default '', title text not null, body text not null default '', sources text,
  tier text not null default '', tokens integer not null default 0, starred integer not null default 0,
  read integer not null default 0, dismissed integer not null default 0, created_at text not null);
create index if not exists card_day on card(day, kind);
"""


def _esc_like(s):
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class CardStore:
    def __init__(self, store):
        self.st = store
        store.conn.executescript(SCHEMA)

    @staticmethod
    def _clean(day, kind, title, body):
        if not _DAY.match(day or ""):
            raise Validation("Card day must be YYYY-MM-DD.")
        if kind not in KINDS:
            raise Validation("Unknown card kind: " + str(kind))
        title = (title or "").strip()[:MAX_TITLE]
        if not title:
            raise Validation("Card needs a title.")
        return title, (body or "")[:MAX_BODY]

    @dbcall
    def add(self, day, kind, title, body="", category="", sources=None, tier="", tokens=0, uid=None) -> int:
        title, body = self._clean(day, kind, title, body)
        if uid:
            row = self.st.conn.execute("select id from card where uid=?", (uid,)).fetchone()
            if row:
                return row["id"]
        with self.st.conn:
            c = self.st.conn.execute(
                "insert into card(uid,day,kind,category,title,body,sources,tier,tokens,created_at) values(?,?,?,?,?,?,?,?,?,?)",
                (uid, day, kind, category, title, body, json.dumps(sources or []), tier, int(tokens),
                 datetime.datetime.now(datetime.UTC).isoformat()))
        return c.lastrowid

    @dbcall
    def upsert(self, uid, day, kind, title, body="", category="", sources=None, tier="", tokens=0) -> int:
        """Replace content of the card with this uid (keeps id, read/star state)."""
        title, body = self._clean(day, kind, title, body)
        row = self.st.conn.execute("select id from card where uid=?", (uid,)).fetchone()
        if not row:
            return self.add(day, kind, title, body, category, sources, tier, tokens, uid)
        with self.st.conn:
            self.st.conn.execute("update card set day=?,kind=?,category=?,title=?,body=?,sources=?,tier=?,tokens=? where id=?",
                                 (day, kind, category, title, body, json.dumps(sources or []), tier, int(tokens), row["id"]))
        return row["id"]

    @staticmethod
    def _row(r):
        d = dict(r)
        d["sources"] = json.loads(d["sources"] or "[]")
        return d

    @dbcall
    def get(self, cid) -> dict:
        r = self.st.conn.execute("select * from card where id=?", (cid,)).fetchone()
        if not r:
            raise NotFound(f"Card {cid} not found.")
        return self._row(r)

    @dbcall
    def list(self, day=None, kind=None, category=None, q=None, starred=False, include_dismissed=False, limit=200):
        sql, a = "select * from card where 1=1", []
        if not include_dismissed:
            sql += " and dismissed=0"
        for col, v in (("day", day), ("kind", kind), ("category", category)):
            if v:
                sql += f" and {col}=?"
                a.append(v)
        if starred:
            sql += " and starred=1"
        if q:
            like = f"%{_esc_like(q.lower())}%"
            sql += " and (lower(title) like ? escape '\\' or lower(body) like ? escape '\\')"
            a += [like, like]
        sql += " order by day desc, (kind='greeting') desc, read asc, id asc limit ?"
        return [self._row(r) for r in self.st.conn.execute(sql, (*a, min(limit, 500)))]

    @dbcall
    def days(self, limit=90) -> list[dict]:
        rows = self.st.conn.execute(
            "select day, count(*) n, sum(read=0) unread, sum(starred) stars from card where dismissed=0 "
            "group by day order by day desc limit ?", (limit,)).fetchall()
        return [{"day": r["day"], "count": r["n"], "unread": r["unread"] or 0, "starred": r["stars"] or 0} for r in rows]

    @dbcall
    def counts(self, day) -> dict:
        r = self.st.conn.execute("select count(*) n, coalesce(sum(read=0),0) u from card where day=? and dismissed=0",
                                 (day,)).fetchone()
        return {"count": r["n"], "unread": r["u"]}

    def _flag(self, cid, col, val):
        with self.st.conn:
            n = self.st.conn.execute(f"update card set {col}=? where id=?", (int(val), cid)).rowcount
        if not n:
            raise NotFound(f"Card {cid} not found.")

    def mark_read(self, cid, read=True):
        self._flag(cid, "read", read)

    def star(self, cid, starred=True):
        self._flag(cid, "starred", starred)

    def dismiss(self, cid, dismissed=True):
        self._flag(cid, "dismissed", dismissed)
