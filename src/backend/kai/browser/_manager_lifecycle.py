"""BrowserManager mixin: Playwright/proxy startup and full shutdown (part of the A-BR1 split, see manager.py)."""
from __future__ import annotations

import asyncio
import logging
import shutil

from .. import aio
from . import manager as _m
from .egress import EgressProxy

log = logging.getLogger("kai.browser")


class _LifecycleMixin:
    async def _ensure(self):
        loop = asyncio.get_running_loop()
        if self._pw is not None and self._loop is loop:
            return
        if self._start_lock is None or getattr(self._start_lock, "_loop", None) is not loop:
            self._start_lock = asyncio.Lock()
        async with self._start_lock:
            if self._pw is not None and self._loop is loop:
                return
            if self._pw is not None:
                try:
                    await self._pw.stop()
                except Exception:  # noqa: BLE001, S110
                    pass
                self._pw = None
            if not self.sessions:  # leftovers of a crashed run: no live session can own an isolated profile now
                await aio.run_blocking(shutil.rmtree, self.root / "_isolated", True)
            from playwright.async_api import async_playwright  # noqa: PLC0415 - optional/heavy; browser process starts lazily
            proxy = await EgressProxy(self.guard).start()
            try:
                pw = await _m._within(async_playwright().start(), 60)
            except BaseException:
                await proxy.stop()
                raise
            self._proxy, self._pw, self._loop = proxy, pw, loop

    def grant_host(self, host: str):
        self.guard.allow_hosts.add(host.lower())

    @aio.dual
    async def close_all(self):
        """Close every session, stop Playwright and the egress proxy. Best effort; never raises for one bad session."""
        for sid in list(self.sessions):
            try:
                await self.close(sid)
            except Exception:  # noqa: BLE001 - best effort on shutdown
                log.warning("close failed for %s", sid, exc_info=True)
        pw, self._pw = self._pw, None
        self._loop = None
        self._start_lock = None
        if pw is not None:
            try:
                await _m._within(pw.stop(), 15)
            except Exception:  # noqa: BLE001
                log.warning("playwright stop failed", exc_info=True)
        proxy, self._proxy = self._proxy, None
        if proxy is not None:
            try:
                await proxy.stop()
            except Exception:  # noqa: BLE001
                log.warning("proxy stop failed", exc_info=True)
