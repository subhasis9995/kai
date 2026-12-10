"""PX-23 / X-B3: isolated contexts, `max_active` (hard cap 6) and the per-domain write mutex."""
import threading
import time

import pytest

from kai.browser.fixtures import FixtureSite
from kai.browser.manager import HARD_MAX_ACTIVE, BrowserManager
from kai.errors import SessionLimit

pytest.importorskip("playwright.async_api")


@pytest.fixture(scope="module")
def site():
    s = FixtureSite().start()
    yield s
    s.stop()


@pytest.fixture
def mgr(tmp_path, site):
    m = BrowserManager(tmp_path / "b", allow_hosts=["127.0.0.1", "localhost"], max_active=4)
    try:
        m.close(m.open(site.base + "/")["id"])
    except Exception as e:  # noqa: BLE001
        m.close_all()
        pytest.skip(f"no usable browser: {e}")
    yield m
    m.close_all()


def cookies(mgr, sid, site):
    mgr.navigate(sid, site.base + "/cookie-get")
    return mgr.read(sid)["text"]


def test_isolated_sessions_do_not_share_or_keep_cookies(mgr, site):
    a = mgr.open(site.base + "/cookie-set", isolated=True)["id"]
    b = mgr.open(isolated=True)["id"]
    assert "who=me" in cookies(mgr, a, site)
    assert "who=me" not in cookies(mgr, b, site)  # a second isolated run starts clean
    profile = mgr.sessions[a].profile
    mgr.close(a)
    assert not profile.exists()  # nothing of an isolated run stays on disk
    again = mgr.open(isolated=True)["id"]
    assert "who=me" not in cookies(mgr, again, site)


def test_default_sessions_keep_their_persistent_profile(mgr, site):
    sid = mgr.open(site.base + "/cookie-set")["id"]
    mgr.close(sid)
    again = mgr.open(session_id=sid)["id"]
    assert "who=me" in cookies(mgr, again, site)


def test_max_active_is_enforced_and_hard_capped(tmp_path):
    assert HARD_MAX_ACTIVE == 6
    assert BrowserManager(tmp_path / "x", max_active=50).max_active == 6
    m = BrowserManager(tmp_path / "y", max_active=2)
    m.set_max_active(99)
    assert m.max_active == 6
    m.set_max_active(0)
    assert m.max_active == 1


def test_session_limit_counts_isolated_sessions(mgr, site):
    mgr.set_max_active(2)
    mgr.open(isolated=True)
    mgr.open(isolated=True)
    with pytest.raises(SessionLimit):
        mgr.open(isolated=True)


def test_write_actions_on_one_domain_are_serialised_but_other_domains_overlap(mgr, site, monkeypatch):
    s1, s2, s3 = (mgr.open(site.base + "/", isolated=True)["id"] for _ in range(3))
    mgr.navigate(s3, site.base.replace("127.0.0.1", "localhost") + "/")
    spans: dict[str, tuple[float, float]] = {}

    async def slow_click(self, s, ref):
        import asyncio
        t0 = time.monotonic()
        await asyncio.sleep(0.4)
        spans[s.id] = (t0, time.monotonic())
        return {"id": s.id, "url": s.page.url, "title": "", "navigated": False}

    monkeypatch.setattr(type(mgr), "_click", slow_click)

    def go(sid):
        mgr.click(sid, "e1")

    ts = [threading.Thread(target=go, args=(x,)) for x in (s1, s2, s3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    (a0, a1), (b0, b1), (c0, c1) = spans[s1], spans[s2], spans[s3]
    assert a1 <= b0 or b1 <= a0  # same domain: one after the other
    assert c0 < max(a1, b1) and c1 > min(a0, b0)  # a different domain ran at the same time
