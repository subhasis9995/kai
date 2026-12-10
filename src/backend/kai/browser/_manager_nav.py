"""BrowserManager mixin: navigation and page perception - go/snapshot/read/screenshot (part of the A-BR1 split,
see manager.py)."""
from __future__ import annotations

import asyncio
import logging

from .. import aio
from ..errors import BlockedUrl, ProviderDown, Timeout, Validation
from . import manager as _m
from .manager import Session
from .snapshot import JS_ALIVE, JS_SNAPSHOT, format_snapshot

log = logging.getLogger("kai.browser")


BLANK_POLLS = (8, 0.5)   # (tries, seconds between): up to ~4 s for a page that has not rendered yet


def is_blank(snap: dict) -> bool:
    """No title, no controls and (almost) no text: the page has not rendered yet, or is blocked."""
    return not snap.get("elements") and not (snap.get("title") or "").strip() and len((snap.get("text") or "").strip()) < 20


class _NavigationMixin:
    async def _go(self, s: Session, url: str) -> dict:
        try:
            await s.page.goto(url, timeout=_m.NAV_TIMEOUT_MS, wait_until="domcontentloaded")
        except Exception as e:  # noqa: BLE001 - Playwright errors are classified by message
            msg = str(e)
            if "ERR_TUNNEL_CONNECTION_FAILED" in msg or "ERR_PROXY" in msg or "403" in msg:
                raise BlockedUrl("destination blocked by egress policy") from e
            if "Timeout" in msg:
                raise Timeout("page took too long to load") from e
            raise ProviderDown("could not load the page", msg.splitlines()[0][:150]) from e
        try:
            await s.page.wait_for_load_state("load", timeout=4000)
        except Exception:  # noqa: BLE001 - slow subresources are fine
            log.debug("load state not reached", exc_info=True)
        return {"id": s.id, "url": s.page.url, "title": await s.page.title(), "status": s.status}

    async def _nav(self, s: Session, url: str) -> dict:
        await self.guard.acheck_url(url)
        async with s.lock:
            r = await _m._within(self._go(s, url), 45)
        self._audit("browser.navigate", s.id, meta={"host": _m._host(r["url"])})
        await self._recheck_final(s, r["url"])
        return r

    async def _recheck_final(self, s, url):
        try:
            await self.guard.acheck_url(url)
        except BlockedUrl:
            async with s.lock:
                await _m._within(s.page.goto("about:blank"), 60)
            raise

    async def _history(self, s: Session, how: str) -> dict:
        before = s.page.url
        try:
            if how == "reload":
                await s.page.reload(timeout=_m.NAV_TIMEOUT_MS, wait_until="domcontentloaded")
            else:
                moved = await (s.page.go_back if how == "back" else s.page.go_forward)(
                    timeout=_m.NAV_TIMEOUT_MS, wait_until="domcontentloaded")
                if how == "back" and moved is not None and s.page.url.startswith("about:"):
                    # the tab's initial blank entry: not a real page, step forward again
                    await s.page.go_forward(timeout=_m.NAV_TIMEOUT_MS, wait_until="domcontentloaded")
                    moved = None
                if moved is None and (s.page.url == before or s.page.url.startswith("about:")):
                    return {"id": s.id, "url": before, "title": await s.page.title(), "navigated": False,
                            "note": f"no {'earlier' if how == 'back' else 'later'} page in this tab's history"}
        except Exception as e:  # noqa: BLE001 - Playwright errors are classified by message, as in _go
            msg = str(e)
            if "ERR_TUNNEL_CONNECTION_FAILED" in msg or "ERR_PROXY" in msg or "403" in msg:
                raise BlockedUrl("destination blocked by egress policy") from e
            if "Timeout" in msg:
                raise Timeout("page took too long to load") from e
            raise ProviderDown("could not load the page", msg.splitlines()[0][:150]) from e
        return {"id": s.id, "url": s.page.url, "title": await s.page.title(), "navigated": True}

    @aio.dual
    async def history(self, sid: str, how: str) -> dict:
        """back / forward / reload. The page we land on is re-checked by the egress guard like any navigation."""
        if how not in ("back", "forward", "reload"):
            raise Validation(f"unknown history action {how!r}", "Use back, forward or reload")
        s = self._get(sid)
        async with s.lock:
            r = await _m._within(self._history(s, how), 45)
        self._audit(f"browser.{how}", sid, meta={"host": _m._host(r["url"])})
        if r["navigated"]:
            await self._recheck_final(s, r["url"])
        return r

    @aio.dual
    async def navigate(self, sid: str, url: str) -> dict:
        return await self._nav(self._get(sid), url)

    @aio.dual
    async def snapshot(self, sid: str) -> dict:
        s = self._get(sid)
        async with s.lock:
            snap = await _m.evaluate_settled(s.page, JS_SNAPSHOT, s.ref_next)
            if is_blank(snap):   # not rendered yet (amazon.in is empty for ~3 s after load): give it a few seconds, then say so
                polls, wait = BLANK_POLLS
                for _ in range(polls):
                    await asyncio.sleep(wait)
                    snap = await _m.evaluate_settled(s.page, JS_SNAPSHOT, s.ref_next)
                    if not is_blank(snap):
                        break
                else:
                    snap = {**snap, "blank": True}
        s.elements = {e["ref"]: e for e in snap["elements"]}
        s.elements_nav, s.elements_page = s.nav_count, s.page
        s.ref_next = max(s.ref_next, int(snap.get("next") or 0))
        s.prev_snap = s.snaps.get(s.tab_id())
        s.snaps[s.tab_id()] = snap
        return snap

    def ref_cache_valid(self, sid: str) -> bool:
        """True while the last snapshot still describes the page the session is on (no navigation, same tab)."""
        s = self._get(sid)
        return s.elements_page is s.page and s.elements_nav == s.nav_count

    @aio.dual
    async def ref_check(self, sid: str, ref: str) -> str:
        """Why a ref can or cannot be acted on, without acting: `ok`, `page_changed` (navigated or tab switched since the
        snapshot), `unknown` (not in the latest snapshot) or `gone` (in the snapshot, but the element left the page)."""
        s = self._get(sid)
        if not self.ref_cache_valid(sid):
            return "page_changed"
        if ref not in s.elements:
            return "unknown"
        try:
            alive = await _m._within(s.page.evaluate(JS_ALIVE, ref), 10)
        except Exception:  # noqa: BLE001 - cannot tell (page busy/closing): let the real action report it
            return "ok"
        return "ok" if alive else "gone"

    @aio.dual
    async def snapshot_text(self, sid: str, max_text=6000) -> str:
        return format_snapshot(await self.snapshot(sid), max_text)

    @aio.dual
    async def read(self, sid: str) -> dict:
        snap = await self.snapshot(sid)
        text = snap["text"] or ""
        return {"url": snap["url"], "title": snap["title"], "text": text[:_m.MAX_TEXT], "truncated": len(text) > _m.MAX_TEXT}

    @aio.dual
    async def screenshot(self, sid: str, fmt="png", quality=60) -> bytes:
        s = self._get(sid)
        kw = {"type": "jpeg", "quality": quality} if fmt == "jpeg" else {"type": "png"}
        async with s.lock:
            return await _m._within(s.page.screenshot(**kw), 60)

    @aio.dual
    async def find_text(self, sid: str, needle: str) -> list[str]:
        text = (await self.read(sid))["text"]
        low, n, out, i = text.lower(), needle.lower(), [], 0
        while n and len(out) < 10 and (i := low.find(n, i)) >= 0:
            out.append(text[max(0, i - 60): i + len(needle) + 60].replace("\n", " "))
            i += len(n)
        return out
