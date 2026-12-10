"""Resource management: keep only the models that are needed in (V)RAM, free the rest, and run housekeeping.

* Single-resident policy (default; the GPU has 6 GB): before a local model is used, every OTHER model on either engine
  (Ollama or llama-server) is unloaded first, so switching roles/models never leaves the old one holding VRAM.
  The embeddings model is small and protected.
* Idle models are unloaded after `idle_minutes`; models no role uses any more are freed when roles change.
* Janitor: periodic housekeeping steps (idle unload, whisper unload, audit retention, gc), each isolated."""
import asyncio
import datetime
import inspect
import logging
import time
import weakref

from . import aio
from .llm import acall, aw

log = logging.getLogger("kai.resources")
ENGINES = ("ollama", "local")


def _norm(m: str) -> str:
    return m[:-7] if m.endswith(":latest") else m


class ModelResources:
    """Public methods are `@aio.dual`: await them from async code; legacy sync threads block until done."""

    def __init__(self, mc, audit=None, clock=time.monotonic, idle_minutes=10, single_resident=True, cache_s=3.0):
        self.mc, self.audit, self.clock = mc, audit, clock
        self.idle_s, self.single, self.cache_s = idle_minutes * 60, single_resident, cache_s
        self.last_used, self._checked = {}, (None, -1e9)
        self._locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()

    def _lock(self) -> asyncio.Lock:
        """One lock per running loop (never created in __init__: tests use several loops)."""
        loop = asyncio.get_running_loop()
        lk = self._locks.get(loop)
        if lk is None:
            lk = self._locks[loop] = asyncio.Lock()
        return lk

    # --------------------------------------------------------------- inventory
    async def _resident(self) -> list[tuple]:
        out = []
        for pid in ENGINES:
            try:
                prov = self.mc.provider(pid)
                if pid == "ollama":
                    out += [(pid, _norm(m["name"])) for m in await aw(prov.ps())]
                else:
                    st = await aw(prov.server.status())
                    if st.get("running") and st.get("model"):
                        out.append((pid, _norm(st["model"])))
            except Exception:  # noqa: BLE001 - engine down / not installed: nothing resident there
                log.debug("resident check failed for %s", pid, exc_info=True)
        return out

    @aio.dual
    async def resident(self) -> list[tuple]:
        return await self._resident()

    def _roles(self):
        return {(v["provider"], _norm(v["model"])) for v in self.mc.roles().values() if v["provider"] in ENGINES}

    def protected(self):
        try:
            v = self.mc.roles()["embeddings"]
            return (v["provider"], _norm(v["model"]))
        except Exception:  # noqa: BLE001
            return None

    # ------------------------------------------------------------------ unload
    async def _unload(self, r, reason):
        pid, model = r
        try:
            await aw(self.mc.provider(pid).unload(model))
            self.last_used.pop(r, None)
            if self.audit:
                self.audit.record("system", "model.unload", f"{pid}", "ok", None, None, {"reason": reason})
            log.info("unloaded %s:%s (%s)", pid, model, reason)
        except Exception as e:  # noqa: BLE001 - never let cleanup break a call (CancelledError still propagates)
            log.warning("unload %s:%s failed: %s", pid, model, type(e).__name__)
            if self.audit:
                self.audit.record("system", "model.unload", f"{pid}", "fail", "PROVIDER_DOWN", None, {"reason": reason})

    @aio.dual
    async def before_use(self, pid, model):
        """Called right before a local model call: free everything else first (single-resident policy)."""
        if pid not in ENGINES:
            return
        key = (pid, _norm(model))
        async with self._lock():
            now = self.clock()
            self.last_used[key] = now
            if not self.single or (self._checked[0] == key and now - self._checked[1] < self.cache_s):
                return
            keep, prot = key, self.protected()
            for r in await self._resident():
                if r != keep and r != prot:
                    await self._unload(r, "switch")
            self._checked = (key, now)

    @aio.dual
    async def free_unneeded(self):
        """After a role change: unload resident models that no role uses any more."""
        async with self._lock():
            wanted = self._roles()
            for r in await self._resident():
                if r not in wanted:
                    await self._unload(r, "unused")
            self._checked = (None, -1e9)

    @aio.dual
    async def free_idle(self):
        async with self._lock():
            now, prot = self.clock(), self.protected()
            for r in await self._resident():
                if r == prot:
                    continue
                seen = self.last_used.setdefault(r, now)  # unknown model: start its idle timer now
                if now - seen >= self.idle_s:
                    await self._unload(r, "idle")

    @aio.dual
    async def unload_all(self):
        async with self._lock():
            for r in await self._resident():
                await self._unload(r, "shutdown")
            self._checked = (None, -1e9)

    @aio.dual
    async def status(self) -> dict:
        return {"resident": [f"{p}:{m}" for p, m in await self._resident()], "single_resident": self.single,
                "idle_minutes": self.idle_s // 60}


class Janitor:
    """Periodic housekeeping; every step is isolated so one failure never stops the rest.

    Async API: `await janitor.start(interval)` spawns one supervised periodic task, `await janitor.stop()` ends it.
    Steps may be sync (run off the loop) or async. Legacy: `loop(stop, sleeper, interval)` still works from a thread."""

    def __init__(self, today=None):
        self.steps, self._done, self.today = [], {}, today or datetime.date.today
        self._sup = aio.TaskSupervisor("janitor")
        self._stop_evt: asyncio.Event | None = None

    def add(self, name, fn, daily=False):
        self.steps.append((name, fn, daily))

    @aio.dual
    async def tick(self) -> dict:
        out = {}
        for name, fn, daily in self.steps:
            if daily and self._done.get(name) == self.today():
                continue
            try:
                await acall(fn)
                out[name] = True
                if daily:
                    self._done[name] = self.today()
            except Exception:  # noqa: BLE001 - isolated step; CancelledError propagates
                log.warning("janitor step %s failed", name, exc_info=True)
                out[name] = False
        return out

    @aio.dual
    async def start(self, interval: float = 60) -> None:
        """Run `tick` every `interval` seconds in a supervised task (idempotent)."""
        if self._sup.running:
            return
        self._stop_evt = asyncio.Event()
        self._sup.spawn(aio.periodic(self.tick, interval, stop=self._stop_evt, name="janitor"), "janitor")

    @aio.dual
    async def stop(self) -> None:
        """Stop the periodic task and wait for it to end."""
        if self._stop_evt is not None:
            self._stop_evt.set()
        await self._sup.cancel_all()

    @aio.dual
    async def loop(self, stop=lambda: False, sleeper=None, interval=60):
        """Legacy loop: tick until `stop()` is true. A sync `sleeper` (e.g. Event.wait) runs off the loop."""
        while not stop():
            await self.tick()
            if stop():
                break
            if sleeper is None:
                await asyncio.sleep(interval)
            elif inspect.iscoroutinefunction(sleeper):
                await sleeper(interval)
            else:
                await aio.run_blocking(sleeper, interval)
