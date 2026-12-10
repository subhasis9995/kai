"""Action receipts (A-T5) + undo handles (A-T6). One row per executed tool call with a side effect."""
from __future__ import annotations

import datetime
import json
import logging
import uuid

from .store import dbcall

log = logging.getLogger("kai.receipts")

SCHEMA = """
create table if not exists receipt(
  id text primary key, ts text not null, tool text not null, risk text not null, outcome text not null,
  task_id integer, review_id text, summary text not null default '', provider_id text,
  latency_ms integer, undo text, undone integer not null default 0, idem text);
create index if not exists receipt_ts on receipt(ts);
create unique index if not exists receipt_idem on receipt(idem) where idem is not null and outcome in ('ok','uncertain');
"""


class Receipts:
    def __init__(self, store):
        self.st = store
        store.conn.executescript(SCHEMA)

    @dbcall
    def record(self, tool, risk, outcome, *, task_id=None, review_id=None, summary="", provider_id=None,
               latency_ms=None, undo=None, idem=None) -> dict:
        rid = uuid.uuid4().hex[:16]
        with self.st.conn:
            self.st.conn.execute(
                "insert into receipt(id,ts,tool,risk,outcome,task_id,review_id,summary,provider_id,latency_ms,undo,idem)"
                " values(?,?,?,?,?,?,?,?,?,?,?,?)",
                (rid, datetime.datetime.now(datetime.UTC).isoformat(), tool, str(risk), outcome, task_id,
                 review_id, str(summary)[:300], provider_id, None if latency_ms is None else int(latency_ms),
                 json.dumps(undo) if undo else None, idem))
        return self.get(rid)

    @dbcall
    def seen(self, idem: str) -> bool:
        return self.st.conn.execute(
            "select 1 from receipt where idem=? and outcome in ('ok','uncertain')", (idem,)).fetchone() is not None

    @dbcall
    def get(self, rid) -> dict:
        r = self.st.conn.execute("select * from receipt where id=?", (rid,)).fetchone()
        d = dict(r)
        d["undo"] = json.loads(d["undo"]) if d["undo"] else None
        return d

    @dbcall
    def list(self, limit=100, task_id=None) -> list[dict]:
        q, a = "select id from receipt", []
        if task_id is not None:
            q += " where task_id=?"
            a.append(task_id)
        return [self.get(r["id"]) for r in self.st.conn.execute(q + " order by ts desc limit ?", (*a, limit))]

    @dbcall
    def mark_undone(self, rid) -> bool:
        with self.st.conn:
            return self.st.conn.execute("update receipt set undone=1 where id=? and undone=0 and undo is not null",
                                        (rid,)).rowcount == 1
