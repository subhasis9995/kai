"""BrowserManager mixin: click/type/press/select/hover/scroll/wait_for and raw takeover input (part of the A-BR1
split, see manager.py)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os

from .. import aio
from ..errors import NotFound, StaleRef, Timeout, Validation
from . import manager as _m
from .manager import Session
from .snapshot import JS_CAN_SCROLL, JS_FOCUS_CLEAR, JS_RECT, JS_SCROLL_Y, JS_SET_SELECT

log = logging.getLogger("kai.browser")


class _ActionsMixin:
    async def _rect(self, s: Session, ref: str) -> dict:
        r = await _m.evaluate_settled(s.page, JS_RECT, ref)
        if not r:
            raise StaleRef(f"element {ref} is gone (the page changed). Take a fresh browser_snapshot and use the new ref",
                           "Take a fresh snapshot and use the new reference")
        return r

    async def _click(self, s: Session, ref: str) -> dict:
        r = await self._rect(s, ref)
        before, n0 = s.page.url, s.nav_count
        s.dialog_evt.clear()
        el = s.elements.get(ref) or {}
        s.focus = dict(el) if el.get("role") in ("textbox", "combobox", "searchbox") else None
        click = asyncio.ensure_future(s.page.mouse.click(r["x"], r["y"]))
        opened = asyncio.ensure_future(s.dialog_evt.wait())
        done, _ = await asyncio.wait({click, opened}, return_when=asyncio.FIRST_COMPLETED)
        if click in done:
            opened.cancel()
            click.result()
        else:  # a JS dialog froze the page: report it now; the click finishes once the dialog is answered
            s.tasks.add(click)
            click.add_done_callback(s.tasks.discard)
            return {"id": s.id, "url": s.page.url, "title": "", "navigated": False, "dialog": dict(s.dialog_info or {})}
        await asyncio.sleep(0.35)  # lets a navigation start (and download/popup events arrive)
        try:
            await s.page.wait_for_load_state("domcontentloaded", timeout=2500)
        except Exception:  # noqa: BLE001 - click did not navigate
            log.debug("no navigation after click", exc_info=True)
        await self._settle_pages(s)
        return {"id": s.id, "url": s.page.url, "title": await s.page.title(),
                "navigated": s.page.url != before or s.nav_count != n0}

    @aio.dual
    async def click(self, sid: str, ref: str) -> dict:
        s = self._get(sid)
        async with self.write_lock(s), s.lock:
            out = await _m._within(self._click(s, ref), 60)
        self._audit("browser.click", sid, meta={"host": _m._host(out["url"])})
        if out["navigated"]:
            await self._recheck_final(s, out["url"])
        return out

    async def _type(self, s: Session, ref: str, text: str, clear: bool, submit: bool) -> dict:
        r = await self._rect(s, ref)
        await s.page.mouse.click(r["x"], r["y"])
        await _m.evaluate_settled(s.page, JS_FOCUS_CLEAR, [ref, clear])
        await s.page.keyboard.type(text, delay=0)
        s.focus = dict(s.elements.get(ref) or {}) or None
        if submit:
            await s.page.keyboard.press("Enter")
        return {"id": s.id, "typed": len(text)}

    @aio.dual
    async def type(self, sid: str, ref: str, text: str, clear=True, submit=False) -> dict:
        if len(text) > 10_000:
            raise Validation("text is too long (max 10,000 characters)")
        s = self._get(sid)
        async with self.write_lock(s), s.lock:
            out = await _m._within(self._type(s, ref, text, clear, submit), 60)
        self._audit("browser.type", sid, meta={"chars": len(text)})  # never the text (may be a secret)
        return out

    @aio.dual
    async def press(self, sid: str, key: str) -> dict:
        if key not in _m.KEYS:
            raise Validation(f"key not allowed: {key}", f"Allowed: {sorted(_m.KEYS)}")
        s = self._get(sid)
        async with self.write_lock(s), s.lock:
            await _m._within(s.page.keyboard.press(" " if key == "Space" else key), 60)
        s.focus = None   # a key press may move focus; the next Enter is judged without the old target
        return {"id": sid, "pressed": key}

    @aio.dual
    async def select(self, sid: str, ref: str, option: str) -> dict:
        s = self._get(sid)
        async with self.write_lock(s), s.lock:
            ok = await _m.evaluate_settled(s.page, JS_SET_SELECT, [ref, option])
        if not ok:
            raise Validation(f"option {option!r} not found on {ref}")
        return {"id": sid, "selected": option}

    @aio.dual
    async def drag(self, sid: str, ref_from: str, ref_to: str) -> dict:
        s = self._get(sid)
        async with self.write_lock(s), s.lock:
            async def go():
                a = await self._rect(s, ref_from)
                await s.page.mouse.move(a["x"], a["y"])
                await s.page.mouse.down()
                b = await self._rect(s, ref_to)  # scrolls the target into view while the button is held
                await s.page.mouse.move(b["x"], b["y"], steps=12)
                await s.page.mouse.up()
            await _m._within(go(), 60)
        return {"id": sid, "dragged": [ref_from, ref_to]}

    def _upload_path(self, path: str) -> str:
        real = os.path.realpath(os.path.expanduser(str(path)))
        for root in self.upload_roots:
            base = os.path.realpath(root)
            try:
                if os.path.commonpath([os.path.normcase(real), os.path.normcase(base)]) == os.path.normcase(base):
                    break
            except ValueError:  # different drives
                continue
        else:
            raise Validation("that file is not in an allowed upload folder", "Only files under the Documents/downloads folders can be uploaded")
        if not os.path.isfile(real) or os.path.getsize(real) > 25_000_000:
            raise Validation("upload needs an existing file of at most 25 MB")
        return real

    async def _element(self, s: Session, ref: str):
        h = await s.page.evaluate_handle("(r) => (window.__kk && window.__kk.els.get(r)) || null", ref)
        el = h.as_element()
        if el is None:
            raise StaleRef(f"element {ref} is gone (the page changed). Take a fresh browser_snapshot and use the new ref",
                           "Take a fresh snapshot and use the new reference")
        return el

    @aio.dual
    async def upload(self, sid: str, ref: str, path: str) -> dict:
        real = self._upload_path(path)
        s = self._get(sid)
        async with self.write_lock(s), s.lock:
            async def go():
                el = await self._element(s, ref)
                if not await el.evaluate("e => e.tagName === 'INPUT' && e.type === 'file'"):
                    raise Validation(f"{ref} is not a file input", "Pick the file input from a fresh snapshot")
                await el.set_input_files(real)
            await _m._within(go(), 60)
        self._audit("browser.upload", sid, meta={"file": os.path.basename(real)})
        return {"id": sid, "uploaded": os.path.basename(real)}

    @aio.dual
    async def element_screenshot(self, sid: str, ref: str) -> bytes:
        s = self._get(sid)
        async with s.lock:
            async def go():
                el = await self._element(s, ref)
                await el.scroll_into_view_if_needed()
                return await el.screenshot(type="png")
            return await _m._within(go(), 60)

    @aio.dual
    async def wait_idle(self, sid: str, seconds: float = 10) -> dict:
        s = self._get(sid)
        timeout = max(1.0, min(float(seconds), 30.0))
        try:
            async with s.lock:
                await _m._within(s.page.wait_for_load_state("networkidle", timeout=timeout * 1000), timeout + 5)
        except Exception:  # noqa: BLE001 - Playwright TimeoutError or our Timeout: the network never went quiet
            return {"id": sid, "idle": False}
        return {"id": sid, "idle": True}

    def logs(self, sid: str, which: str, limit: int = 50, clear: bool = False) -> list[str]:
        s = self._get(sid)
        buf = s.console if which == "console" else s.network
        out = list(buf)[-max(1, min(int(limit), _m.LOG_KEEP)):]
        if clear:
            buf.clear()
        return out

    @aio.dual
    async def evaluate(self, sid: str, expression: str) -> str:
        """Run JS in the page (HIGH risk, grant-gated by policy). The audit row keeps a hash and length, not the code."""
        s = self._get(sid)
        async with self.write_lock(s), s.lock:
            try:
                val = await _m._within(s.page.evaluate(expression), 30)
            except Timeout:
                raise
            except Exception as e:  # noqa: BLE001 - the page's own script error, reported as a clean typed failure
                raise Validation("the script failed in the page", str(e).splitlines()[0][:200]) from e
        self._audit("browser.evaluate_js", sid, meta={"host": _m._host(s.page.url), "chars": len(expression),
                                                      "sha256": hashlib.sha256(expression.encode()).hexdigest()[:16]})
        return json.dumps(val, default=str)[:4000]

    @aio.dual
    async def cookies(self, sid: str) -> list[dict]:
        s = self._get(sid)
        async with s.lock:
            rows = await _m._within(s.ctx.cookies([s.page.url]), 30)
        self._audit("browser.cookies_get", sid, meta={"host": _m._host(s.page.url), "count": len(rows)})
        return rows

    @aio.dual
    async def set_cookie(self, sid: str, name: str, value: str, domain: str = "", path: str = "/") -> dict:
        s = self._get(sid)
        host = _m._host(s.page.url)
        if domain and domain.lstrip(".").lower() != host:
            raise Validation("cookies can only be set for the site that is open", f"Open {domain} first")
        async with s.lock:
            try:
                await _m._within(s.ctx.add_cookies([{"name": name, "value": value, "domain": host, "path": path}]), 30)
            except Timeout:
                raise
            except Exception as e:  # noqa: BLE001
                raise Validation("the browser refused that cookie", str(e).splitlines()[0][:200]) from e
        self._audit("browser.cookies_set", sid, meta={"host": host, "name": name})  # never the value
        return {"id": sid, "set": name, "host": host}

    @aio.dual
    async def import_cookies(self, sid: str, rows: list[dict]) -> int:
        """Add cookies copied from the user's own profile (X-B8); the importer has already filtered them to consented domains."""
        s = self._get(sid)
        async with s.lock:
            if rows:
                await _m._within(s.ctx.add_cookies(rows), 30)
        self._audit("browser.import_cookies", sid, meta={"count": len(rows)})
        return len(rows)

    @aio.dual
    async def wipe_cookies(self, sid: str, domains: list[str]) -> int:
        s = self._get(sid)
        async with s.lock:
            for d in domains:
                for variant in (d, "." + d):
                    await _m._within(s.ctx.clear_cookies(domain=variant), 30)
        self._audit("browser.wipe_cookies", sid, meta={"domains": len(domains)})
        return len(domains)

    @aio.dual
    async def pdf(self, sid: str) -> bytes:
        s = self._get(sid)
        async with s.lock:
            return await _m._within(s.page.pdf(), 60)

    @aio.dual
    async def dialog(self, sid: str, action: str, text: str | None = None) -> dict:
        """Answer the open JS dialog. No session lock: the click that opened it may still be waiting on it."""
        s = self._get(sid)
        d, info = s.pending_dialog, s.dialog_info
        if d is None:
            raise NotFound("no dialog is open", "Dialogs are reported by the snapshot or click that triggered them")
        if action not in ("accept", "dismiss"):
            raise Validation("action must be accept or dismiss")
        s.pending_dialog = s.dialog_info = None
        await _m._within(d.accept(text) if action == "accept" and text is not None else d.accept() if action == "accept" else d.dismiss(), 30)
        self._audit("browser.dialog", sid, meta={"action": action, "type": (info or {}).get("type")})
        return {"id": sid, "action": action, "dialog": info}

    def dialog_state(self, sid: str) -> dict:
        """What the agent must be told next: an open dialog and any auto-dismissed ones (reported once)."""
        s = self._get(sid)
        reports, s.dialog_reports = s.dialog_reports, []
        return {"open": dict(s.dialog_info) if s.pending_dialog is not None else None, "reports": reports}

    async def _hover(self, s: Session, ref: str) -> dict:
        r = await self._rect(s, ref)
        await s.page.mouse.move(r["x"], r["y"])
        return {"id": s.id, "hovered": ref}

    @aio.dual
    async def hover(self, sid: str, ref: str) -> dict:
        s = self._get(sid)
        async with s.lock:
            return await _m._within(self._hover(s, ref), 60)

    @aio.dual
    async def scroll(self, sid: str, dy: int) -> dict:
        s = self._get(sid)
        dy = max(-5000, min(5000, int(dy)))
        async with s.lock:
            before = await _m.evaluate_settled(s.page, JS_SCROLL_Y, seconds=30)
            can_move = await _m.evaluate_settled(s.page, JS_CAN_SCROLL, dy, seconds=30)
            await _m._within(s.page.mouse.wheel(0, dy), 60)
            # The browser applies a wheel scroll a frame or more later (slower on a busy machine). Wait until the position has moved and
            # settled, so the next snapshot describes the scrolled page, not the old one. A page that cannot scroll further is not waited on.
            last = before
            for _ in range(30 if can_move else 1):
                await asyncio.sleep(0.05)
                y = await _m.evaluate_settled(s.page, JS_SCROLL_Y, seconds=30)
                if y != before and y == last:
                    break
                last = y
        return {"id": sid, "scrolled": dy}

    @aio.dual
    async def wait_for(self, sid: str, text: str = "", seconds: float = 0, patience=10) -> dict:
        s = self._get(sid)
        if text:
            try:
                async with s.lock:
                    await _m._within(s.page.wait_for_function(
                        "t => document.body && document.body.innerText.includes(t)", arg=text, timeout=patience * 1000),
                        patience + 5)
            except Timeout:
                return {"id": sid, "found": False}
            except Exception:  # noqa: BLE001 - Playwright TimeoutError: the text never appeared
                return {"id": sid, "found": False}
            return {"id": sid, "found": True}
        await asyncio.sleep(max(0, min(seconds, 10)))
        return {"id": sid, "waited": seconds}

    async def _input_at(self, s: Session, kind: str, kw: dict) -> dict:
        if kind == "click":
            await s.page.mouse.click(float(kw["x"]), float(kw["y"]))
        elif kind == "text":
            await s.page.keyboard.type(str(kw["text"])[:10_000])
        elif kind == "key":
            if kw["key"] not in _m.KEYS:
                raise Validation("key not allowed")
            await s.page.keyboard.press(" " if kw["key"] == "Space" else kw["key"])
        elif kind == "scroll":
            await s.page.mouse.wheel(0, max(-5000, min(5000, int(kw["dy"]))))
        else:
            raise Validation(f"unknown input {kind}")
        return {"id": s.id, "url": s.page.url}

    @aio.dual
    async def input_at(self, sid: str, kind: str, **kw) -> dict:
        """Human takeover: raw input at viewport coordinates (A-BR7)."""
        s = self._get(sid)
        async with s.lock:
            return await _m._within(self._input_at(s, kind, kw), 60)
