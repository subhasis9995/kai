"""Shared async HTTP: one httpx.AsyncClient per event loop (connection pooling, keep-alive), created lazily and
closed on shutdown. Every call site passes or inherits an explicit timeout; there is no unbounded request."""
from __future__ import annotations

import asyncio
import logging
import weakref

import httpx

log = logging.getLogger("kai.net")

DEFAULT_TIMEOUT = httpx.Timeout(60.0, connect=5.0)
_LIMITS = httpx.Limits(max_connections=100, max_keepalive_connections=20, keepalive_expiry=30)
_clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = weakref.WeakKeyDictionary()


def client() -> httpx.AsyncClient:
    """The shared client for the running loop. Do not close it; `aclose()` does at shutdown."""
    loop = asyncio.get_running_loop()
    c = _clients.get(loop)
    if c is None or c.is_closed:
        c = httpx.AsyncClient(timeout=DEFAULT_TIMEOUT, limits=_LIMITS, follow_redirects=False)
        _clients[loop] = c
    return c


def new_client(**kw) -> httpx.AsyncClient:
    """A dedicated client (special headers/proxy/no-redirect policy). Owner must `await c.aclose()`."""
    kw.setdefault("timeout", DEFAULT_TIMEOUT)
    kw.setdefault("limits", _LIMITS)
    return httpx.AsyncClient(**kw)


async def aclose() -> None:
    """Close the running loop's shared client."""
    c = _clients.pop(asyncio.get_running_loop(), None)
    if c is not None and not c.is_closed:
        await c.aclose()
