"""Real browser (Edge/Chrome via Playwright async API) against the local fixture site. Skipped when no browser is installed.

One module-scoped loop hosts the fixture site, the egress proxy and the browser, exactly like the app's single loop."""
import asyncio
import glob
import socket

import httpx
import pytest
import pytest_asyncio

from kai.browser.fixtures import FixtureSite
from kai.browser.manager import BrowserManager
from kai.errors import BlockedUrl, NotFound, SessionLimit, Timeout, Validation

pw = pytest.importorskip("playwright.async_api")
pytestmark = pytest.mark.asyncio(loop_scope="module")


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def site():
    s = await FixtureSite().start()
    yield s
    await s.stop()


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def mgr(tmp_path_factory, site):
    m = BrowserManager(tmp_path_factory.mktemp("browser"), allow_hosts=["127.0.0.1"])
    try:
        sid = (await m.open(site.base + "/"))["id"]
        await m.close(sid)
    except Exception as e:  # noqa: BLE001
        await m.close_all()
        pytest.skip(f"no usable browser: {e}")
    yield m
    await m.close_all()


@pytest_asyncio.fixture(loop_scope="module")
async def sid(mgr, site):
    s = (await mgr.open(site.base + "/"))["id"]
    yield s
    if s in mgr.sessions:
        await mgr.close(s)


def find(snap, role=None, name=None):
    return next(e for e in snap["elements"] if (role is None or e["role"] == role) and (name is None or name in e["name"]))


async def test_open_read_snapshot_refs(mgr, sid, site):
    r = await mgr.read(sid)
    assert r["title"] == "Fixture Home" and "Welcome to the fixture site" in r["text"]
    snap = await mgr.snapshot(sid)
    links = [e for e in snap["elements"] if e["role"] == "link"]
    assert {e["name"] for e in links} >= {"Contact form", "Login", "Price"}
    again = await mgr.snapshot(sid)
    assert [e["ref"] for e in again["elements"]] == [e["ref"] for e in snap["elements"]]  # stable refs


async def test_form_fill_select_check_submit(mgr, sid, site):
    await mgr.navigate(sid, site.base + "/form")
    snap = await mgr.snapshot(sid)
    await mgr.type(sid, find(snap, "textbox", "Your name")["ref"], "Ada")
    await mgr.type(sid, find(snap, "textbox", "Email")["ref"], "ada@x.org")
    await mgr.select(sid, find(snap, "combobox", "Topic")["ref"], "Beta")
    await mgr.click(sid, find(snap, "checkbox", "agree")["ref"])
    out = await mgr.click(sid, find(snap, "button", "Send message")["ref"])
    assert out["navigated"]
    assert "Message received" in (await mgr.read(sid))["text"]
    post = site.state["posts"][-1]
    assert post["path"] == "/submit" and post["data"] == {"name": "Ada", "email": "ada@x.org", "topic": "b", "ok": "on"}


async def test_stale_ref_is_typed_error(mgr, sid):
    await mgr.snapshot(sid)
    with pytest.raises(NotFound):
        await mgr.click(sid, "e9999")


async def test_shadow_dom_and_iframe_elements_are_actionable(mgr, sid, site):
    await mgr.navigate(sid, site.base + "/shadow")
    snap = await mgr.snapshot(sid)
    assert find(snap, "button", "Shadow button")
    await mgr.navigate(sid, site.base + "/frame")
    snap = await mgr.snapshot(sid)
    inner = find(snap, "button", "Inner action")
    assert inner["ref"] and (await mgr.click(sid, inner["ref"]))["id"] == sid


async def test_scroll_and_find_text(mgr, sid, site):
    await mgr.navigate(sid, site.base + "/scroll")
    assert (await mgr.snapshot(sid))["scroll"]["y"] == 0
    await mgr.scroll(sid, 3000)
    assert (await mgr.snapshot(sid))["scroll"]["y"] > 1000
    assert await mgr.find_text(sid, "Line 150")


async def test_a_snapshot_right_after_a_scroll_sees_the_scrolled_page(mgr, sid, site):
    """The browser applies a wheel scroll a frame or more after the call returns; scroll() now waits for it to settle."""
    await mgr.navigate(sid, site.base + "/scroll")
    last = 0
    for _ in range(6):
        await mgr.scroll(sid, 400)
        y = (await mgr.snapshot(sid))["scroll"]["y"]
        assert y > last, (y, last)
        last = y


async def test_scrolling_a_page_that_cannot_scroll_does_not_wait(mgr, sid, site):
    import time
    await mgr.navigate(sid, site.base + "/price")
    t0 = time.monotonic()
    await mgr.scroll(sid, 500)
    assert time.monotonic() - t0 < 0.6


async def test_price_page_reads_text(mgr, sid, site):
    site.state["price"] = "12.50"
    await mgr.navigate(sid, site.base + "/price")
    assert "Price: $12.50" in (await mgr.read(sid))["text"]


async def test_persistent_profile_keeps_cookie_and_storage_after_reopen(mgr, site):
    a = (await mgr.open(site.base + "/login"))["id"]
    snap = await mgr.snapshot(a)
    await mgr.type(a, find(snap, "textbox", "Username")["ref"], "ada")
    await mgr.click(a, find(snap, "button", "Sign in")["ref"])
    assert "Welcome back" in (await mgr.read(a))["text"]
    await mgr.sessions[a].page.evaluate("localStorage.setItem('k','v')")
    await mgr.close(a)
    b = (await mgr.open(site.base + "/", session_id=a))["id"]
    assert b == a
    cookies = await mgr.sessions[a].ctx.cookies()
    assert any(c["name"] == "sid" for c in cookies)
    assert await mgr.sessions[a].page.evaluate("localStorage.getItem('k')") == "v"
    await mgr.close(a)


async def test_disallowed_key_and_bad_session(mgr, sid):
    with pytest.raises(Validation):
        await mgr.press(sid, "F12")
    with pytest.raises(NotFound):
        await mgr.read("00000000-0000-4000-8000-000000000000")


async def test_session_limit_and_idle_reap(tmp_path, site):
    m = BrowserManager(tmp_path, allow_hosts=["127.0.0.1"], max_active=2, idle_seconds=1)
    try:
        a, b = (await m.open(site.base + "/"))["id"], (await m.open(site.base + "/"))["id"]
        with pytest.raises(SessionLimit):
            await m.open(site.base + "/")
        m.sessions[a].last_used -= 5
        assert await m.reap_idle() == [a] and list(m.sessions) == [b]
    finally:
        await m.close_all()


async def test_concurrent_opens_respect_the_session_limit(tmp_path, site):
    m = BrowserManager(tmp_path, allow_hosts=["127.0.0.1"], max_active=2)
    try:
        res = await asyncio.gather(*[m.open(site.base + "/") for _ in range(4)], return_exceptions=True)
        assert sum(1 for r in res if isinstance(r, dict)) == 2
        assert sum(1 for r in res if isinstance(r, SessionLimit)) == 2
    finally:
        await m.close_all()


async def test_egress_blocks_private_host_without_grant(tmp_path, site):
    m = BrowserManager(tmp_path)  # no grants: 127.0.0.1 is private
    try:
        with pytest.raises(BlockedUrl):
            await m.open(site.base + "/")
        s = (await m.open(""))["id"]
        with pytest.raises(BlockedUrl):
            await m.navigate(s, "file:///C:/Windows/win.ini")
        with pytest.raises(BlockedUrl):
            await m.navigate(s, "http://169.254.169.254/latest/meta-data")
    finally:
        await m.close_all()


async def test_redirect_to_private_address_is_blocked_by_proxy(mgr, sid, site):
    with pytest.raises(BlockedUrl):
        # 127.0.0.1 is granted, the 302 target 10.255.255.1 is not -> proxy refuses the second hop
        await mgr.navigate(sid, site.base + "/private-redirect")
    assert "10.255.255.1" in mgr._proxy.blocked


async def test_downloads_accept_pdf_reject_fake_and_oversize(mgr, sid, site):
    await mgr.navigate(sid, site.base + "/download")
    snap = await mgr.snapshot(sid)
    await mgr.click(sid, find(snap, "link", "Get the PDF")["ref"])
    got = await mgr.collect_downloads(sid)
    assert len(got["files"]) == 1 and got["files"][0]["name"] == "file.pdf" and len(got["files"][0]["sha256"]) == 64
    await mgr.navigate(sid, site.base + "/download")
    snap = await mgr.snapshot(sid)
    await mgr.click(sid, find(snap, "link", "Fake")["ref"])
    bad = await mgr.collect_downloads(sid)
    assert bad["files"] == [] and bad["failures"][0]["code"] == "UNSUPPORTED"
    site.state["big"] = 11 * 1024 * 1024
    await mgr.navigate(sid, site.base + "/download")
    snap = await mgr.snapshot(sid)
    await mgr.click(sid, find(snap, "link", "Big")["ref"])
    big = await mgr.collect_downloads(sid, wait=3)
    assert big["failures"] and big["failures"][0]["code"] == "DOWNLOAD_TOO_LARGE"
    from kai.browser.downloads import failures
    assert len(failures(mgr)) >= 2
    site.state["big"] = 3_000_000


async def test_async_on_download_callback_is_awaited(tmp_path, site):
    m = BrowserManager(tmp_path, allow_hosts=["127.0.0.1"])
    seen = []

    async def on_download(sid, path, info):
        seen.append((sid, path.name, info["size"]))
    m.on_download = on_download
    try:
        s = (await m.open(site.base + "/download"))["id"]
        snap = await m.snapshot(s)
        await m.click(s, find(snap, "link", "Get the PDF")["ref"])
        got = await m.collect_downloads(s)
        assert len(got["files"]) == 1 and seen and seen[0][0] == s and seen[0][1].endswith("file.pdf")
    finally:
        await m.close_all()


async def test_screenshot_png(mgr, sid):
    png = await mgr.screenshot(sid)
    assert png[:4] == b"\x89PNG" and len(png) > 1000
    assert (await mgr.screenshot(sid, "jpeg"))[:2] == b"\xff\xd8"


# ---------------------------------------------------------------- deadlines, cancellation, no leaks
async def test_slow_page_hits_the_navigation_deadline(tmp_path, monkeypatch):
    """A server that accepts and never answers must end in a typed Timeout, not hang the caller."""
    async def hold(reader, writer):
        await asyncio.sleep(30)
    srv = await asyncio.start_server(hold, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    monkeypatch.setattr("kai.browser.manager.NAV_TIMEOUT_MS", 1000)
    m = BrowserManager(tmp_path, allow_hosts=["127.0.0.1"])
    try:
        s = (await m.open(""))["id"]
        with pytest.raises(Timeout):
            await m.navigate(s, f"http://127.0.0.1:{port}/")
    finally:
        await m.close_all()
        srv.close()


async def test_operation_deadline_is_a_typed_retryable_timeout():
    from kai.browser.manager import _within
    with pytest.raises(Timeout) as e:
        await _within(asyncio.sleep(10), 0.05)
    assert e.value.retryable


async def test_cancelled_open_leaves_no_browser_context_behind(tmp_path, site):
    m = BrowserManager(tmp_path, allow_hosts=["127.0.0.1"])
    try:
        await m._ensure()
        task = asyncio.ensure_future(m.open(site.base + "/"))
        await asyncio.sleep(0.3)          # mid-launch
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert m.sessions == {} and m._opening == set()
        # the launched context was closed again: a fresh open on the same profile dir must be able to lock it
        s = (await m.open(site.base + "/"))["id"]
        assert list(m.sessions) == [s]
    finally:
        await m.close_all()
    assert m._pw is None and m._proxy is None


async def test_close_all_stops_proxy_and_playwright(tmp_path, site):
    m = BrowserManager(tmp_path, allow_hosts=["127.0.0.1"])
    await m.open(site.base + "/")
    port = m._proxy.port
    await m.close_all()
    assert m.sessions == {} and m._proxy is None and m._pw is None
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", port)


def _kill_if_alive(proc):
    """Python 3.14's asyncio subprocess transport raises ProcessLookupError from `kill()` once the child
    has already exited on its own (e.g. a headless browser closing after its last tab does) - older
    Pythons silently no-op. Guard the same way in both places this test kills its own browser process."""
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass


# ---------------------------------------------------------------- attach to the user's own browser (A-BR9)
async def _own_browser(tmp_path):
    exe = next((p for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                            r"C:\Program Files\Google\Chrome\Application\chrome.exe") if glob.glob(p)), None)
    if not exe:
        pytest.skip("no Edge/Chrome executable to attach to")
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    proc = await asyncio.create_subprocess_exec(
        exe, "--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={tmp_path / 'own'}", "--no-first-run",
        "about:blank", stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    async with httpx.AsyncClient(timeout=1) as c:
        for _ in range(40):
            try:
                await c.get(f"http://127.0.0.1:{port}/json/version")
                return proc, port
            except httpx.HTTPError:
                await asyncio.sleep(0.25)
    _kill_if_alive(proc)
    await proc.wait()
    pytest.skip("could not start a browser with a debugging port")


async def test_attach_uses_own_tab_and_leaves_the_browser_running(tmp_path, site):
    site.state.pop("price", None)   # other tests change the shared fixture site
    proc, port = await _own_browser(tmp_path)
    m = BrowserManager(tmp_path / "b", allow_hosts=["127.0.0.1"])
    try:
        with pytest.raises(Validation):
            await m.attach("http://10.0.0.5:9222")           # not this PC
        r = await m.attach(f"http://127.0.0.1:{port}", site.base + "/price")
        assert "Widget" in r["title"]
        assert "Price: $19.99" in (await m.read(r["id"]))["text"]
        assert m.sessions[r["id"]].attached
        await m.close(r["id"])
        async with httpx.AsyncClient(timeout=2) as c:
            assert (await c.get(f"http://127.0.0.1:{port}/json/version")).status_code == 200  # still alive
        with pytest.raises(Exception):
            await m.attach("http://127.0.0.1:1", site.base + "/")  # nothing listening -> typed error
    finally:
        await m.close_all()
        _kill_if_alive(proc)
        await proc.wait()
