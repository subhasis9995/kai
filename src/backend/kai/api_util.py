"""API-layer glue: `A(obj).method(...)` awaits any collaborator method whether it is sync (runs on the blocking pool),
`@aio.dual` or `async def`, so route handlers are `async def` and never block the loop regardless of migration state."""
from __future__ import annotations

from typing import Any

from . import aio
from .xcall import xcall


class A:
    """Awaitable view: `await A(audit).record(...)`, `await A(h.reviews).pending()`."""
    __slots__ = ("_o",)

    def __init__(self, obj: Any):
        self._o = obj

    def __getattr__(self, name: str):
        fn = getattr(self._o, name)
        if not callable(fn):
            raise TypeError(f"{name} is not callable; read the attribute directly")

        async def call(*a: Any, **k: Any):
            return await xcall(fn, *a, **k)
        return call


async def get(obj: Any, name: str) -> Any:
    """Read a (possibly blocking) property off the loop."""
    return await aio.run_blocking(getattr, obj, name)
