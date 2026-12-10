"""Notification inbox (A-NT1): durable items with per-category preferences, quiet hours and a digest.
Things that need the user (reviews, hand-offs) are never silenced by quiet hours."""
from __future__ import annotations

import asyncio
import datetime
import inspect
import logging
from zoneinfo import ZoneInfo

from ..errors import NotFound, Validation
from ..store import dbcall

log = logging.getLogger("kai.automation.inbox")
SCHEMA = """
create table if not exists inbox(
  id integer primary key autoincrement, ts text not null, category text not null, title text not null, body text not null default '',
  link text not null default '', read integer not null default 0, dismissed integer not null default 0,
  dedupe text unique, urgent integer not null default 0, delivered integer not null default 0);
create index if not exists inbox_cat on inbox(category, read);
"""
CATEGORIES = {
    "needs_you": "Things waiting for you (approvals, hand-offs)",
    "watch": "Page and price watches",
    "mail": "Mail",
    "calendar": "Calendar",
    "goal": "Goals and milestones",
    "routine": "Routines",
    "system": "System",
}
URGENT = {"needs_you"}
_KNOWN = f"category in ({','.join(repr(c) for c in CATEGORIES)})"   # hides rows of retired categories (old 'idea' copies)
DEFAULT_PREFS = {"badge": True, "toast": True, "voice": False, "sinks": [], "digest": False}


def _now():
    return datetime.datetime.now(datetime.UTC)


def _hhmm(s: str) -> int:
    try:
        h, m = s.split(":")
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError) as e:
        raise Validation("quiet hours must look like 22:00") from e


class Inbox:
    def __init__(self, store, notifier=None, profile_tz=lambda: "UTC", audit=None, clock=_now):
        self.st, self.notifier, self.tz, self.audit, self.clock = store, notifier, profile_tz, audit, clock
        store.conn.executescript(SCHEMA)

    # ---- preferences
    @dbcall
    def prefs(self) -> dict:
        saved = self.st.get_setting("inbox.prefs", {}) or {}
        cats = {c: {**DEFAULT_PREFS, **(saved.get("categories", {}).get(c, {}))} for c in CATEGORIES}
        return {"categories": cats, "quiet_start": saved.get("quiet_start", "22:00"), "quiet_end": saved.get("quiet_end", "07:00"),
                "quiet_enabled": saved.get("quiet_enabled", True)}

    @dbcall
    def set_prefs(self, categories: dict | None = None, quiet_start=None, quiet_end=None, quiet_enabled=None) -> dict:
        cur = self.st.get_setting("inbox.prefs", {}) or {}
        cur.setdefault("categories", {})
        for c, p in (categories or {}).items():
            if c not in CATEGORIES:
                raise Validation(f"unknown category: {c}")
            cur["categories"][c] = {**cur["categories"].get(c, {}), **{k: v for k, v in p.items() if k in DEFAULT_PREFS}}
        if quiet_start is not None:
            _hhmm(quiet_start)
            cur["quiet_start"] = quiet_start
        if quiet_end is not None:
            _hhmm(quiet_end)
            cur["quiet_end"] = quiet_end
        if quiet_enabled is not None:
            cur["quiet_enabled"] = bool(quiet_enabled)
        self.st.set_setting("inbox.prefs", cur)
        return self.prefs()

    @dbcall
    def in_quiet_hours(self, now=None) -> bool:
        p = self.prefs()
        if not p["quiet_enabled"]:
            return False
        try:
            local = (now or self.clock()).astimezone(ZoneInfo(self.tz()))
        except Exception:  # noqa: BLE001 - bad tz: use UTC
            local = (now or self.clock())
        cur, a, b = local.hour * 60 + local.minute, _hhmm(p["quiet_start"]), _hhmm(p["quiet_end"])
        return (a <= cur < b) if a <= b else (cur >= a or cur < b)

    # ---- items
    @dbcall
    def add(self, category: str, title: str, body: str = "", link: str = "", dedupe: str | None = None) -> dict | None:
        if category not in CATEGORIES:
            raise Validation(f"unknown category: {category}")
        urgent = category in URGENT
        try:
            with self.st.conn:
                cur = self.st.conn.execute("insert into inbox(ts,category,title,body,link,dedupe,urgent) values(?,?,?,?,?,?,?)",
                                           (self.clock().isoformat(), category, title[:160], body[:500], link[:200], dedupe, int(urgent)))
        except Exception:  # noqa: BLE001 - unique dedupe key: the same alert is not shown twice
            return None
        item = self.get(cur.lastrowid)
        self._deliver(item)
        return self.get(item["id"])

    def _deliver(self, item: dict):
        p = self.prefs()["categories"][item["category"]]
        if p["digest"] and not item["urgent"]:
            return                                     # collected into the digest instead of interrupting
        if self.in_quiet_hours() and not item["urgent"]:
            return
        if (p["toast"] or p["sinks"]) and self.notifier:
            try:
                res = self.notifier.notify(item["title"], item["body"], kind=item["category"], link=item["link"])
                if inspect.isawaitable(res):
                    try:
                        asyncio.create_task(res)
                    except RuntimeError:
                        pass
                with self.st.conn:
                    self.st.conn.execute("update inbox set delivered=1 where id=?", (item["id"],))
            except Exception:  # noqa: BLE001 - notification sinks are best effort
                log.warning("notify failed for inbox item %s", item["id"], exc_info=True)

    @dbcall
    def get(self, iid: int) -> dict:
        r = self.st.conn.execute("select * from inbox where id=?", (iid,)).fetchone()
        if r is None:
            raise NotFound("inbox item not found")
        return dict(r)

    @dbcall
    def list(self, category: str = "", unread_only=False, limit=100) -> list[dict]:
        sql, a = f"select id from inbox where dismissed=0 and {_KNOWN}", []
        if category:
            sql += " and category=?"
            a.append(category)
        if unread_only:
            sql += " and read=0"
        return [self.get(r["id"]) for r in self.st.conn.execute(sql + " order by id desc limit ?", (*a, limit))]

    @dbcall
    def counts(self) -> dict:
        p = self.prefs()["categories"]
        rows = self.st.conn.execute(f"select category, count(*) n from inbox where read=0 and dismissed=0 and {_KNOWN} group by category").fetchall()
        by = {r["category"]: r["n"] for r in rows}
        badge = sum(n for c, n in by.items() if p.get(c, DEFAULT_PREFS)["badge"])
        return {"unread": sum(by.values()), "badge": badge, "by_category": by}

    @dbcall
    def mark_read(self, iid: int | None = None, category: str = ""):
        with self.st.conn:
            if iid is not None:
                self.st.conn.execute("update inbox set read=1 where id=?", (iid,))
            else:
                self.st.conn.execute("update inbox set read=1 where dismissed=0" + (" and category=?" if category else ""), (category,) if category else ())

    @dbcall
    def dismiss(self, iid: int):
        with self.st.conn:
            self.st.conn.execute("update inbox set dismissed=1, read=1 where id=?", (iid,))

    @dbcall
    def digest(self, category: str = "") -> dict:
        """Everything not yet shown individually, grouped: the morning-brief style summary."""
        items = [i for i in self.list(category, unread_only=True) if not i["delivered"]]
        by: dict[str, list[dict]] = {}
        for i in items:
            by.setdefault(i["category"], []).append(i)
        return {"count": len(items), "categories": {c: [{"id": i["id"], "title": i["title"], "link": i["link"]} for i in v] for c, v in by.items()}}

    @dbcall
    def purge(self, days=90) -> int:
        cut = (self.clock() - datetime.timedelta(days=days)).isoformat()
        with self.st.conn:
            return self.st.conn.execute("delete from inbox where ts<? and (read=1 or dismissed=1)", (cut,)).rowcount
