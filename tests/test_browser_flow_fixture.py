"""PB-01 / BF-Q1: the "shop" fixture really exhibits the conditions that broke the Amazon run (checked in a real browser)."""
import pytest

from kai.browser.fixtures import FixtureSite, respond
from kai.browser.manager import BrowserManager
from kai.errors import NotFound

pytest.importorskip("playwright.async_api")


@pytest.fixture(scope="module")
def site():
    s = FixtureSite().start()
    yield s
    s.stop()


@pytest.fixture(scope="module")
def mgr(tmp_path_factory, site):
    m = BrowserManager(tmp_path_factory.mktemp("shop"), allow_hosts=["127.0.0.1"])
    try:
        m.close(m.open(site.base + "/shop")["id"])
    except Exception as e:  # noqa: BLE001
        m.close_all()
        pytest.skip(f"no usable browser: {e}")
    yield m
    m.close_all()


@pytest.fixture
def sid(mgr, site):
    for s in list(mgr.sessions):
        mgr.close(s)
    site.state["searches"] = []
    site.state["posts"].clear()
    return mgr.open(site.base + "/shop")["id"]


def ref_of(snap, role, name):
    return next(e["ref"] for e in snap["elements"] if e["role"] == role and name in (e["name"] or ""))


def test_home_has_cookie_banner_nav_and_search(mgr, sid):
    snap = mgr.snapshot(sid)
    names = {(e["role"], e["name"]) for e in snap["elements"]}
    assert ("button", "Reject all") in names and ("button", "Accept all") in names
    assert any(r == "link" and n == "Today's Deals" for r, n in names)
    assert any("Search shop" in (n or "") for _, n in names)


def test_typing_replaces_the_input_so_the_old_ref_goes_stale(mgr, sid):
    """B-02 trigger: an autosuggest-style box swaps its element on every keystroke."""
    snap = mgr.snapshot(sid)
    old = ref_of(snap, "searchbox", "Search shop") if any(e["role"] == "searchbox" for e in snap["elements"]) \
        else next(e["ref"] for e in snap["elements"] if "Search shop" in (e["name"] or ""))
    mgr.type(sid, old, "mob")
    with pytest.raises(NotFound):
        mgr.type(sid, old, "mobiles")  # the element behind `old` no longer exists
    fresh = mgr.snapshot(sid)
    new = next(e["ref"] for e in fresh["elements"] if "Search shop" in (e["name"] or ""))
    assert new != old


def test_typing_without_submit_does_not_search_and_enter_does(mgr, sid, site):
    """B-03 trigger: the search only happens when the form is submitted."""
    snap = mgr.snapshot(sid)
    ref = next(e["ref"] for e in snap["elements"] if "Search shop" in (e["name"] or ""))
    mgr.type(sid, ref, "mobiles")
    assert site.state["searches"] == []
    mgr.press(sid, "Enter")
    mgr.wait_for(sid, text="12 results for mobiles", seconds=5)
    assert site.state["searches"] == ["mobiles"]
    assert "12 results for mobiles" in mgr.read(sid)["text"]


def test_results_finish_loading_late(mgr, sid, site):
    mgr.open(site.base + "/shop/search?q=phones", session_id=sid)
    assert "Late arrival phone" not in mgr.read(sid)["text"]
    mgr.wait_for(sid, text="Late arrival phone", seconds=3)
    assert "Late arrival phone" in mgr.read(sid)["text"]


def test_long_page_puts_the_search_button_beyond_the_first_80_elements(mgr, sid, site):
    mgr.open(site.base + "/shop/long", session_id=sid)
    elements = mgr.snapshot(sid)["elements"]
    idx = next(i for i, e in enumerate(elements) if e["role"] == "button" and e["name"] == "Search")
    assert idx >= 80, idx


def test_dismissing_the_cookie_banner_removes_it(mgr, sid):
    snap = mgr.snapshot(sid)
    mgr.click(sid, ref_of(snap, "button", "Reject all"))
    assert all(e["name"] != "Reject all" for e in mgr.snapshot(sid)["elements"])


def test_pages_that_must_stay_reviewed_exist_and_post():
    state = {"hits": [], "posts": []}
    code, body, *_ = respond(state, "GET", "/shop/checkout")
    assert code == 200 and b"Buy now" in body
    respond(state, "POST", "/shop/buy", b"x=1")
    code, body, *_ = respond(state, "GET", "/shop/post-search")
    assert b"method='post'" in body and b"role='search'" in body
    assert state["posts"] == [{"path": "/shop/buy", "data": {"x": "1"}}]


def test_popup_link_opens_a_new_tab_target():
    _, body, *_ = respond({"hits": [], "posts": []}, "GET", "/shop/popup")
    assert b"target='_blank'" in body
