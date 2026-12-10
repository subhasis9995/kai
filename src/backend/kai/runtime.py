"""Application runtime: FastAPI lifespan (owns the loop hooks, background tasks, shared HTTP client, ordered shutdown)
and the event-loop exception handler (nothing fails silently)."""
from __future__ import annotations

import asyncio
import inspect
import logging
from contextlib import asynccontextmanager

from . import aio, net

log = logging.getLogger("kai.runtime")


def loop_exception_handler(loop: asyncio.AbstractEventLoop, context: dict) -> None:
    exc = context.get("exception")
    msg = context.get("message", "unhandled error in event loop")
    if isinstance(exc, asyncio.CancelledError):
        return
    if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)) and (
            "_call_connection_lost" in msg or "Proactor" in msg):
        # Windows asyncio reports a peer that closed first (a browser tab, a client) as an "error" while tearing the socket down: noise, not a fault
        log.debug("%s (%s)", msg, type(exc).__name__)
        return
    log.error("%s", msg, exc_info=exc if isinstance(exc, BaseException) else None,
              extra={"ctx": {"task": str(context.get("task") or context.get("future") or "")}})


def install_loop_handler(loop: asyncio.AbstractEventLoop | None = None) -> None:
    (loop or asyncio.get_running_loop()).set_exception_handler(loop_exception_handler)


@asynccontextmanager
async def lifespan(app):
    """Startup: register the app loop (bridge for legacy sync callers), exception handler, supervisor.
    Shutdown (reverse order): cancel background tasks, run registered shutdown hooks off-loop, close HTTP, flush logs."""
    loop = asyncio.get_running_loop()
    install_loop_handler(loop)
    aio.set_app_loop(loop)
    sup = getattr(app.state, "supervisor", None) or aio.TaskSupervisor("app")
    app.state.supervisor = sup
    for fn in getattr(app.state, "startup_hooks", []):
        r = fn()
        if inspect.isawaitable(r):
            await r
    try:
        yield
    finally:
        try:
            await sup.cancel_all(5)
            for fn in list(getattr(app.state, "shutdown_hooks", [])):
                try:
                    r = fn() if inspect.iscoroutinefunction(fn) else await aio.run_blocking(fn)
                    if inspect.isawaitable(r):
                        await r
                except Exception:  # noqa: BLE001 - one failing hook never blocks the rest of shutdown
                    log.exception("shutdown hook %s failed", getattr(fn, "__name__", fn))
            await net.aclose()
        finally:
            aio.set_app_loop(None)
