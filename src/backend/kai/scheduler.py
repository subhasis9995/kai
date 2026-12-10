"""Deterministic scheduler (A-S1, A-X8). No LLM decides when anything runs.

* Each job runs once per local day, at/after its time. If the PC was off at that time, it runs at the next tick
  after login (catch-up).
* State is persisted in `job`, so restarts never duplicate a run.
* A failing job is retried with growing back-off, then reported via `on_giveup` and left until tomorrow.
* One job crashing never blocks another; every run is logged and audited."""
import asyncio
import datetime
import logging
import threading
import time
from zoneinfo import ZoneInfo

from . import aio
from .errors import AppError, Conflict, NotFound, Result
from .log import event, new_cid
from .store import dbcall
from .xcall import xcall

log = logging.getLogger("kai.scheduler")

SCHEMA = """
create table if not exists job(
  name text primary key, enabled integer not null default 1, last_run_day text, last_status text, last_error text,
  last_run_at text, attempts integer not null default 0, attempts_day text, next_try_at text);
"""


def _utc_now():
    return datetime.datetime.now(datetime.UTC)


class Scheduler:
    def __init__(self, store, audit, profile, clock=_utc_now, retry_minutes=15, max_attempts=3):
        self.st, self.audit, self.profile, self.clock = store, audit, profile, clock
        self.retry, self.max_attempts = retry_minutes, max_attempts
        self.jobs, self.running, self._lock = {}, set(), threading.Lock()  # lock guards `running` only (tiny, never awaited under)
        self.sup = aio.TaskSupervisor("scheduler")
        store.conn.executescript(SCHEMA)

    def register(self, name, handler, at, on_giveup=None):
        """handler(day: date); at: 'HH:MM' or a callable returning it (e.g. follows the profile)."""
        self.jobs[name] = {"handler": handler, "at": at, "on_giveup": on_giveup}
        with self.st.conn:
            self.st.conn.execute("insert or ignore into job(name) values(?)", (name,))

    def _at(self, name):
        a = self.jobs[name]["at"]
        return a() if callable(a) else a

    def _row(self, name):
        return self.st.conn.execute("select * from job where name=?", (name,)).fetchone()

    def _local_now(self):
        return self.clock().astimezone(ZoneInfo(self.profile.get().timezone))

    @dbcall
    def set_enabled(self, name, enabled: bool):
        if name not in self.jobs:
            raise NotFound(f"Unknown job {name}.")
        with self.st.conn:
            self.st.conn.execute("update job set enabled=? where name=?", (int(enabled), name))
        self.audit.record("user", "job.enable" if enabled else "job.disable", name)

    # ------------------------------------------------------------------ running
    async def tick(self, background=False) -> list[str]:
        """Run every job that is due. Returns the names that completed successfully.
        background=True spawns each due job as a supervised task (used by the app loop) and returns [].
        Cancelling the caller cancels inline jobs; background jobs are cancelled by `stop()`."""
        now, ran = await aio.run_blocking(self._local_now), []
        today = now.date().isoformat()
        for name in list(self.jobs):
            row = await aio.run_blocking(self._row, name)
            if not row["enabled"] or row["last_run_day"] == today:
                continue
            hh, mm = map(int, self._at(name).split(":"))
            if (now.hour, now.minute) < (hh, mm):
                continue
            if row["attempts_day"] == today and row["next_try_at"] and self.clock().isoformat() < row["next_try_at"]:
                continue
            if not self._claim(name):  # a manual run is in progress
                continue
            if background:
                task = self.sup.spawn(self._bg(name, now.date()), name=f"job-{name}")
                task.add_done_callback(lambda _, n=name: self._release(n))
                continue
            try:
                ok = (await self._run(name, now.date(), scheduled=True)).ok
            finally:
                self._release(name)
            if ok:
                ran.append(name)
        return ran

    def _claim(self, name) -> bool:
        with self._lock:
            if name in self.running:
                return False
            self.running.add(name)
            return True

    def _release(self, name):
        with self._lock:
            self.running.discard(name)

    async def _bg(self, name, day):
        try:
            await self._run(name, day, scheduled=True)
        finally:
            self._release(name)

    async def run_now(self, name) -> Result:
        """Manual run (button / /brief): ignores the clock and today's done-mark. Never overlaps a running job."""
        if name not in self.jobs:
            raise NotFound(f"Unknown job {name}.")
        if not self._claim(name):
            return Result.failure(Conflict(f"{name} is already running."))
        try:
            return await self._run(name, (await aio.run_blocking(self._local_now)).date(), scheduled=False)
        finally:
            self._release(name)

    async def run_async(self, name) -> bool:
        """Start a manual run as a supervised background task (UI 'Refresh'). False if it is already running."""
        if name not in self.jobs:
            raise NotFound(f"Unknown job {name}.")
        if not self._claim(name):
            return False

        async def go():
            try:
                await self._run(name, (await aio.run_blocking(self._local_now)).date(), scheduled=False)
            finally:
                self._release(name)
        task = self.sup.spawn(go(), name=f"job-{name}")
        task.add_done_callback(lambda _, n=name: self._release(n))
        return True

    async def stop(self, grace: float = 5.0) -> None:
        """Cancel running background jobs and wait for them (no leaked tasks)."""
        await self.sup.cancel_all(grace)

    async def _run(self, name, day, scheduled) -> Result:
        new_cid(f"job-{name}")
        t0, err = time.monotonic(), None
        try:
            event(log, logging.INFO, "job start", job=name)
            await xcall(self.jobs[name]["handler"], day)
        except AppError as e:
            err = e
        except Exception as e:  # noqa: BLE001 - contain: one job must never take the scheduler down
            log.exception("job %s crashed", name)
            err = AppError("Job crashed.", cause=e)
        ms = (time.monotonic() - t0) * 1000
        actor = "scheduler" if scheduled else "user"
        if err is None:
            await aio.run_blocking(self._mark, name, day, "ok", None, True)
            self.audit.record(actor, "job.run", name, "ok", None, ms)
            return Result.success()
        self.audit.record(actor, "job.run", name, "fail", err.code, ms)
        log.warning("job %s failed: %s", name, err.code)
        if scheduled:
            await self._failed_attempt(name, day, err)
        return Result.failure(err)

    def _mark(self, name, day, status, code, reset=False):
        with self.st.conn:
            self.st.conn.execute(
                "update job set last_run_day=?, last_status=?, last_error=?, last_run_at=?, attempts=0, attempts_day=?, "
                "next_try_at=null where name=?", (day.isoformat(), status, code, self.clock().isoformat(), day.isoformat(), name))

    async def _failed_attempt(self, name, day, err):
        row = await aio.run_blocking(self._row, name)
        n = (row["attempts"] + 1) if row["attempts_day"] == day.isoformat() else 1
        if n >= self.max_attempts:
            await aio.run_blocking(self._mark, name, day, "fail", err.code)  # gave up for today
            cb = self.jobs[name]["on_giveup"]
            if cb:
                try:
                    await xcall(cb, name, err)
                except Exception:  # noqa: BLE001 - reporting must not raise
                    log.exception("on_giveup for %s failed", name)
            return
        nxt = self.clock() + datetime.timedelta(minutes=self.retry * n)
        await self.st.atx(lambda c: c.execute(
            "update job set attempts=?, attempts_day=?, next_try_at=?, last_status='fail', last_error=?, last_run_at=? where name=?",
            (n, day.isoformat(), nxt.isoformat(), err.code, self.clock().isoformat(), name)))

    @dbcall
    def status(self) -> list[dict]:
        out = []
        for name in self.jobs:
            r = self._row(name)
            out.append({"name": name, "at": self._at(name), "enabled": bool(r["enabled"]), "last_run_day": r["last_run_day"],
                        "last_status": r["last_status"], "last_error": r["last_error"], "last_run_at": r["last_run_at"],
                        "attempts": r["attempts"], "running": name in self.running})
        return out

    async def loop(self, stop: asyncio.Event | None = None, interval=30, sleep=None):
        """Tick until `stop` is set / cancelled; on exit, running background jobs are cancelled and reaped.
        `sleep` (async) is injectable for deterministic tests."""
        async def once():
            await self.tick(background=True)
        try:
            if sleep is None:
                await aio.periodic(once, interval, stop=stop, name="scheduler")
            else:
                while stop is None or not stop.is_set():
                    try:
                        await once()
                    except Exception:  # noqa: BLE001 - keep the loop alive
                        log.exception("scheduler tick failed")
                    await sleep(interval)
        finally:
            await asyncio.shield(self.stop())
