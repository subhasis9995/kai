"""Background model downloads. One supervised asyncio task per pull; progress aggregated across layers; cancel cancels
the task and closes the stream (Ollama keeps partial layers, so pulling again resumes)."""
from __future__ import annotations

import asyncio
import datetime
import logging
import re
import threading
import time
import uuid

from . import aio

log = logging.getLogger("kai.downloads")


_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$")


def _now():
    return datetime.datetime.now(datetime.UTC).isoformat()


class JobManager:
    def __init__(self, provider_factory, keep: int = 50):
        self._factory, self._keep = provider_factory, keep
        self._jobs: dict[str, dict] = {}
        self._order: list[str] = []
        self._cancel: dict[str, threading.Event] = {}
        self._done: dict[str, threading.Event] = {}
        self._layers: dict[str, dict] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._lock = threading.RLock()   # tiny non-awaiting critical sections on shared job state
        self._sup = aio.TaskSupervisor("downloads")

    # ------------------------------------------------------------------ api
    @aio.dual
    async def start(self, model: str, provider: str = "ollama") -> dict:
        """Begin a pull (or return the running job for the same model). Returns immediately; the task is supervised."""
        model = (model or "").strip()
        if not _MODEL.match(model) or ".." in model:
            raise ValueError(f"invalid model name: {model!r}")
        with self._lock:
            for jid in self._order:
                j = self._jobs[jid]
                if j["model"] == model and j["provider"] == provider and j["status"] == "running":
                    return dict(j)
            jid = uuid.uuid4().hex[:10]
            job = {"id": jid, "model": model, "provider": provider, "status": "running", "completed": 0, "total": 0,
                   "pct": 0, "message": "starting", "error": None, "started_at": _now(), "finished_at": None}
            self._jobs[jid], self._cancel[jid], self._done[jid], self._layers[jid] = job, threading.Event(), threading.Event(), {}
            self._order.insert(0, jid)
            self._trim()
        self._tasks[jid] = self._sup.spawn(self._run(jid), name=f"pull-{model}")
        return dict(job)

    def get(self, jid: str):
        with self._lock:
            j = self._jobs.get(jid)
            return dict(j) if j else None

    def list(self) -> list[dict]:
        with self._lock:
            return [dict(self._jobs[i]) for i in self._order]

    def cancel(self, jid: str) -> bool:
        with self._lock:
            j = self._jobs.get(jid)
            if not j or j["status"] != "running":
                return False
            self._cancel[jid].set()
            t = self._tasks.get(jid)
        if t is not None and not t.done():
            try:
                t.get_loop().call_soon_threadsafe(t.cancel)      # also unblocks a stalled stream
            except RuntimeError:                                 # loop already closed
                pass
        return True

    @aio.dual
    async def wait(self, jid: str, timeout: float = 30) -> bool:  # noqa: ASYNC109 - explicit per-call deadline is part of the API
        """True once the job finished. Polls a thread-safe flag so it works from any loop; cancellation propagates."""
        ev = self._done.get(jid)
        if ev is None:
            return False
        end = time.monotonic() + timeout
        while not ev.is_set():
            if time.monotonic() >= end:
                return False
            await asyncio.sleep(0.01)
        return True

    async def aclose(self) -> None:
        """Cancel every running pull (shutdown)."""
        await self._sup.cancel_all()

    # ------------------------------------------------------------- internals
    def _trim(self):
        while len(self._order) > self._keep:
            old = next((i for i in reversed(self._order) if self._jobs[i]["status"] != "running"), None)
            if old is None:
                return
            self._order.remove(old)
            for d in (self._jobs, self._cancel, self._done, self._layers, self._tasks):
                d.pop(old, None)

    def _update(self, jid, **kw):
        with self._lock:
            self._jobs[jid].update(kw)

    def _progress(self, jid, ev):
        layers = self._layers[jid]
        if ev.get("digest") and ev.get("total"):
            layers[ev["digest"]] = (ev["total"], ev.get("completed", 0))
        total = sum(t for t, _ in layers.values())
        done = sum(c for _, c in layers.values())
        self._update(jid, message=ev.get("status", ""), completed=done, total=total,
                     pct=int(100 * done / total) if total else 0)

    async def _events(self, gen):
        """Iterate a provider stream that may be async (native / dual_stream) or a legacy sync generator."""
        if hasattr(gen, "__aiter__"):
            async for ev in gen:
                yield ev
            return
        it = iter(gen)
        end = object()
        while True:
            ev = await aio.run_blocking(next, it, end)
            if ev is end:
                return
            yield ev

    async def _close(self, gen) -> None:
        try:
            if hasattr(gen, "aclose"):
                await gen.aclose()
            elif hasattr(gen, "close"):
                await aio.run_blocking(gen.close)
        except Exception:  # noqa: BLE001 - closing a broken stream must not mask the job result
            log.debug("closing pull stream failed", exc_info=True)

    async def _run(self, jid):
        job = self._jobs[jid]
        gen = None
        try:
            gen = self._factory(job["provider"]).pull(job["model"])
            if asyncio.iscoroutine(gen):
                gen = await gen
            async for ev in self._events(gen):
                if self._cancel[jid].is_set():
                    self._update(jid, status="cancelled", message="cancelled")
                    return
                self._progress(jid, ev)
            if self._cancel[jid].is_set():
                self._update(jid, status="cancelled", message="cancelled")
            else:
                self._update(jid, status="done", message="success", pct=100)
        except asyncio.CancelledError:
            self._update(jid, status="cancelled", message="cancelled")
            raise
        except Exception as e:  # noqa: BLE001 - provider errors / unsupported provider / unknown provider id
            log.warning("download job %s failed: %s", jid, type(e).__name__, exc_info=True)
            self._update(jid, status="error", error=str(e), message="failed")
        finally:
            if gen is not None:
                await asyncio.shield(self._close(gen))
            self._update(jid, finished_at=_now())
            self._done[jid].set()
