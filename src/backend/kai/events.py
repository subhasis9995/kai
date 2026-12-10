"""Event bus + SSE (/api/events): pushes job state, notifications, resident models and task progress to the UI,
replacing polling. Publishers never block: slow clients drop old events. Subscribers are released when the client leaves."""
from __future__ import annotations

import asyncio
import collections
import itertools
import json
import logging
import queue
import threading

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from . import aio
from .xcall import xcall

log = logging.getLogger("kai.events")


class EventBus:
    """Subscribers are `asyncio.Queue`s owned by the loop that subscribed (or `queue.Queue` if subscribed off-loop).
    `publish` is callable from any thread and never blocks: same-loop callers enqueue directly, other threads hop via `call_soon_threadsafe`."""

    ONE_SHOT = ("notification",)   # shown once when they happen; kept in the Inbox, never replayed

    def __init__(self, history=50, queue_size=100):
        self._subs: list[tuple[asyncio.Queue | queue.Queue, asyncio.AbstractEventLoop | None]] = []
        self._lock = threading.Lock()
        self._hist, self._ids, self.queue_size = collections.deque(maxlen=history), itertools.count(1), queue_size

    @staticmethod
    def _offer(q: asyncio.Queue | queue.Queue, ev: dict) -> None:
        if isinstance(q, queue.Queue):
            try:
                q.put_nowait(ev)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(ev)
                except (queue.Empty, queue.Full):
                    pass
            return
        try:
            q.put_nowait(ev)
        except asyncio.QueueFull:  # slow client: drop its oldest event, keep the newest
            try:
                q.get_nowait()
                q.put_nowait(ev)
            except (asyncio.QueueEmpty, asyncio.QueueFull):
                pass

    def publish(self, type_, data):
        ev = {"id": next(self._ids), "type": type_, "data": data}
        with self._lock:
            self._hist.append(ev)
            subs = list(self._subs)
        try:
            here = asyncio.get_running_loop()
        except RuntimeError:
            here = None
        for q, loop in subs:
            if loop is None or loop is here:
                self._offer(q, ev)
                continue
            try:
                loop.call_soon_threadsafe(self._offer, q, ev)
            except RuntimeError:  # that loop is closed: its subscriber can never read again
                self.unsubscribe(q)
        return ev

    def subscribe(self, replay=False) -> asyncio.Queue | queue.Queue:
        """Register a subscriber for the running loop or a sync queue if no loop. Caller must `unsubscribe`."""
        try:
            loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
            q: asyncio.Queue | queue.Queue = asyncio.Queue(maxsize=self.queue_size)
        except RuntimeError:
            loop = None
            q = queue.Queue(maxsize=self.queue_size)
        with self._lock:
            if replay:   # state snapshots only: an old notification replayed on reload would pop up again as if new
                for ev in self._hist:
                    if ev["type"] not in self.ONE_SHOT:
                        self._offer(q, ev)
            self._subs.append((q, loop))
        return q

    def unsubscribe(self, q):
        with self._lock:
            self._subs = [(x, lp) for x, lp in self._subs if x is not q]

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subs)

    def recent(self) -> list:
        with self._lock:
            return list(self._hist)


def sse_format(ev: dict) -> str:
    return f"id: {ev['id']}\nevent: {ev['type']}\ndata: {json.dumps(ev['data'], default=str)}\n\n"


class EventPump:
    """Polls cheap in-process snapshots (jobs, models, tasks...) and publishes an event only when one changed."""

    def __init__(self, bus, sources: dict):
        self.bus, self.sources, self._last = bus, sources, {}

    @aio.dual
    async def tick(self):
        """One pass over every source. Sync sources run off-loop; one failing source never stops the others."""
        for name, fn in self.sources.items():
            try:
                snap = await xcall(fn)
                key = json.dumps(snap, sort_keys=True, default=str)
            except Exception:  # noqa: BLE001 - one broken source never stops the others
                log.debug("event source %s failed", name, exc_info=True)
                continue
            if self._last.get(name) != key:
                self._last[name] = key
                self.bus.publish(name, snap)

    async def loop(self, stop: asyncio.Event | None = None, interval=2, sleep=None):
        """Run until `stop` is set or the task is cancelled. `sleep` (async) is injectable for deterministic tests."""
        if sleep is None:
            await aio.periodic(self.tick, interval, stop=stop, name="event-pump")
            return
        while stop is None or not stop.is_set():
            await self.tick()
            await sleep(interval)


async def event_stream(bus, stop_event, heartbeat=15):
    """SSE body async generator: replay recent events, then live ones; keep-alive comments; always unsubscribes.
    Ends when `stop_event` (threading.Event or asyncio.Event) is set; `aclose()` at any yield is safe."""
    q = bus.subscribe(replay=True)
    slice_s = min(heartbeat, 0.25)
    waited = 0.0
    try:
        while not stop_event.is_set():
            try:
                ev = await asyncio.wait_for(q.get(), slice_s)
            except TimeoutError:
                waited += slice_s
                if waited >= heartbeat:
                    waited = 0.0
                    yield ": keep-alive\n\n"  # also detects a departed client (write fails -> generator closed)
                continue
            waited = 0.0
            yield sse_format(ev)
    finally:
        bus.unsubscribe(q)


def make_events_api(bus, stop_event, heartbeat=15):
    r = APIRouter()

    @r.get("/api/events")
    async def events():
        return StreamingResponse(event_stream(bus, stop_event, heartbeat), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return r
