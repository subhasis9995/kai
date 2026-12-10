"""Append-only audit trail (A-X3). Stores names/sizes/counts, never argument values or message text.
A failed audit write is logged and swallowed: it must never fail the action it describes."""
import datetime
import json
import logging

from .log import get_cid
from .store import dbcall

log = logging.getLogger("kai.audit")

SCHEMA = """
create table if not exists audit(
  id integer primary key autoincrement, ts text not null, actor text not null, action text not null,
  target text not null default '', outcome text not null default 'ok', error_code text,
  latency_ms integer, cid text, meta text);
create index if not exists audit_ts on audit(ts);
"""


def _clean(meta):
    out = {}
    for k, v in (meta or {}).items():
        if isinstance(v, (bool, int, float)):
            out[str(k)[:40]] = v
        elif isinstance(v, str) and len(v) <= 40 and not any(s in str(k).lower() for s in ("pass", "secret", "token", "key")):
            out[str(k)[:40]] = v
    return out


class Audit:
    def __init__(self, store):
        self.st = store
        store.conn.executescript(SCHEMA)

    @dbcall
    def record(self, actor, action, target="", outcome="ok", error_code=None, latency_ms=None, meta=None):
        try:
            with self.st.conn:
                self.st.conn.execute(
                    "insert into audit(ts,actor,action,target,outcome,error_code,latency_ms,cid,meta) values(?,?,?,?,?,?,?,?,?)",
                    (datetime.datetime.now(datetime.UTC).isoformat(), actor, action, str(target)[:120],
                     outcome, error_code, None if latency_ms is None else int(latency_ms), get_cid(),
                     json.dumps(_clean(meta))))
        except Exception:  # noqa: BLE001 - by design (A-X3)
            log.warning("audit write failed for %s", action, exc_info=True)

    @dbcall
    def query(self, action=None, outcome=None, actor=None, limit=200):
        q, a = "select * from audit where 1=1", []
        for col, v in (("action", action), ("outcome", outcome), ("actor", actor)):
            if v:
                q += f" and {col}=?"
                a.append(v)
        rows = self.st.conn.execute(q + " order by id desc limit ?", (*a, limit)).fetchall()
        return [{**dict(r), "meta": json.loads(r["meta"] or "{}")} for r in rows]

    @dbcall
    def purge(self, days=180) -> int:
        cut = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=days)).isoformat()
        with self.st.conn:
            return self.st.conn.execute("delete from audit where ts<?", (cut,)).rowcount

