"""Global Pause / kill switch (A-T9). Persisted so a restart does not silently resume a paused agent.
Long-running loops call `check()` at every tool boundary; the executor denies non-READ tools while paused."""
import asyncio
import datetime
import logging
import threading

from .errors import PolicyDenied

log = logging.getLogger("kai.killswitch")
KEY = "agent.paused"


class KillSwitch:
    def __init__(self, store=None, audit=None):
        self.st, self.audit = store, audit
        self._ev = threading.Event()
        # awaiters: (loop, future, wants_paused). Futures are resolved via call_soon_threadsafe, so pause()/resume() stay
        # sync + thread-safe while async code can await the transition without polling.
        self._waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Future, bool]] = []
        self._wlock = threading.Lock()
        self.reason = ""
        if store is not None:
            v = store.get_setting(KEY)
            if v and v.get("paused"):
                self._ev.set()
                self.reason = v.get("reason", "")

    @property
    def paused(self) -> bool:
        return self._ev.is_set()

    @staticmethod
    def _resolve(fut: asyncio.Future) -> None:
        if not fut.done():
            fut.set_result(True)

    def _notify(self) -> None:
        paused = self._ev.is_set()
        with self._wlock:
            ready = [w for w in self._waiters if w[2] == paused]
            self._waiters = [w for w in self._waiters if w[2] != paused]
        for loop, fut, _ in ready:
            try:
                loop.call_soon_threadsafe(self._resolve, fut)
            except RuntimeError:  # loop already closed: nobody is waiting any more
                pass

    async def _wait_state(self, want_paused: bool, within: float | None) -> bool:
        if self._ev.is_set() == want_paused:
            return True
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        entry = (loop, fut, want_paused)
        with self._wlock:
            self._waiters.append(entry)
        if self._ev.is_set() == want_paused:  # flipped between the check and the registration
            self._notify()
        try:
            await asyncio.wait_for(fut, within)
            return True
        except TimeoutError:
            return False
        finally:
            with self._wlock:
                if entry in self._waiters:
                    self._waiters.remove(entry)

    async def wait_resumed(self, within: float | None = None) -> bool:
        """Return True as soon as the agent is not paused (immediately if it is not), False if `within` seconds pass first."""
        return await self._wait_state(False, within)

    async def wait_paused(self, within: float | None = None) -> bool:
        """Return True as soon as the agent is paused, False if `within` seconds pass first."""
        return await self._wait_state(True, within)

    def pause(self, reason="user"):
        self._ev.set()
        self._notify()
        self.reason = reason
        self._persist()
        log.warning("agent paused: %s", reason)
        if self.audit:
            self.audit.record("user", "agent.pause", reason)

    def resume(self):
        self._ev.clear()
        self._notify()
        self.reason = ""
        self._persist()
        if self.audit:
            self.audit.record("user", "agent.resume", "")

    def check(self):
        """Raise at a tool boundary if paused (loops catch this and stop cleanly)."""
        if self.paused:
            raise PolicyDenied("agent paused", "Resume the agent to continue")

    def _persist(self):
        if self.st is not None:
            self.st.set_setting(KEY, {"paused": self.paused, "reason": self.reason,
                                      "ts": datetime.datetime.now(datetime.UTC).isoformat()})
