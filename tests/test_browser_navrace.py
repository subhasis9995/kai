"""A page that redirects right after it loads (amazon.in did) destroys the JavaScript context a snapshot is running in:
`Execution context was destroyed, most likely because of a navigation`. The browser layer now waits for the page to settle and retries,
instead of failing the tool with INTERNAL. The failure is injected so the test is deterministic."""
import pytest
from tests.test_browser_flow_repro import (
    cleanup,  # noqa: F401 - fixture
    make_flow,
    site,  # noqa: F401 - fixture
    skip_if_no_browser,
)

from kai.errors import NotFound, Timeout
from kai.policy import Ctx

DESTROYED = "Page.evaluate: Execution context was destroyed, most likely because of a navigation"


@pytest.fixture
def shop(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, interact=True, asks=lambda k, p: None)
    cleanup.append(b)
    skip_if_no_browser(b)
    sid = b.manager.open(site.base + "/shop")["id"]
    return b, sid


def fail_first(page, n, message=DESTROYED, only=None):
    """Make the first `n` evaluate calls (optionally only those whose expression contains `only`) raise like Playwright does."""
    real, left = page.evaluate, {"n": n}

    async def evaluate(expr, *args, **kw):
        if left["n"] > 0 and (only is None or only in str(expr)):
            left["n"] -= 1
            raise Exception(message)
        return await real(expr, *args, **kw)
    page.evaluate = evaluate
    return left


def test_a_snapshot_survives_one_navigation_race(shop):
    b, sid = shop
    left = fail_first(b.manager.sessions[sid].page, 1, only="__kk")
    snap = b.manager.snapshot(sid)
    assert left["n"] == 0 and snap["title"] == "Shop" and snap["elements"]


def test_a_snapshot_survives_two_navigation_races(shop):
    b, sid = shop
    left = fail_first(b.manager.sessions[sid].page, 2, only="__kk")
    assert b.manager.snapshot(sid)["elements"] and left["n"] == 0


def test_a_page_that_never_settles_gives_a_typed_error_not_internal(shop):
    b, sid = shop
    fail_first(b.manager.sessions[sid].page, 99, only="__kk")
    with pytest.raises(Timeout) as ei:
        b.manager.snapshot(sid)
    assert "navigating" in ei.value.message and "snapshot" in ei.value.hint.lower()


def test_other_evaluate_errors_are_not_swallowed_by_the_retry(shop):
    b, sid = shop
    fail_first(b.manager.sessions[sid].page, 1, message="Page.evaluate: SyntaxError: nope", only="__kk")
    with pytest.raises(Exception, match="SyntaxError"):
        b.manager.snapshot(sid)


def test_the_tool_reports_ok_through_the_executor_after_a_race(shop):
    b, sid = shop
    fail_first(b.manager.sessions[sid].page, 1, only="__kk")
    res = b.hands.executor.execute("browser_snapshot", {"session_id": sid}, Ctx(actor="user", user_text="x"))
    assert res.status == "ok", res


def test_resolving_an_element_survives_a_race_too(shop):
    b, sid = shop
    snap = b.manager.snapshot(sid)
    deals = next(e["ref"] for e in snap["elements"] if e["name"] == "Today's Deals")
    fail_first(b.manager.sessions[sid].page, 1, only="__kk")
    b.manager.hover(sid, deals)     # resolves the ref's position through the same retry


def test_a_missing_element_is_still_a_clean_stale_ref_not_a_retry_loop(shop):
    from kai.errors import StaleRef
    b, sid = shop
    b.manager.snapshot(sid)
    with pytest.raises((StaleRef, NotFound)):
        b.manager.hover(sid, "e9999")


def test_scrolling_survives_a_race(shop):
    b, sid = shop
    b.manager.open(b.manager.sessions[sid].page.url.split("/shop")[0] + "/scroll", session_id=sid)
    fail_first(b.manager.sessions[sid].page, 1, only="scrollY")
    assert b.manager.scroll(sid, 300)["scrolled"] == 300


# ---- a page that is still blank when the snapshot runs (amazon.in at t+0s: no title, no controls, no text) ------------------

BLANK = {"url": "https://shop.example.com/", "title": "", "text": "", "elements": [], "scroll": {"y": 0, "h": 0, "vh": 800}, "next": 1}


def blank_first(page, n):
    """The first `n` snapshot evaluations return a blank page, like a site that has not rendered yet."""
    real, left = page.evaluate, {"n": n, "calls": 0}

    async def evaluate(expr, *args, **kw):
        if "__kk" in str(expr) and "walk(" in str(expr):
            left["calls"] += 1
            if left["n"] > 0:
                left["n"] -= 1
                return dict(BLANK)
        return await real(expr, *args, **kw)
    page.evaluate = evaluate
    return left


def test_a_blank_page_is_given_a_moment_to_render_and_the_real_page_is_returned(shop):
    b, sid = shop
    left = blank_first(b.manager.sessions[sid].page, 3)
    snap = b.manager.snapshot(sid)
    assert snap["title"] == "Shop" and snap["elements"] and left["calls"] == 4
    assert not snap.get("blank")


def test_a_page_that_stays_blank_is_reported_as_blank_after_a_bounded_wait(shop, monkeypatch):
    import time

    from kai.browser import _manager_nav
    monkeypatch.setattr(_manager_nav, "BLANK_POLLS", (4, 0.05))
    b, sid = shop
    left = blank_first(b.manager.sessions[sid].page, 99)
    t0 = time.monotonic()
    snap = b.manager.snapshot(sid)
    assert snap.get("blank") is True and left["calls"] == 5 and time.monotonic() - t0 < 3


def test_a_page_with_text_but_no_controls_is_not_blank(shop):
    b, sid = shop
    page = b.manager.sessions[sid].page
    real = page.evaluate

    async def evaluate(expr, *args, **kw):
        if "__kk" in str(expr) and "walk(" in str(expr):
            return {**BLANK, "title": "Notice", "text": "This page has some words on it but nothing to click."}
        return await real(expr, *args, **kw)
    page.evaluate = evaluate
    snap = b.manager.snapshot(sid)
    assert not snap.get("blank")


def test_the_blank_note_tells_the_model_what_to_do():
    from kai.browser.snapshot import format_snapshot, format_tree
    snap = {**BLANK, "blank": True}
    for out in (format_snapshot(snap), format_tree(snap)):
        assert "looks empty" in out and "browser_wait" in out and "request_user" in out


def test_a_normal_snapshot_has_no_blank_note():
    from kai.browser.snapshot import format_snapshot
    snap = {**BLANK, "title": "Shop", "text": "Welcome to the shop, browse the deals below."}
    assert "looks empty" not in format_snapshot(snap)
