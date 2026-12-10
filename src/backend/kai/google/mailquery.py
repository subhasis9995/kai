"""One Gmail-style query grammar over the local mail store (PMS-05 / MS-09).

    from:alice  from:@acme.com  from:a@b.com  to:  subject:"q4 plan"  after:2026-11-01  before:2026-12-01
    newer_than:7d  older_than:30d  is:unread  is:read  in:inbox  category:needs_reply  urgency:high  topic:invoice  about:"moving house"
    account:imap:me@y.com  and bare words / "quoted phrases" (full-text over subject, snippet and sender).

Everything is parameterised SQL; free text goes through FTS5 as quoted terms, so no input can change the query's shape.
The same parser serves the Mail page, the Ask box and the agent's mail_search tool.
"""
import datetime as dt
import email.utils
import json
import re
import time
import zoneinfo
from dataclasses import dataclass, field

_TOKEN = re.compile(r'(-?[A-Za-z_]+):("[^"]*"|\S+)|"[^"]*"|\S+')
_REL = re.compile(r"^(\d+)([hdwm])$", re.I)
_SECS = {"h": 3600, "d": 86400, "w": 7 * 86400, "m": 30 * 86400}
_CATEGORIES = ("needs_reply", "no_reply", "promotional", "ignore")


@dataclass
class MailFilter:
    accounts: list[str] = field(default_factory=list)
    senders: list[str] = field(default_factory=list)
    recipients: list[str] = field(default_factory=list)
    subjects: list[str] = field(default_factory=list)
    text: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    urgencies: list[str] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)
    about: list[str] = field(default_factory=list)       # meaning-based, ranked by embeddings (MailSemantic), not a SQL filter
    after: int | None = None
    before: int | None = None
    unread: bool | None = None
    inbox: bool | None = None


def _tz(name: str):
    try:
        return zoneinfo.ZoneInfo(name or "UTC")
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        return dt.UTC


def _day(value: str, tz) -> int | None:
    try:
        d = dt.datetime.strptime(value.replace("/", "-"), "%Y-%m-%d")
    except ValueError:
        return None
    return int(d.replace(tzinfo=tz).timestamp())


def period_after(period: str, now: int, tz: str = "UTC") -> int | None:
    """Start of a UI period: today = local midnight, 2d / 7d = that long ago, anything else (all) = no limit."""
    if period == "today":
        local = dt.datetime.fromtimestamp(now, _tz(tz))
        return int(local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    m = _REL.match(period or "")
    return now - int(m.group(1)) * _SECS[m.group(2).lower()] if m else None


def parse(q: str, *, now: int | None = None, tz: str = "UTC") -> MailFilter:
    now = int(now if now is not None else time.time())
    zone, f = _tz(tz), MailFilter()
    for m in _TOKEN.finditer(q or ""):
        raw = m.group(0)
        if m.group(1) is None:
            word = raw.strip('"').strip()
            if word:
                f.text.append(word)
            continue
        op, val = m.group(1).lower(), m.group(2).strip('"').strip()
        if not val:
            continue
        if op == "from":
            f.senders.append(val)
        elif op == "to":
            f.recipients.append(val)
        elif op == "subject":
            f.subjects.append(val)
        elif op == "after":
            f.after = _day(val, zone) or f.after
        elif op == "before":
            f.before = _day(val, zone) or f.before
        elif op in ("newer_than", "older_than") and _REL.match(val):
            secs = int(_REL.match(val).group(1)) * _SECS[_REL.match(val).group(2).lower()]
            if op == "newer_than":
                f.after = now - secs
            else:
                f.before = now - secs
        elif op == "is" and val.lower() in ("unread", "read"):
            f.unread = val.lower() == "unread"
        elif op == "in" and val.lower() in ("inbox", "anywhere"):
            f.inbox = True if val.lower() == "inbox" else None
        elif op == "category":
            f.categories.append(val.lower())
        elif op == "urgency":
            f.urgencies.append(val.lower())
        elif op == "topic":
            f.topics.append(val.lower())
        elif op == "about":
            f.about.append(val)
        elif op == "account":
            f.accounts.append(val)
        else:
            f.text.append(raw.strip('"'))          # an unknown operator is just words ("re:" "fwd:")
    return f


def _like(v: str) -> str:
    return "%" + v.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _fts_terms(words: list[str]) -> str:
    """`"word"*` per word (quotes removed), joined by AND. Words with no letters or digits are dropped."""
    parts = []
    for w in words:
        w = w.replace('"', " ").strip()
        if re.search(r"\w", w):
            parts.append(f'"{w}"*')
    return " AND ".join(parts)


def _where(f: MailFilter, include_dismissed: bool = False) -> tuple[str, list]:
    w: list[str] = []
    p: list = []
    if not include_dismissed:
        w.append("m.dismissed=0")
    if f.accounts:
        w.append(f"m.account_id in ({','.join('?' * len(f.accounts))})")
        p += f.accounts
    for s in f.senders:
        v = s.lower()
        if v.startswith("@"):
            w.append("m.from_domain=?")
            p.append(v[1:])
        elif "@" in v:
            w.append("m.from_addr=?")
            p.append(v)
        else:
            w.append("(m.from_addr like ? escape '\\' or m.from_name like ? escape '\\')")
            p += [_like(v), _like(v)]
    for r in f.recipients:
        w.append("m.to_addr like ? escape '\\'")
        p.append(_like(r))
    for s in f.subjects:
        w.append("m.subject like ? escape '\\'")
        p.append(_like(s))
    terms = _fts_terms(f.text)
    if terms:
        w.append("m.rowid in (select rowid from mail_fts where mail_fts match ?)")
        p.append(terms)
    if f.after is not None:
        w.append("m.date_ts>=?")
        p.append(f.after)
    if f.before is not None:
        w.append("m.date_ts<?")
        p.append(f.before)
    if f.unread is not None:
        w.append("m.unread=?")
        p.append(int(f.unread))
    if f.inbox:
        w.append("m.in_inbox=1")
    if f.categories:
        w.append(f"t.category in ({','.join('?' * len(f.categories))})")
        p += f.categories
    if f.urgencies:
        w.append(f"t.urgency in ({','.join('?' * len(f.urgencies))})")
        p += f.urgencies
    for t in f.topics:
        w.append("t.topics_json like ? escape '\\'")
        p.append(_like(json.dumps(t)[1:-1].join(['"', '"'])))
    return (" where " + " and ".join(w)) if w else "", p


_JOIN = " from mail_msg m left join mail_triage t on t.account_id=m.account_id and t.msg_id=m.msg_id"
_TRIAGE_COLS = ("category", "urgency", "reason", "summary", "topics_json", "source", "extra_json")


def search(store, f: MailFilter, *, limit: int = 50, before_ts: int | None = None, include_dismissed: bool = False) -> list[dict]:
    """Newest first. `before_ts` pages: pass the last row's `date_ts`. Each row has `labels` and `triage` (None when not triaged)."""
    where, params = _where(f, include_dismissed)
    if before_ts is not None:
        where += (" and " if where else " where ") + "m.date_ts<?"
        params.append(int(before_ts))
    cols = "m.*, " + ", ".join(f"t.{c} as t_{c}" for c in _TRIAGE_COLS)
    rows = store.st.conn.execute(f"select {cols}{_JOIN}{where} order by m.date_ts desc, m.msg_id desc limit ?",
                                 (*params, max(1, min(int(limit), 200)))).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["labels"] = json.loads(d.pop("labels_json", "[]") or "[]")
        tri = {c: d.pop(f"t_{c}") for c in _TRIAGE_COLS}
        d["triage"] = None if tri["category"] is None else {
            **{k: v for k, v in tri.items() if k not in ("topics_json", "extra_json")},
            "topics": json.loads(tri["topics_json"] or "[]"), "extra": json.loads(tri["extra_json"] or "{}")}
        out.append(d)
    return out


def count(store, f: MailFilter, *, include_dismissed: bool = False) -> dict:
    """{total, needs_reply, no_reply, promotional, ignore, unknown} for everything the filter matches (no paging)."""
    where, params = _where(f, include_dismissed)
    rows = store.st.conn.execute(f"select coalesce(t.category,'unknown') c, count(*) n{_JOIN}{where} group by c", params).fetchall()
    out = {k: 0 for k in (*_CATEGORIES, "unknown")}
    for r in rows:
        out[r["c"]] = out.get(r["c"], 0) + r["n"]
    out["total"] = sum(out.values())
    return out


# ---- shaping stored rows for callers that expect a provider search result
def rfc_date(ts: int) -> str:
    return email.utils.format_datetime(dt.datetime.fromtimestamp(ts, dt.UTC)) if ts else ""


def sender(row: dict) -> str:
    return f"{row['from_name']} <{row['from_addr']}>" if row.get("from_name") else row.get("from_addr", "")


def as_search_result(row: dict) -> dict:
    """A stored message in the same shape a live provider search returns."""
    return {"id": row["msg_id"], "thread_id": row["thread_id"] or row["msg_id"], "from": sender(row), "to": row["to_addr"], "cc": "",
            "subject": row["subject"], "date": rfc_date(row["date_ts"]), "date_ts": row["date_ts"], "snippet": row["snippet"],
            "labels": row["labels"], "message_id": "", "references": "", "in_reply_to": "", "attachments": [],
            "list_unsubscribe": row["list_unsub"], "auto_submitted": row["auto_submitted"], "precedence": row["precedence"]}
