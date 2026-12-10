"""Pluggable delivery sinks (A-X10): in-app card, tray toast, Telegram, voice... One failing sink never blocks others."""
import datetime
import inspect
import logging

from fastapi import APIRouter
from pydantic import BaseModel

from . import aio
from .store import dbcall

log = logging.getLogger("kai.notify")


class Notifier:
    def __init__(self, audit):
        self.audit, self.sinks = audit, {}

    def add(self, name, fn):
        self.sinks[name] = fn

    @aio.dual
    async def notify(self, title, body, kind="info", **extra) -> dict:
        """Deliver to every sink (sync or async callables); one failing sink never blocks the others.
        Cancellation propagates."""
        msg = {"title": title, "body": body, "kind": kind, **extra}
        out = {}
        for name, fn in list(self.sinks.items()):
            try:
                r = fn(msg)
                if inspect.isawaitable(r):
                    await r
                out[name] = True
                self.audit.record("system", "notify.send", name, meta={"kind": kind})
            except Exception as ex:  # noqa: BLE001 - isolate sinks
                log.warning("sink %s failed: %s", name, type(ex).__name__)
                out[name] = False
                self.audit.record("system", "notify.send", name, "fail", "PROVIDER_DOWN", meta={"kind": kind})
        return out


SCHEMA = """
create table if not exists outbox(
  id integer primary key autoincrement, ts text not null, title text not null, body text not null default '',
  kind text not null default 'info', delivered integer not null default 0);
"""


class Outbox:
    """Cross-process toast queue: the web/scheduler process writes, the desktop shell polls and shows a Windows toast."""

    def __init__(self, store, keep=50):
        self._now = lambda: datetime.datetime.now(datetime.UTC).isoformat()
        self.st, self.keep = store, keep
        store.conn.executescript(SCHEMA)

    @dbcall
    def sink(self, msg):
        with self.st.conn:
            self.st.conn.execute("insert into outbox(ts,title,body,kind) values(?,?,?,?)",
                                 (self._now(), str(msg["title"])[:120], str(msg.get("body", ""))[:400], msg.get("kind", "info")))
            self.st.conn.execute("delete from outbox where id <= (select max(id) from outbox) - ?", (self.keep,))

    @dbcall
    def muted(self) -> bool:
        return bool(self.st.get_setting("notify.muted", False))

    @dbcall
    def set_muted(self, v: bool):
        self.st.set_setting("notify.muted", bool(v))

    @dbcall
    def pending(self) -> list[dict]:
        rows = self.st.conn.execute("select * from outbox where delivered=0 order by id").fetchall()
        if rows:
            with self.st.conn:
                self.st.conn.execute("update outbox set delivered=1 where delivered=0")
        return [] if self.muted() else [dict(r) for r in rows]


def make_outbox_api(outbox, store):
    class Flag(BaseModel):
        value: bool = True

    r = APIRouter()

    @r.get("/api/notify/pending")
    def pending():
        return {"items": outbox.pending()}

    @r.put("/api/notify/mute")
    def mute(f: Flag):
        outbox.set_muted(f.value)
        return {"muted": outbox.muted()}

    @r.get("/api/notify/mute")
    def get_mute():
        return {"muted": outbox.muted()}

    return r
