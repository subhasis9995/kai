"""Worker: resume interrupted tasks, then run queued ones. One task's crash never stops the loop."""
import asyncio
import logging

from . import aio
from .llm import aw
from .log import event, new_cid

log = logging.getLogger("kai.worker")


class Worker:
    def __init__(self, store, orchestrator, poll=2.0, audit=None, sleep=asyncio.sleep):
        """`sleep` is an async callable (inject a fake for deterministic tests)."""
        self.st, self.orch, self.poll, self.audit, self.sleep = store, orchestrator, poll, audit, sleep

    async def _audit(self, action, target, outcome="ok", code=None):
        if self.audit:
            await aw(self.audit.record("system", action, target, outcome, code))

    @aio.dual
    async def process_once(self) -> int:
        n = 0
        new_cid("worker")
        try:
            n += len(await aw(self.orch.resume_all()))
        except Exception:  # noqa: BLE001 - keep the loop alive; failure is logged + audited (cancellation propagates)
            log.exception("resume_all failed")
            await self._audit("worker.resume", "all", "fail", "INTERNAL")
        rows = await self.st.atx(lambda cn: cn.execute("select id from task where status='Queued' order by id").fetchall())
        for (tid,) in rows:
            new_cid(f"task{tid}")
            try:
                event(log, logging.INFO, "task start", task=tid)
                await aw(self.orch.run(tid))
                await self._audit("task.run", f"#{tid}")
                n += 1
            except Exception:  # noqa: BLE001 - one task's crash never stops the loop
                log.exception("task %s crashed", tid)
                await self._audit("task.run", f"#{tid}", "fail", "INTERNAL")
        return n

    @aio.dual
    async def loop(self, stop=lambda: False):
        """Poll until `stop()` is true. Cancel the task to stop immediately (the current task run checkpoints)."""
        is_stopped = stop.is_set if hasattr(stop, "is_set") else stop
        while not is_stopped():
            await self.process_once()
            await self.sleep(self.poll)
