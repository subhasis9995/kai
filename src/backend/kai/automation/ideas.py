"""Ideas with evidence (A-ID1): suggestions the user can accept, edit or dismiss. Every idea says WHY (evidence with a
quote/number and where it came from). Generation is rule-based and deterministic; a model only ever rewords.
Exclusions: replied mail, finished matching work, recently dismissed, duplicates."""
from __future__ import annotations

import datetime
import email.utils
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from ..errors import Conflict, NotFound, Validation
from ..store import dbcall
from ..xcall import xcall

log = logging.getLogger("kai.automation.ideas")
SCHEMA = """
create table if not exists idea(
  id integer primary key autoincrement, ts text not null, title text not null, body text not null default '',
  kind text not null, origin text not null default 'rule', status text not null default 'new',
  evidence text not null default '[]', dedupe text not null unique, action text not null default '{}',
  decided_at text, dismissed_until text, result text not null default '');
create index if not exists idea_status on idea(status);
"""
DISMISS_DAYS = 30
KINDS = ("mail", "goal", "calendar", "watch", "finance", "memory", "other")
BOT_SENDER_RE = re.compile(
    r"^(?:no-?reply|do-?not-?reply|notifications?|alerts?|updates?|mailer-daemon|bounce|postmaster|support|billing|newsletter|marketing|promo|info|system)@",
    re.IGNORECASE,
)
CLOSURE_RE = re.compile(
    r"(?i)^(?:thanks|thank you|got it|sounds good|noted|cheers|ok|okay|great|perfect|will do)(?:[,\s]+.*)?[\s.!]*$|\b(?:thanks|thank you|got it|sounds good|noted|cheers|see you (?:then|there|tomorrow|soon)|have a great (?:day|weekend))\b[\s.!]*$",
)


@runtime_checkable
class IdeaSource(Protocol):
    name: str
    kind: str

    def enabled(self) -> bool:
        ...

    async def fetch(self) -> Any:
        ...

    def parse(self, data: Any) -> list[dict]:
        ...


@dataclass
class FnIdeaSource:
    name: str
    kind: str
    fetch_fn: Any
    parse_fn: Any
    enabled_fn: Any | None = None

    def enabled(self) -> bool:
        return True if self.enabled_fn is None else bool(self.enabled_fn())

    async def fetch(self) -> Any:
        return await xcall(self.fetch_fn)

    def parse(self, data: Any, **kw) -> list[dict]:
        try:
            return self.parse_fn(data, **kw)
        except TypeError:
            return self.parse_fn(data)


def _now():
    return datetime.datetime.now(datetime.UTC)


class Ideas:
    def __init__(self, store, sources: list[IdeaSource] | dict | None = None, actions: dict | None = None, audit=None, clock=_now):
        """sources: list[IdeaSource] (or dict: name -> callable). actions: {'task'|'goal'|'watch'|'routine': fn(spec)->ref}."""
        self.st, self.actions, self.audit, self.clock = store, actions or {}, audit, clock
        if isinstance(sources, list):
            self.sources: list[IdeaSource] = sources
        elif isinstance(sources, dict):
            gens = {"mail": self._mail, "goals": self._goals, "finance": self._finance,
                    "watches": self._watches, "calendar": self._calendar}
            self.sources = [
                FnIdeaSource(name, name, fn, gens.get(name, lambda d: []))
                for name, fn in sources.items()
            ]
        else:
            self.sources = []
        store.conn.executescript(SCHEMA)

    @staticmethod
    def _needs_reply(t: dict, mute_list: list[str] | None = None) -> bool:
        if t.get("last_from_me"):
            return False

        # Sender check
        raw_from = str(t.get("from") or "")
        _, addr = email.utils.parseaddr(raw_from)
        addr = addr.lower().strip()
        if not addr:
            addr = raw_from.lower().strip()

        if BOT_SENDER_RE.match(addr):
            return False

        # Mute list check
        if mute_list:
            domain = addr.split("@")[-1] if "@" in addr else ""
            for m in mute_list:
                m_clean = m.lower().strip()
                if m_clean and (addr == m_clean or domain == m_clean or f"@{domain}" == m_clean):
                    return False

        # Header checks
        if t.get("list_unsubscribe"):
            return False
        auto_sub = str(t.get("auto_submitted") or "").lower().strip()
        if auto_sub and auto_sub != "no":
            return False
        precedence = str(t.get("precedence") or "").lower().strip()
        if precedence in ("bulk", "list", "junk"):
            return False

        # Conversational closure check
        snippet = str(t.get("snippet") or "").strip()
        if CLOSURE_RE.search(snippet) and "?" not in snippet:
            return False

        from ..google.categorizer import classify_email  # noqa: PLC0415 - loaded only when a mail idea is checked
        cat = classify_email(t)
        if cat["category"] != "needs_reply":
            return False

        return True

    # ---- generators (pure functions of the source data)
    async def candidates(self) -> list[dict]:
        """Gather ideas from every source (sources may be sync callables: they run off-loop)."""
        out = []
        mute_list = []
        try:
            mute_list = await self.st.a.get_setting("ideas.mail_mute", [])
        except Exception:  # noqa: BLE001
            log.debug("could not load ideas.mail_mute setting", exc_info=True)

        for src in self.sources:
            try:
                if not src.enabled():
                    continue
            except Exception:  # noqa: BLE001
                log.warning("idea source %s enabled check failed", getattr(src, "name", "unknown"), exc_info=True)
                continue

            try:
                data = await src.fetch()
                if getattr(src, "kind", "") == "mail" or getattr(src, "name", "") == "mail":
                    try:
                        items = src.parse(data, mute_list=mute_list)
                    except TypeError:
                        items = src.parse(data)
                else:
                    items = src.parse(data)
                out.extend(items or [])
            except Exception:  # noqa: BLE001 - one broken source must not stop the others
                log.warning("idea source %s failed", getattr(src, "name", "unknown"), exc_info=True)
        return out

    @staticmethod
    def _mail(threads, mute_list: list[str] | None = None):
        out = []
        for t in threads or []:
            if not Ideas._needs_reply(t, mute_list=mute_list):
                continue
            acct = t.get("account", "")
            dedupe = f"mail:{acct}:{t['thread_id']}" if acct else f"mail:{t['thread_id']}"
            out.append({"title": f"Reply to {t['from'].split('<')[0].strip() or t['from']}: {t['subject']}"[:140],
                        "body": "This message has no reply from you yet.", "kind": "mail", "dedupe": dedupe,
                        "evidence": [{"kind": "mail", "ref": t["thread_id"], "quote": t.get("snippet", "")[:160], "from": t["from"], "date": t.get("date", "")}],
                        "action": {"type": "task", "prompt": f"Draft a reply to the email thread {t['thread_id']} ('{t['subject']}') and save it as a draft.",
                                   "ref": t["thread_id"]}})
        return out

    @staticmethod
    def _goals(data):
        overdue = [{"title": f"Milestone overdue: {g['milestone']} ({g['goal']})", "body": f"Due {g['due']}.", "kind": "goal",
                    "dedupe": f"goal-ms:{g['milestone_id']}",
                    "evidence": [{"kind": "goal", "ref": str(g["goal_id"]), "quote": f"{g['milestone']} was due {g['due']}"}],
                    "action": {"type": "task", "prompt": f"Help me finish '{g['milestone']}' for my goal '{g['goal']}'.", "goal_id": g["goal_id"]}}
                   for g in (data or {}).get("overdue", [])]
        stalled = [{"title": f"Nothing has moved on “{g['goal']}” in {g['days']} days", "body": "Pick the next small step.", "kind": "goal",
                    "dedupe": f"goal-stalled:{g['goal_id']}",
                    "evidence": [{"kind": "goal", "ref": str(g["goal_id"]), "quote": f"last update {g['days']} days ago"}],
                    "action": {"type": "task", "prompt": f"Suggest the next concrete step for my goal '{g['goal']}'.", "goal_id": g["goal_id"]}}
                   for g in (data or {}).get("stalled", [])]
        return overdue + stalled

    @staticmethod
    def _finance(data):
        over_budget = [{"title": f"Over budget on {b['category']} in {b['month']}", "body": f"{b['pct']:.0f}% of the monthly budget.", "kind": "finance",
                        "dedupe": f"fin-budget:{b['category']}:{b['month']}",
                        "evidence": [{"kind": "finance", "ref": b["category"], "quote": f"spent {b['spent']} of {b['budget']}"}],
                        "action": {"type": "task", "prompt": f"Show me what drove my {b['category']} spending in {b['month']}."}}
                       for b in (data or {}).get("over_budget", [])]
        anomalies = [{"title": f"Unusually large payment: {a['merchant']} {a['amount']}", "body": f"Typically about {a['typical']} for {a['category'] or 'this kind of spending'}.",
                      "kind": "finance", "dedupe": f"fin-anomaly:{a['id']}",
                      "evidence": [{"kind": "finance", "ref": str(a["id"]), "quote": f"{a['date']} {a['merchant']} {a['amount']}"}],
                      "action": {"type": "task", "prompt": f"Look at the {a['amount']} payment to {a['merchant']} on {a['date']} and tell me if it looks normal."}}
                     for a in (data or {}).get("anomalies", [])]
        return over_budget + anomalies

    @staticmethod
    def _watches(items):
        return [{"title": f"Watch fired: {w['name']}", "body": w["message"], "kind": "watch", "dedupe": f"watch:{w['id']}:{w['value']}",
                 "evidence": [{"kind": "watch", "ref": str(w["id"]), "quote": w["message"]}],
                 "action": {"type": "task", "prompt": f"The watch '{w['name']}' fired ({w['message']}). What should I do?"}} for w in items or []]

    @staticmethod
    def _calendar(data):
        return [{"title": f"Block time for “{s['milestone']}”", "body": f"You are free {s['when']}.", "kind": "calendar",
                 "dedupe": f"cal-block:{s['milestone_id']}:{s['when'][:10]}",
                 "evidence": [{"kind": "calendar", "ref": s["when"], "quote": f"free slot {s['when']}"},
                              {"kind": "goal", "ref": str(s["goal_id"]), "quote": f"{s['milestone']} due {s['due']}"}],
                 "action": {"type": "task", "prompt": f"Add a calendar event for working on '{s['milestone']}' at {s['when']}.", "goal_id": s["goal_id"]}}
                for s in data or []]

    # ---- store
    async def refresh(self, done_tasks: list[str] | None = None) -> list[dict]:
        """Insert new ideas. `done_tasks`: messages of finished tasks (skip ideas that match completed work)."""
        now = self.clock()
        new = []
        done_low = [d.lower() for d in (done_tasks or [])]
        for c in await self.candidates():
            act = c.get("action") or {}
            ref = (act.get("ref") or "").lower()
            if any((ref and ref in d) or c["title"].lower() in d for d in done_low):
                continue
            def _upsert(cn, c=c):
                row = cn.execute("select * from idea where dedupe=?", (c["dedupe"],)).fetchone()
                if row is not None:
                    if row["status"] == "dismissed" and row["dismissed_until"] and row["dismissed_until"] < now.isoformat():
                        cn.execute("update idea set status='new', decided_at=null, dismissed_until=null, ts=? where id=?", (now.isoformat(), row["id"]))
                        return self.get(row["id"])
                    return None                            # duplicate, accepted, done or still inside the dismissal window
                cur = cn.execute(
                    "insert into idea(ts,title,body,kind,origin,evidence,dedupe,action) values(?,?,?,?,?,?,?,?)",
                    (now.isoformat(), c["title"][:160], c["body"][:400], c["kind"], "rule", json.dumps(c.get("evidence", [])), c["dedupe"], json.dumps(c.get("action", {}))))
                return self.get(cur.lastrowid)
            idea = await self.st.atx(_upsert)
            if idea is not None:
                new.append(idea)                       # shown on Today, not copied into the inbox
        return new

    @dbcall
    def get(self, iid: int) -> dict:
        r = self.st.conn.execute("select * from idea where id=?", (iid,)).fetchone()
        if r is None:
            raise NotFound(f"idea {iid} not found")
        d = dict(r)
        d["evidence"], d["action"] = json.loads(d["evidence"]), json.loads(d["action"])
        return d

    @dbcall
    def list(self, status: str = "new", limit=50) -> list[dict]:
        sql, a = "select id from idea", []
        if status:
            sql += " where status=?"
            a.append(status)
        return [self.get(r["id"]) for r in self.st.conn.execute(sql + " order by id desc limit ?", (*a, limit))]

    @dbcall
    def edit(self, iid: int, title: str | None = None, prompt: str | None = None) -> dict:
        i = self.get(iid)
        if i["status"] != "new":
            raise Conflict(f"idea is {i['status']}")
        act = dict(i["action"])
        if prompt is not None:
            if not prompt.strip():
                raise Validation("the task text cannot be empty")
            act["prompt"] = prompt.strip()[:1000]
        with self.st.conn:
            self.st.conn.execute("update idea set title=?, action=? where id=?", ((title or i["title"]).strip()[:160], json.dumps(act), iid))
        return self.get(iid)

    @dbcall
    def accept(self, iid: int, prompt: str | None = None) -> dict:
        i = self.edit(iid, prompt=prompt) if prompt is not None else self.get(iid)
        if i["status"] != "new":
            raise Conflict(f"idea is {i['status']}")
        act = i["action"]
        fn = self.actions.get(act.get("type", "task"))
        if fn is None:
            raise Validation("this kind of idea cannot be accepted here")
        ref = fn(act)                                           # creates the task/goal/watch/routine
        with self.st.conn:
            self.st.conn.execute("update idea set status='accepted', decided_at=?, result=? where id=?", (self.clock().isoformat(), str(ref)[:100], iid))
        if self.audit:
            self.audit.record("user", "idea.accept", i["kind"])
        return self.get(iid)

    @dbcall
    def dismiss(self, iid: int) -> dict:
        i = self.get(iid)
        if i["status"] not in ("new",):
            raise Conflict(f"idea is {i['status']}")
        until = (self.clock() + datetime.timedelta(days=DISMISS_DAYS)).isoformat()
        with self.st.conn:
            self.st.conn.execute("update idea set status='dismissed', decided_at=?, dismissed_until=? where id=?", (self.clock().isoformat(), until, iid))
        weights = self.st.get_setting("ideas.topic_weights", {}) or {}
        weights[i["kind"]] = round(max(0.2, weights.get(i["kind"], 1.0) - 0.15), 2)     # dismiss = fewer of these
        self.st.set_setting("ideas.topic_weights", weights)
        if self.audit:
            self.audit.record("user", "idea.dismiss", i["kind"])
        return self.get(iid)

    @dbcall
    def mark_done(self, iid: int):
        with self.st.conn:
            self.st.conn.execute("update idea set status='done' where id=? and status='accepted'", (iid,))
