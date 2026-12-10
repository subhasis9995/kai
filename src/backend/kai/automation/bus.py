"""Durable event bus (A-RT2). Events are stored before delivery, de-duplicated by key, delivered at least once and
replayed after a crash. Handlers must therefore be idempotent (they get the event key)."""
import datetime
import json
import logging
import threading
import time

from .. import aio
from ..errors import Validation
from ..store import dbcall
from ..xcall import xcall

log = logging.getLogger("kai.automation.bus")
SCHEMA = """
create table if not exists auto_event(
  id integer primary key autoincrement, ts text not null, type text not null, key text not null unique,
  payload text not null default '{}', status text not null default 'pending', attempts integer not null default 0,
  error text not null default '', done_at text);
create index if not exists auto_event_status on auto_event(status);
create table if not exists auto_event_done(handler text not null, event_id integer not null, primary key(handler, event_id));
"""
TYPES = ("mail.arrived", "watch.fired", "time", "file.changed", "task.done", "calendar.soon")
MAX_ATTEMPTS = 5


def _now():
    return datetime.datetime.now(datetime.UTC).isoformat()


class AutoBus:
    def __init__(self, store, audit=None, sse=None):
        self.st, self.audit, self.sse = store, audit, sse
        self.handlers: dict[str, list[tuple[str, callable]]] = {}
        self._lock = threading.Lock()  # guards a running dispatch pass; taken non-blocking, never held across a wait for the lock
        store.conn.executescript(SCHEMA)

    def subscribe(self, event_type: str, name: str, fn):
        """`name` identifies the handler: an event is delivered to each named handler at most once (retried on failure)."""
        self.handlers.setdefault(event_type, []).append((name, fn))

    @dbcall
    def publish(self, event_type: str, payload: dict | None = None, key: str | None = None) -> dict | None:
        """Store an event. Returns None when an event with the same key already exists (dedupe)."""
        if event_type not in TYPES:
            raise Validation(f"unknown event type: {event_type}")
        key = key or f"{event_type}:{time.time_ns()}"
        try:
            with self.st.conn:
                cur = self.st.conn.execute("insert into auto_event(ts,type,key,payload) values(?,?,?,?)",
                                           (_now(), event_type, key, json.dumps(payload or {}, default=str)))
        except Exception:  # noqa: BLE001 - sqlite IntegrityError on the unique key = duplicate event
            return None
        if self.sse:
            self.sse.publish("auto_event", {"type": event_type, "key": key})
        return self.get(cur.lastrowid)

    @staticmethod
    def _hydrate(r) -> dict:
        d = dict(r)
        d["payload"] = json.loads(d["payload"])
        return d

    @dbcall
    def get(self, eid: int) -> dict:
        return self._hydrate(self.st.conn.execute("select * from auto_event where id=?", (eid,)).fetchone())

    @dbcall
    def pending(self, limit=100) -> list[dict]:
        return [self._hydrate(r) for r in self.st.conn.execute(
            "select * from auto_event where status='pending' order by id limit ?", (limit,))]

    async def dispatch(self, limit=100) -> int:
        """Deliver pending events (handlers may be sync, run off-loop, or async). Safe to call repeatedly and after a
        restart. A call that overlaps a running pass returns 0: that pass will pick the events up. Cancellation stops
        between handlers; undelivered events stay pending."""
        n = 0
        if not self._lock.acquire(blocking=False):
            return 0
        try:
            evs = await aio.run_blocking(self.pending, limit)
            if not evs:
                return 0
            ids = tuple(ev["id"] for ev in evs)
            placeholders = ",".join("?" * len(ids))
            done = await self.st.atx(lambda c: {(r["handler"], r["event_id"]) for r in
                c.execute(f"select handler, event_id from auto_event_done where event_id in ({placeholders})", ids)})  # noqa: S608 - placeholders are '?' only
            for ev in evs:
                ok = True
                for name, fn in self.handlers.get(ev["type"], []):
                    if (name, ev["id"]) in done:
                        continue
                    try:
                        await xcall(fn, ev)
                        await self.st.atx(lambda c, name=name, ev=ev: c.execute("insert or ignore into auto_event_done(handler,event_id) values(?,?)", (name, ev["id"])))
                    except Exception as e:  # noqa: BLE001 - one bad handler must not block the others or the bus
                        ok = False
                        log.warning("event handler %s failed for %s: %s", name, ev["type"], type(e).__name__, exc_info=True)
                        await self.st.atx(lambda c, e=e, ev=ev: c.execute("update auto_event set attempts=attempts+1, error=? where id=?", (str(e)[:120], ev["id"])))
                att = (await self.st.atx(lambda c, ev=ev: c.execute("select attempts from auto_event where id=?", (ev["id"],)).fetchone()))["attempts"]
                if ok or att >= MAX_ATTEMPTS:
                    await self.st.atx(lambda c, ok=ok, ev=ev: c.execute("update auto_event set status=?, done_at=? where id=?", ("done" if ok else "failed", _now(), ev["id"])))
                    n += 1
                    if not ok and self.audit:
                        self.audit.record("system", "event.failed", ev["type"], "fail", "INTERNAL", meta={"attempts": att})
        finally:
            self._lock.release()
        return n

    @dbcall
    def recent(self, limit=50) -> list[dict]:
        return [self._hydrate(r) for r in self.st.conn.execute("select * from auto_event order by id desc limit ?", (limit,))]

    @dbcall
    def purge(self, days=30) -> int:
        cut = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=days)).isoformat()
        with self.st.conn:
            return self.st.conn.execute("delete from auto_event where status!='pending' and ts<?", (cut,)).rowcount
