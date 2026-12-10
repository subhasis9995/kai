"""Browser sessions (A-BR1): persistent Chromium/Edge profiles driven through Playwright's async API.

Everything runs on the caller's event loop (no runner thread). Methods are `async def`; the ones legacy synchronous
code still calls (open/close/close_all/reap_idle/list/info/...) are `@aio.dual`. Actions on one session are serialised
by a per-session lock, every operation has a deadline, and cancelling a call never leaves a browser context behind.
All traffic goes through the egress proxy (A-BR2).

`BrowserManager` itself is composed from four mixins, one per section of the original single file (lifecycle,
sessions, navigation, actions) - see `_manager_lifecycle.py` / `_manager_sessions.py` / `_manager_nav.py` /
`_manager_actions.py`. They import constants and helpers back from this module (`from . import manager as _m`,
never `from .manager import NAME`) so a test that monkeypatches e.g. `kai.browser.manager.NAV_TIMEOUT_MS` still
takes effect regardless of which file the code that reads it lives in."""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from ..errors import Timeout
from .egress import Guard

log = logging.getLogger("kai.browser")
MAX_ACTIVE, MAX_SAVED, IDLE_SECONDS, NAV_TIMEOUT_MS = 3, 20, 30 * 60, 20_000
LOG_KEEP = 200       # console/network lines kept per session
HARD_MAX_ACTIVE = 6   # X-B3: Settings can raise max_active, never beyond this
MAX_TEXT = 100_000
KEYS = {"Enter", "Tab", "Escape", "Backspace", "Delete", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home",
        "End", "PageUp", "PageDown", "Control+a", "Meta+a", "Shift+Tab", "Space"}


@dataclass
class Session:
    id: str
    ctx: object
    page: object
    profile: Path
    last_used: float = field(default_factory=time.monotonic)
    status: str = "active"
    elements: dict = field(default_factory=dict)   # ref -> element info from the last snapshot
    elements_nav: int = -1                         # nav_count when `elements` was taken
    elements_page: object = None                   # the page `elements` was taken from (tab switches invalidate it)
    ref_next: int = 1                              # next free ref number: never restarts within a session (B-16)
    focus: dict | None = None                      # the element last typed into / clicked (for `press Enter` risk, PB-10)
    downloads: list = field(default_factory=list)
    dialogs: list = field(default_factory=list)
    console: deque = field(default_factory=lambda: deque(maxlen=LOG_KEEP))   # redacted console lines (X-B4)
    network: deque = field(default_factory=lambda: deque(maxlen=LOG_KEEP))   # redacted request lines, no headers ever
    pending_dialog: object = None                    # an open JS dialog waiting for browser_dialog (X-B4)
    dialog_info: dict | None = None
    dialog_evt: asyncio.Event = field(default_factory=asyncio.Event)
    tasks: set = field(default_factory=set)
    dialog_reports: list = field(default_factory=list)   # auto-dismissed dialogs not yet shown to the agent
    nav_count: int = 0
    isolated: bool = False   # own throwaway profile dir (separate cookies/storage), deleted on close (X-B3)
    attached: bool = False   # driving the user's own browser over CDP (A-BR9)
    browser: object = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)   # serialises actions on this session
    tabs: dict = field(default_factory=dict)        # tab_id -> page (X-B2); `page` is the active one
    wired: set = field(default_factory=set)         # id() of pages whose event handlers are attached
    snaps: dict = field(default_factory=dict)       # tab_id -> latest snapshot (X-B5 diff baseline)
    sensitive: int | None = None                    # nav_count when a secret was typed: replay drops frames until it changes
    prev_snap: dict | None = None                   # the snapshot before the latest one on the active tab
    _tab_seq: int = 0

    def __post_init__(self):
        self.add_tab(self.page)

    def add_tab(self, page) -> str:
        """Register `page` (idempotent) and return its tab id (t1, t2, ...)."""
        for tid, p in self.tabs.items():
            if p is page:
                return tid
        self._tab_seq += 1
        tid = f"t{self._tab_seq}"
        self.tabs[tid] = page
        return tid

    def tab_id(self, page=None) -> str | None:
        page = page or self.page
        return next((tid for tid, p in self.tabs.items() if p is page), None)

    def prune_tabs(self):
        for tid in [t for t, p in self.tabs.items() if p.is_closed()]:
            del self.tabs[tid]


async def _within(coro, seconds: float):
    """Await `coro` with a deadline; a missed deadline is a typed, retryable Timeout."""
    try:
        async with asyncio.timeout(seconds):
            return await coro
    except TimeoutError as e:
        raise Timeout("browser operation timed out") from e


_NO_ARG = object()
_NAVIGATING = "Execution context was destroyed"


async def evaluate_settled(page, expression: str, arg=_NO_ARG, seconds: float = 60, tries: int = 3):
    """`page.evaluate` that survives the page navigating underneath it. A site that redirects right after load (amazon.in) destroys the
    JavaScript context mid-call ("Execution context was destroyed, most likely because of a navigation"); that used to fail the tool with
    INTERNAL. Wait for the new document to be ready and try again; if the page keeps navigating, say so with a typed error."""
    for attempt in range(tries):
        try:
            call = page.evaluate(expression) if arg is _NO_ARG else page.evaluate(expression, arg)
            return await _within(call, seconds)
        except Exception as e:  # noqa: BLE001 - only the navigation race is retried; anything else is re-raised as it was
            if _NAVIGATING not in str(e):
                raise
            if attempt == tries - 1:
                raise Timeout("the page kept navigating", "Wait a moment, then take a fresh browser_snapshot") from e
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=5000)
            except Exception:  # noqa: BLE001 - still loading or closed: the retry will say so
                log.debug("wait_for_load_state after a navigation race failed", exc_info=True)
            await asyncio.sleep(0.25)


async def _guarded(make, undo=None):
    """Run `make()` so cancelling the caller never leaks what it creates: on cancellation wait (bounded) for the
    creation to finish, `undo` the result, then re-raise. With `undo=None` this just shields a cleanup step so it
    completes even if the caller is cancelled."""
    fut = asyncio.ensure_future(make())
    try:
        return await asyncio.shield(fut)
    except asyncio.CancelledError:
        done, _ = await asyncio.wait({fut}, timeout=30)
        if done and not fut.cancelled() and fut.exception() is None:
            if undo is not None:
                await undo(fut.result())
        else:
            fut.cancel()
        raise


async def _close_quietly(obj) -> None:
    try:
        await obj.close()
    except Exception:  # noqa: BLE001 - already gone / half-built: nothing more to release
        log.debug("close during cleanup failed", exc_info=True)


def _count_nav(s: Session, page, frame):
    if frame == page.main_frame:
        s.nav_count += 1
        s.focus = None


def _host(url: str) -> str:
    return (urlparse(url).hostname or "")[:40]


from ._manager_actions import _ActionsMixin  # noqa: E402 - after Session/constants/helpers so the mixins' `from . import manager as _m` sees them
from ._manager_lifecycle import _LifecycleMixin  # noqa: E402
from ._manager_nav import _NavigationMixin  # noqa: E402
from ._manager_sessions import _SessionsMixin  # noqa: E402
from ._manager_tabs import _TabsMixin  # noqa: E402


class BrowserManager(_LifecycleMixin, _SessionsMixin, _NavigationMixin, _ActionsMixin, _TabsMixin):
    def __init__(self, root, allow_hosts=(), channel=None, headless=True, downloads_dir=None, audit=None,
                 max_active=MAX_ACTIVE, max_saved=MAX_SAVED, idle_seconds=IDLE_SECONDS, resolver=None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.guard = Guard(allow_hosts, resolver)
        self.channel, self.headless, self.audit = channel, headless, audit
        self.downloads_dir = Path(downloads_dir) if downloads_dir else self.root / "downloads"
        self.max_active, self.max_saved, self.idle_seconds = max(1, min(int(max_active), HARD_MAX_ACTIVE)), max_saved, idle_seconds
        self.upload_roots: list[Path] = [self.downloads_dir]   # browser_upload may only read files below these
        self.dialog_grace = 15.0   # seconds an unanswered dialog may block the page before it is dismissed
        self._wlocks: dict[str, asyncio.Lock] = {}   # per-domain write mutex (X-B3)
        self.sessions: dict[str, Session] = {}
        self._opening: set[str] = set()      # session slots reserved by an open() in flight
        self._pw = None
        self._proxy = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._start_lock: asyncio.Lock | None = None
        self.on_download = None  # callback(session_id, path, info) -> None (may be async), set by the documents layer

    def mark_sensitive(self, sid: str) -> None:
        """A secret is about to be typed (or is on screen): the replay recorder drops frames until the next navigation."""
        s = self._get(sid)
        s.sensitive = s.nav_count

    def set_max_active(self, n: int) -> int:
        self.max_active = max(1, min(int(n), HARD_MAX_ACTIVE))
        return self.max_active

    def write_lock(self, s: Session) -> asyncio.Lock:
        """One lock per site: two runs never click/type/submit on the same domain at the same moment."""
        host = (urlparse(s.page.url).hostname or "").lower()
        return self._wlocks.setdefault(host, asyncio.Lock())

    @property
    def _runner(self):
        """Temporary backwards compatibility property for tests checking manager initialization."""
        return self._pw

    def _audit(self, action, target, meta=None):
        if self.audit:
            self.audit.record("system", action, target, meta=meta)
