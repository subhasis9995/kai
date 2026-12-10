"""BrowserManager mixin: tabs within one session (X-B2). Popups and `target=_blank` are registered by `_adopt`; these
methods list, open, switch and close them. The active tab (`Session.page`) stays the default target of every tool."""
from __future__ import annotations

from .. import aio
from ..errors import NotFound, Validation
from . import manager as _m
from .manager import Session

MAX_TABS = 8


class _TabsMixin:
    @staticmethod
    def _tab(s: Session, tab_id: str):
        s.prune_tabs()
        page = s.tabs.get(tab_id)
        if page is None:
            raise NotFound(f"no tab {tab_id!r} in this session", "List the tabs first")
        return page

    @staticmethod
    async def _tab_info(s: Session, tid: str, page) -> dict:
        try:
            title = await page.title()
        except Exception:  # noqa: BLE001 - page vanished mid-listing
            title = ""
        return {"tab_id": tid, "url": page.url, "title": title, "active": page is s.page}

    @aio.dual
    async def tabs(self, sid: str) -> list[dict]:
        s = self._get(sid)
        async with s.lock:
            s.prune_tabs()
            return [await self._tab_info(s, tid, p) for tid, p in list(s.tabs.items())]

    @aio.dual
    async def tab_new(self, sid: str, url: str = "") -> dict:
        s = self._get(sid)
        if url:
            await self.guard.acheck_url(url)
        async with s.lock:
            s.prune_tabs()
            if len(s.tabs) >= MAX_TABS:
                raise Validation(f"{MAX_TABS} tabs are already open", "Close one first")
            page = await _m._within(s.ctx.new_page(), 30)
            self._wire(s, page)
            tid = s.add_tab(page)
            s.page = page
            if url:
                await _m._within(self._go(s, url), 45)
        self._audit("browser.tab_new", sid, meta={"host": _m._host(page.url)})
        if url:
            await self._recheck_final(s, page.url)
        async with s.lock:
            return await self._tab_info(s, tid, page)

    @aio.dual
    async def tab_switch(self, sid: str, tab_id: str) -> dict:
        s = self._get(sid)
        async with s.lock:
            page = self._tab(s, tab_id)
            s.page = page
            await _m._within(page.bring_to_front(), 30)
        await self._recheck_final(s, page.url)  # the egress guard applies to whichever tab is active
        async with s.lock:
            return await self._tab_info(s, tab_id, page)

    @aio.dual
    async def tab_close(self, sid: str, tab_id: str) -> dict:
        s = self._get(sid)
        async with s.lock:
            page = self._tab(s, tab_id)
            if len(s.tabs) == 1:
                raise Validation("cannot close the only tab", "Close the browser session instead")
            await _m._within(page.close(), 30)
            s.prune_tabs()
            if s.page is page:
                s.page = list(s.tabs.values())[-1]
            return {"id": sid, "closed": tab_id, "active": s.tab_id()}
