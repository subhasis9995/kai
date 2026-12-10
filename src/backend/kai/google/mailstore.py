"""Local mail store (PMS-01 / MS-02): per-account sync cursor, message metadata, saved triage and a full-text index.

Bodies are never stored. Rows are keyed (account_id, msg_id) so the same id in two mailboxes never collides.
Provider-owned fields are refreshed on every upsert; local state (dismissed, notified_ts, first_seen_ts) is kept.
"""
import datetime
import email.utils
import json

from ..store import dbcall, ensure_column

SCHEMA = """
create table if not exists mail_sync(
  account_id text primary key, kind text not null default '', cursor text not null default '',
  uidvalidity text not null default '', last_uid integer not null default 0,
  backfill_floor_ts integer not null default 0, page_token text not null default '',
  phase text not null default 'backfilling', last_sync_ts text not null default '', last_error text not null default '');
create table if not exists mail_msg(
  account_id text not null, msg_id text not null, thread_id text not null default '',
  from_name text not null default '', from_addr text not null default '', from_domain text not null default '',
  to_addr text not null default '', subject text not null default '', snippet text not null default '',
  date_ts integer not null default 0, labels_json text not null default '[]',
  in_inbox integer not null default 0, unread integer not null default 0, dismissed integer not null default 0,
  list_unsub text not null default '', auto_submitted text not null default '', precedence text not null default '',
  first_seen_ts text not null, notified_ts text not null default '',
  primary key(account_id, msg_id));
create index if not exists mail_msg_date on mail_msg(account_id, date_ts desc);
create index if not exists mail_msg_from on mail_msg(from_addr);
create index if not exists mail_msg_domain on mail_msg(from_domain);
create table if not exists mail_triage(
  account_id text not null, msg_id text not null, category text not null, urgency text not null default 'low',
  reason text not null default '', summary text not null default '', topics_json text not null default '[]',
  source text not null default 'rules', content_hash text not null default '', ts text not null,
  extra_json text not null default '{}',
  primary key(account_id, msg_id));
create virtual table if not exists mail_fts using fts5(
  subject, snippet, from_name, from_addr, content='mail_msg', content_rowid='rowid');
create trigger if not exists mail_msg_ai after insert on mail_msg begin
  insert into mail_fts(rowid, subject, snippet, from_name, from_addr) values (new.rowid, new.subject, new.snippet, new.from_name, new.from_addr);
end;
create trigger if not exists mail_msg_ad after delete on mail_msg begin
  insert into mail_fts(mail_fts, rowid, subject, snippet, from_name, from_addr) values ('delete', old.rowid, old.subject, old.snippet, old.from_name, old.from_addr);
end;
create trigger if not exists mail_msg_au after update on mail_msg begin
  insert into mail_fts(mail_fts, rowid, subject, snippet, from_name, from_addr) values ('delete', old.rowid, old.subject, old.snippet, old.from_name, old.from_addr);
  insert into mail_fts(rowid, subject, snippet, from_name, from_addr) values (new.rowid, new.subject, new.snippet, new.from_name, new.from_addr);
end;
"""

_LOCAL_FIELDS = {"in_inbox", "unread", "dismissed", "notified_ts", "thread_id"}
_SYNC_FIELDS = {"kind", "cursor", "uidvalidity", "last_uid", "backfill_floor_ts", "page_token", "phase", "last_sync_ts", "last_error"}


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


def _sender(raw: str) -> tuple[str, str, str]:
    name, addr = email.utils.parseaddr(raw or "")
    addr = addr.lower().strip()
    return name.strip(), addr, addr.rpartition("@")[2] if "@" in addr else ""


def _row(r) -> dict:
    d = dict(r)
    d["labels"] = json.loads(d.pop("labels_json", "[]") or "[]")
    return d


class MailStore:
    def __init__(self, store):
        self.st = store
        with self.st.conn:
            self.st.conn.executescript(SCHEMA)
            ensure_column(self.st.conn, "mail_triage", "llm_tried", "integer not null default 0")   # failed LLM passes (capped at 3)
            ensure_column(self.st.conn, "mail_triage", "extra_json", "text not null default '{}'")  # is_manager, action_needed

    # ---- messages
    @dbcall
    def upsert_messages(self, account_id: str, msgs: list[dict]) -> list[str]:
        """Insert or refresh provider data. Returns the ids that were not stored before (the ones to triage and announce)."""
        new: list[str] = []
        now = _now()
        with self.st.conn:
            for m in msgs:
                mid = str(m["id"])
                labels = list(m.get("labels") or [])
                name, addr, domain = _sender(str(m.get("from") or ""))
                existed = self.st.conn.execute("select 1 from mail_msg where account_id=? and msg_id=?", (account_id, mid)).fetchone()
                self.st.conn.execute(
                    """insert into mail_msg(account_id,msg_id,thread_id,from_name,from_addr,from_domain,to_addr,subject,snippet,date_ts,
                         labels_json,in_inbox,unread,list_unsub,auto_submitted,precedence,first_seen_ts)
                       values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                       on conflict(account_id,msg_id) do update set thread_id=excluded.thread_id, from_name=excluded.from_name,
                         from_addr=excluded.from_addr, from_domain=excluded.from_domain, to_addr=excluded.to_addr, subject=excluded.subject,
                         snippet=excluded.snippet, date_ts=excluded.date_ts, labels_json=excluded.labels_json, in_inbox=excluded.in_inbox,
                         unread=excluded.unread, list_unsub=excluded.list_unsub, auto_submitted=excluded.auto_submitted,
                         precedence=excluded.precedence""",
                    (account_id, mid, str(m.get("thread_id") or ""), name, addr, domain, str(m.get("to") or ""), str(m.get("subject") or ""),
                     str(m.get("snippet") or ""), int(m.get("date_ts") or 0), json.dumps(labels), int("INBOX" in labels), int("UNREAD" in labels),
                     str(m.get("list_unsubscribe") or ""), str(m.get("auto_submitted") or ""), str(m.get("precedence") or ""), now))
                if not existed:
                    new.append(mid)
        return new

    @dbcall
    def get(self, account_id: str, msg_id: str) -> dict | None:
        r = self.st.conn.execute("select * from mail_msg where account_id=? and msg_id=?", (account_id, msg_id)).fetchone()
        return _row(r) if r else None

    @dbcall
    def set_fields(self, account_id: str, msg_id: str, **fields) -> None:
        """Change local or label state of one message. `labels=[...]` also refreshes `in_inbox` and `unread`."""
        if "labels" in fields:
            labels = list(fields.pop("labels") or [])
            fields.update(labels_json=json.dumps(labels), in_inbox=int("INBOX" in labels), unread=int("UNREAD" in labels))
        bad = set(fields) - _LOCAL_FIELDS - {"labels_json"}
        if bad:
            raise ValueError(f"cannot set {sorted(bad)}")
        if not fields:
            return
        sets = ",".join(f"{k}=?" for k in fields)
        with self.st.conn:
            self.st.conn.execute(f"update mail_msg set {sets} where account_id=? and msg_id=?", (*fields.values(), account_id, msg_id))

    @dbcall
    def ids_since(self, account_id: str, date_ts: int) -> list[str]:
        """Ids of stored messages dated at or after `date_ts` (used to prune what vanished from a provider window)."""
        return [r[0] for r in self.st.conn.execute("select msg_id from mail_msg where account_id=? and date_ts>=?", (account_id, int(date_ts)))]

    @dbcall
    def labels_since(self, account_id: str, date_ts: int) -> dict[str, list[str]]:
        """msg_id -> labels for stored messages dated at or after `date_ts`."""
        return {r[0]: json.loads(r[1] or "[]") for r in self.st.conn.execute(
            "select msg_id, labels_json from mail_msg where account_id=? and date_ts>=?", (account_id, int(date_ts)))}

    @dbcall
    def unnotified(self, account_id: str, since_ts: int = 0, limit: int = 25) -> list[dict]:
        """Unread inbox mail we have not announced yet, newest first (the 'new mail arrived' feed)."""
        rows = self.st.conn.execute(
            "select * from mail_msg where account_id=? and notified_ts='' and unread=1 and in_inbox=1 and dismissed=0 and date_ts>=? "
            "order by date_ts desc limit ?", (account_id, int(since_ts), int(limit))).fetchall()
        return [_row(r) for r in rows]

    @dbcall
    def mark_all_notified(self, account_id: str) -> int:
        """Everything stored so far counts as announced (mail that existed before we looked is not 'arriving')."""
        with self.st.conn:
            return self.st.conn.execute("update mail_msg set notified_ts=? where account_id=? and notified_ts=''", (_now(), account_id)).rowcount

    @dbcall
    def min_uid(self, account_id: str) -> int:
        """Lowest numeric message id stored for an IMAP mailbox (0 when none)."""
        return int(self.st.conn.execute("select coalesce(min(cast(msg_id as integer)),0) from mail_msg where account_id=?", (account_id,)).fetchone()[0])

    @dbcall
    def delete_messages(self, account_id: str, msg_ids: list[str]) -> int:
        n = 0
        with self.st.conn:
            for mid in msg_ids:
                self.st.conn.execute("delete from mail_triage where account_id=? and msg_id=?", (account_id, mid))
                n += self.st.conn.execute("delete from mail_msg where account_id=? and msg_id=?", (account_id, mid)).rowcount
        return n

    @dbcall
    def purge_before(self, date_ts: int) -> int:
        """Retention: drop messages (and their triage) dated before `date_ts`. Returns how many messages went."""
        with self.st.conn:
            self.st.conn.execute("delete from mail_triage where (account_id,msg_id) in (select account_id,msg_id from mail_msg where date_ts<?)", (int(date_ts),))
            return self.st.conn.execute("delete from mail_msg where date_ts<?", (int(date_ts),)).rowcount

    @dbcall
    def delete_account(self, account_id: str) -> None:
        with self.st.conn:
            for t in ("mail_triage", "mail_msg", "mail_sync"):
                self.st.conn.execute(f"delete from {t} where account_id=?", (account_id,))

    # ---- triage
    @dbcall
    def triage_put(self, account_id: str, msg_id: str, *, category: str, urgency: str = "low", reason: str = "", summary: str = "",
                   topics: list[str] | None = None, source: str = "rules", content_hash: str = "", llm_tried: int | None = None,
                   extra: dict | None = None) -> None:
        """Save a triage result. `llm_tried` None keeps the old count for the same content and resets it when the content changed."""
        with self.st.conn:
            self.st.conn.execute(
                """insert into mail_triage(account_id,msg_id,category,urgency,reason,summary,topics_json,source,content_hash,ts,llm_tried,extra_json)
                   values(?,?,?,?,?,?,?,?,?,?,?,?)
                   on conflict(account_id,msg_id) do update set category=excluded.category, urgency=excluded.urgency, reason=excluded.reason,
                     summary=excluded.summary, topics_json=excluded.topics_json, source=excluded.source,
                     llm_tried=case when ? is not null then ? when mail_triage.content_hash=excluded.content_hash then mail_triage.llm_tried else 0 end,
                     content_hash=excluded.content_hash, ts=excluded.ts, extra_json=excluded.extra_json""",
                (account_id, msg_id, category, urgency, reason, summary, json.dumps(list(topics or [])), source, content_hash, _now(),
                 llm_tried or 0, json.dumps(extra or {}), llm_tried, llm_tried))

    @dbcall
    def triage_get(self, account_id: str, msg_id: str) -> dict | None:
        r = self.st.conn.execute("select * from mail_triage where account_id=? and msg_id=?", (account_id, msg_id)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["topics"] = json.loads(d.pop("topics_json", "[]") or "[]")
        d["extra"] = json.loads(d.pop("extra_json", "{}") or "{}")
        return d

    @dbcall
    def untriaged(self, limit: int = 500) -> list[tuple[str, str]]:
        """(account_id, msg_id) of stored messages with no triage yet (e.g. after a crash between storing and triaging)."""
        return [(r[0], r[1]) for r in self.st.conn.execute(
            "select m.account_id, m.msg_id from mail_msg m left join mail_triage t on t.account_id=m.account_id and t.msg_id=m.msg_id "
            "where t.msg_id is null order by m.date_ts desc limit ?", (int(limit),))]

    @dbcall
    def pending_triage_count(self) -> int:
        return self.st.conn.execute("select count(*) from mail_triage t join mail_msg m on m.account_id=t.account_id and m.msg_id=t.msg_id "
                                    "where t.source='rules' and t.llm_tried<3 and m.in_inbox=1 and m.dismissed=0").fetchone()[0]

    @dbcall
    def message_count(self, account_id: str) -> int:
        return self.st.conn.execute("select count(*) from mail_msg where account_id=?", (account_id,)).fetchone()[0]

    @dbcall
    def triage_pending(self, limit: int = 12) -> list[dict]:
        """Messages still on rules-only triage that the LLM may improve: in the inbox, not dismissed, fewer than 3 failed passes."""
        rows = self.st.conn.execute(
            """select m.*, t.content_hash from mail_triage t join mail_msg m on m.account_id=t.account_id and m.msg_id=t.msg_id
               where t.source='rules' and t.llm_tried<3 and m.in_inbox=1 and m.dismissed=0 order by m.date_ts desc limit ?""", (int(limit),)).fetchall()
        return [_row(r) for r in rows]

    @dbcall
    def triage_bump(self, account_id: str, msg_ids: list[str], to: int | None = None) -> None:
        """Count a failed LLM pass for these messages (or set the count to `to`, e.g. 3 to stop trying)."""
        with self.st.conn:
            for mid in msg_ids:
                if to is None:
                    self.st.conn.execute("update mail_triage set llm_tried=llm_tried+1 where account_id=? and msg_id=?", (account_id, mid))
                else:
                    self.st.conn.execute("update mail_triage set llm_tried=? where account_id=? and msg_id=?", (to, account_id, mid))

    # ---- per-account sync state
    @dbcall
    def sync_get(self, account_id: str) -> dict | None:
        r = self.st.conn.execute("select * from mail_sync where account_id=?", (account_id,)).fetchone()
        return dict(r) if r else None

    @dbcall
    def sync_set(self, account_id: str, **fields) -> None:
        bad = set(fields) - _SYNC_FIELDS
        if bad:
            raise ValueError(f"cannot set {sorted(bad)}")
        with self.st.conn:
            self.st.conn.execute("insert or ignore into mail_sync(account_id) values(?)", (account_id,))
            if fields:
                sets = ",".join(f"{k}=?" for k in fields)
                self.st.conn.execute(f"update mail_sync set {sets} where account_id=?", (*fields.values(), account_id))
