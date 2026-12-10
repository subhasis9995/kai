"""Slice-D glue for the async migration: call code we do not own (sync, `@aio.dual`, or already async) from async code
without blocking the loop, and turn sync store-backed handlers into `async def` routes.

Temporary in spirit like `aio.dual`: once every collaborator is async-native, `xcall(fn, ...)` collapses to `await fn(...)`.
"""
from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any

from . import aio


def is_async_callable(fn: Callable[..., Any]) -> bool:
    return inspect.iscoroutinefunction(fn) or bool(getattr(fn, "__dual__", False))


async def xcall(fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    """Call `fn` and return its result. Coroutine functions / `@aio.dual` callables are awaited on this loop; plain sync
    callables run on the sanctioned blocking executor so they never stall the loop. Cancellation propagates."""
    if is_async_callable(fn):
        res = fn(*args, **kwargs)
    else:
        res = await aio.run_blocking(fn, *args, **kwargs)
    if inspect.isawaitable(res):
        res = await res
    return res


def offload(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Turn a sync (sqlite/disk-backed) function into an `async def` with the same signature, running it on the blocking
    executor. Used for FastAPI route bodies that only touch the store; FastAPI sees a coroutine function."""
    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        return await aio.run_blocking(fn, *args, **kwargs)
    return wrapper


_END = object()


async def aiter_any(source: Any):
    """Iterate a stream of unknown flavour without blocking the loop: an async iterable is used as is; a sync iterator or
    generator is advanced on the blocking executor one item at a time and closed (also off-loop) when we stop early."""
    if hasattr(source, "__aiter__"):
        agen = source.__aiter__()
        try:
            async for item in agen:
                yield item
        finally:
            close = getattr(agen, "aclose", None)
            if close is not None:
                await close()
        return
    it = iter(source)
    try:
        while True:
            item = await aio.run_blocking(next, it, _END)
            if item is _END:
                return
            yield item
    finally:
        close = getattr(it, "close", None)
        if close is not None:
            await aio.run_blocking(close)
