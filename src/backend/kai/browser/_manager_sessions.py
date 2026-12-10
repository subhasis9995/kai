"""BrowserManager mixin: session open/attach/close/reap and the on-disk profile bookkeeping (part of the A-BR1 split,
see manager.py). Also owns the small download hook (A-BR8): a download is a page event tied to one session."""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

from .. import aio
from ..errors import NotFound, ProviderDown, SessionLimit, Validation
from . import manager as _m
from .downloads import handle_download, process
from .manager import Session
from .redact import redact_text, redact_url

log = logging.getLogger("kai.browser")
ISOLATED_DIR = "_isolated"


class _SessionsMixin:
    async def _launch_ctx(self, profile: Path):
        await aio.run_blocking(lambda: profile.mkdir(parents=True, exist_ok=True))
        kw = dict(user_data_dir=str(profile), headless=self.headless, accept_downloads=True,
                  viewport={"width": 1280, "height": 800}, service_workers="block",
                  proxy={"server": self._proxy.url}, args=["--proxy-bypass-list=<-loopback>", "--disable-quic"])
        errs = []
        for ch in ([self.channel] if self.channel else ["msedge", "chrome", None]):
            try:
                return await self._pw.chromium.launch_persistent_context(**({**kw, "channel": ch} if ch else kw))
            except Exception as e:  # noqa: BLE001 - try the next browser
                errs.append(f"{ch or 'chromium'}: {str(e).splitlines()[0][:100]}")
        raise ProviderDown("No usable browser found", "Install Microsoft Edge or Chrome. Tried: " + "; ".join(errs))

    def _wire(self, s: Session, page, downloads=True):
        """Attach the page-level handlers (dialogs are dismissed and recorded, navigations counted, downloads queued)."""
        if id(page) in s.wired:
            return
        s.wired.add(id(page))

        async def on_dialog(d):
            info = {"type": d.type, "message": d.message[:200], "default": (d.default_value or "")[:100]}
            s.dialogs.append(info)
            s.pending_dialog, s.dialog_info = d, info
            s.dialog_evt.set()

            async def expire():
                await asyncio.sleep(self.dialog_grace)
                if s.pending_dialog is d:  # nobody answered: never leave the page blocked
                    s.pending_dialog = s.dialog_info = None
                    s.dialog_reports.append(f"{info['type']} dialog auto-dismissed: {info['message']!r}")
                    try:
                        await d.dismiss()
                    except Exception:  # noqa: BLE001 - page navigated away
                        log.debug("dialog dismiss failed", exc_info=True)
            task = asyncio.get_running_loop().create_task(expire())
            s.tasks.add(task)
            task.add_done_callback(s.tasks.discard)
        page.on("dialog", on_dialog)
        page.on("console", lambda m: s.console.append(f"[{m.type}] {redact_text(m.text)}"))
        page.on("response", lambda r: s.network.append(f"{r.request.method} {redact_url(r.url)} -> {r.status}"))
        page.on("requestfailed", lambda r: s.network.append(f"{r.method} {redact_url(r.url)} -> failed: {redact_text(r.failure or '', 80)}"))
        page.on("framenavigated", lambda f, p=page: _m._count_nav(s, p, f))
        if downloads:
            page.on("download", lambda d: self._on_download(s, d))

    async def _make(self, sid: str, isolated: bool = False) -> Session:
        profile = self.root / ISOLATED_DIR / uuid.uuid4().hex if isolated else self.root / sid
        ctx = await self._launch_ctx(profile)
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            s = Session(sid, ctx, page, profile, isolated=isolated)
            self._wire(s, page)
            ctx.on("page", lambda p: self._adopt(s, p))
            return s
        except BaseException:
            await _m._close_quietly(ctx)
            raise

    @aio.dual
    async def open(self, url: str = "", session_id: str | None = None, isolated: bool = False) -> dict:
        await self._ensure()
        sid = session_id or str(uuid.UUID(int=uuid.uuid4().int))
        try:
            uuid.UUID(sid)
        except ValueError as e:
            raise Validation("session id must be a UUID") from e
        if sid in self.sessions:
            s = self.sessions[sid]
            return await self._nav(s, url) if url else await self.info(sid)
        if len(self.sessions) + len(self._opening) >= self.max_active:
            raise SessionLimit(f"{self.max_active} browser sessions are already open", "Close one first")
        if url:
            await self.guard.acheck_url(url)
        self._opening.add(sid)
        try:
            await aio.run_blocking(self._prune_saved, sid)
            s = await _m._within(_m._guarded(lambda: self._make(sid, isolated), self._teardown), 90)
            self.sessions[sid] = s
        finally:
            self._opening.discard(sid)
        if not isolated:
            await aio.run_blocking(self._meta, sid, {"created": time.time()})
        self._audit("browser.open", sid, meta={"isolated": True} if isolated else None)
        return await self._nav(s, url) if url else await self.info(sid)

    @aio.dual
    async def attach(self, cdp_url: str, url: str = "") -> dict:
        """Drive the user's OWN Chrome/Edge (started with --remote-debugging-port) in a fresh tab (A-BR9).
        Only the new tab is used, never the user's other tabs. Loopback endpoints only. There is no egress proxy in
        this mode (it is the user's browser), so navigation is only pre-checked by the guard."""
        host = (urlparse(cdp_url).hostname or "").lower()
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise Validation("the debugging endpoint must be on this PC", "Use http://127.0.0.1:<port>")
        await self._ensure()
        if len(self.sessions) + len(self._opening) >= self.max_active:
            raise SessionLimit(f"{self.max_active} browser sessions are already open", "Close one first")
        if url:
            await self.guard.acheck_url(url)
        sid = str(uuid.UUID(int=uuid.uuid4().int))

        async def make():
            try:
                br = await self._pw.chromium.connect_over_cdp(cdp_url, timeout=8000)
            except Exception as e:  # noqa: BLE001
                raise ProviderDown("Could not reach your browser", "Start Chrome/Edge with --remote-debugging-port and try again") from e
            try:
                ctx = br.contexts[0] if br.contexts else await br.new_context()
                page = await ctx.new_page()
                s = Session(sid, ctx, page, self.root / sid, attached=True, browser=br)
                self._wire(s, page, downloads=False)
                return s
            except BaseException:
                await _m._close_quietly(br)
                raise
        self._opening.add(sid)
        try:
            s = await _m._within(_m._guarded(make, self._teardown), 30)
            self.sessions[sid] = s
        finally:
            self._opening.discard(sid)
        self._audit("browser.attach", sid)
        return await self._nav(s, url) if url else await self.info(sid)

    def _adopt(self, s: Session, page):
        """Popups/new tabs become the active page (the agent sees one tab at a time)."""
        try:
            self._wire(s, page)
            s.add_tab(page)
            s.page = page
        except Exception:  # noqa: BLE001 - popup closed while adopting
            log.debug("adopt failed", exc_info=True)

    @staticmethod
    async def _settle_pages(s: Session):
        """The browser sometimes opens its own UI tabs (edge://downloads-hub, chrome://...). Closing them can hang,
        so we just never treat them as the active page. Caller holds the session lock."""
        def web(p):
            try:
                return not p.is_closed() and p.url.split(":", 1)[0] in ("http", "https", "about")
            except Exception:  # noqa: BLE001
                return False
        if web(s.page):
            return
        live = [p for p in s.ctx.pages if web(p)]
        s.page = live[-1] if live else await s.ctx.new_page()
        s.add_tab(s.page)

    def _get(self, sid: str) -> Session:
        s = self.sessions.get(sid)
        if s is None:
            raise NotFound(f"no open browser session {sid}", "Open it first")
        s.last_used = time.monotonic()
        return s

    @aio.dual
    async def info(self, sid: str) -> dict:
        s = self._get(sid)
        async with s.lock:
            return await _m._within(self._info(s), 60)

    @staticmethod
    async def _info(s: Session) -> dict:
        return {"id": s.id, "url": s.page.url, "title": await s.page.title(), "status": s.status, "attached": s.attached}

    def url_of(self, sid: str) -> str:
        """Current URL (a cached property in Playwright: no round trip, safe to call from sync policy code)."""
        return self._get(sid).page.url

    def default_session(self) -> str | None:
        """Most recently used open session (so a model can omit session_id)."""
        if not self.sessions:
            return None
        return max(self.sessions.values(), key=lambda x: x.last_used).id

    @aio.dual
    async def list(self) -> list[dict]:
        out = []
        for sid in list(self.sessions):
            try:
                out.append(await self.info(sid))
            except Exception:  # noqa: BLE001 - a dying session must not hide the others
                out.append({"id": sid, "url": "", "title": "", "status": "error"})
        return out

    def saved(self) -> list[str]:
        """Profile folders on disk (small directory listing; async callers wrap it in `aio.run_blocking`)."""
        return sorted(p.name for p in self.root.iterdir() if p.is_dir() and p.name != "downloads")

    @staticmethod
    async def _teardown(s: Session) -> None:
        if s.attached:  # never close the user's browser: only our own tab, then disconnect
            try:
                await s.page.close()
            finally:
                await s.browser.close()
        else:
            try:
                await s.ctx.close()
            finally:
                if s.isolated:
                    await aio.run_blocking(shutil.rmtree, s.profile, True)

    @aio.dual
    async def close(self, sid: str) -> dict:
        s = self._get(sid)
        try:
            await _m._within(_m._guarded(lambda: self._teardown(s)), 30)
        finally:
            self.sessions.pop(sid, None)
        self._audit("browser.close", sid)
        return {"id": sid, "status": "closed"}

    @aio.dual
    async def reap_idle(self, now=None) -> list[str]:
        now = now or time.monotonic()
        gone = [sid for sid, s in list(self.sessions.items()) if now - s.last_used > self.idle_seconds]
        for sid in gone:
            try:
                await self.close(sid)
            except Exception:  # noqa: BLE001
                log.warning("idle close failed for %s", sid, exc_info=True)
                self.sessions.pop(sid, None)
        return gone

    def _meta(self, sid, d):
        try:
            (self.root / sid).mkdir(parents=True, exist_ok=True)
            (self.root / sid / "kai-meta.json").write_text(json.dumps(d))
        except OSError:
            log.debug("meta write failed", exc_info=True)

    def _prune_saved(self, keep):
        dirs = [p for p in self.root.iterdir() if p.is_dir() and p.name not in ("downloads", ISOLATED_DIR, "replays", keep) and p.name not in self.sessions]
        if len(dirs) + len(self.sessions) < self.max_saved:
            return
        dirs.sort(key=lambda p: p.stat().st_mtime)
        for p in dirs[: len(dirs) + len(self.sessions) - self.max_saved + 1]:
            shutil.rmtree(p, ignore_errors=True)

    # ------------------------------------------------------------------ downloads (A-BR8 hook, see downloads.py)
    def _on_download(self, s: Session, d):
        try:
            handle_download(self, s, d)
        except Exception:  # noqa: BLE001 - a failed download must never crash the session
            log.warning("download handling failed", exc_info=True)

    @aio.dual
    async def collect_downloads(self, sid: str, wait=1.5) -> dict:
        """Save + validate any downloads the page started; returns accepted files and rejected outcomes."""
        s = self._get(sid)
        await asyncio.sleep(max(0, wait))

        async def work():
            await self._settle_pages(s)
            return await process(self, s)
        async with s.lock:
            return await _m._within(work(), 60)
