"""PX-17 / X-B2: per-session tab registry - popup/_blank capture, tabs_list/tab_new/tab_switch/tab_close, egress on every tab."""
import pytest

from kai.audit import Audit
from kai.browser.fixtures import FixtureSite
from kai.browser.manager import BrowserManager
from kai.browser.tools import register_browser_tools
from kai.errors import BlockedUrl, NotFound, Validation
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.policy import Ctx
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import Risk, ToolRegistry

pytest.importorskip("playwright.async_api")


@pytest.fixture(scope="module")
def site():
    s = FixtureSite().start()
    yield s
    s.stop()


@pytest.fixture(scope="module")
def mgr(tmp_path_factory, site):
    m = BrowserManager(tmp_path_factory.mktemp("tabs"), allow_hosts=["127.0.0.1"])
    try:
        m.close(m.open(site.base + "/")["id"])
    except Exception as e:  # noqa: BLE001
        m.close_all()
        pytest.skip(f"no usable browser: {e}")
    yield m
    m.close_all()


@pytest.fixture
def sid(mgr, site):
    for s in list(mgr.sessions):
        mgr.close(s)
    return mgr.open(site.base + "/popup")["id"]


def titles(mgr, sid):
    return [t["title"] for t in mgr.tabs(sid)]


def test_a_fresh_session_has_one_active_tab(mgr, sid):
    tabs = mgr.tabs(sid)
    assert len(tabs) == 1 and tabs[0]["active"] and tabs[0]["tab_id"] and tabs[0]["title"] == "Popup"


def test_target_blank_click_is_tracked_and_becomes_active(mgr, sid):
    snap = mgr.snapshot(sid)
    ref = next(e["ref"] for e in snap["elements"] if e.get("name") == "Open form")
    mgr.click(sid, ref)
    tabs = mgr.tabs(sid)
    assert len(tabs) == 2 and sorted(titles(mgr, sid)) == ["Contact", "Popup"]
    assert next(t for t in tabs if t["active"])["title"] == "Contact"


def test_window_open_popup_is_tracked(mgr, sid):
    snap = mgr.snapshot(sid)
    mgr.click(sid, next(e["ref"] for e in snap["elements"] if e.get("name") == "Pop price"))
    assert "Widget" in titles(mgr, sid) and len(mgr.tabs(sid)) == 2


def test_switch_and_close_tabs(mgr, sid, site):
    first = mgr.tabs(sid)[0]["tab_id"]
    new = mgr.tab_new(sid, site.base + "/price")
    assert new["title"] == "Widget" and next(t for t in mgr.tabs(sid) if t["active"])["tab_id"] == new["tab_id"]
    assert mgr.tab_switch(sid, first)["title"] == "Popup"
    assert mgr.read(sid)["title"] == "Popup"  # the default target follows the active tab
    mgr.tab_close(sid, new["tab_id"])
    assert [t["tab_id"] for t in mgr.tabs(sid)] == [first]
    with pytest.raises(Validation):
        mgr.tab_close(sid, first)  # the last tab stays; close the session instead
    with pytest.raises(NotFound):
        mgr.tab_switch(sid, "t999")


def test_closing_the_active_tab_activates_a_remaining_one(mgr, sid, site):
    first = mgr.tabs(sid)[0]["tab_id"]
    new = mgr.tab_new(sid, site.base + "/price")
    mgr.tab_close(sid, new["tab_id"])
    assert next(t for t in mgr.tabs(sid) if t["active"])["tab_id"] == first


def test_egress_guard_applies_to_new_tabs(mgr, sid):
    with pytest.raises(BlockedUrl):
        mgr.tab_new(sid, "http://10.0.0.5/")
    assert len(mgr.tabs(sid)) == 1


# ---- tools --------------------------------------------------------------------------------------------------------
@pytest.fixture
def ex(tmp_path, mgr):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    reg = ToolRegistry()
    register_browser_tools(reg, mgr)
    e = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st, audit), KillSwitch(st))
    e.reg_ = reg
    return e


def test_tab_tools_registered_with_risk(ex):
    assert ex.reg_.get("browser_tabs_list").risk is Risk.READ
    assert ex.reg_.get("browser_tab_new").risk is Risk.READ
    assert ex.reg_.get("browser_tab_switch").risk is Risk.READ
    assert ex.reg_.get("browser_tab_close").risk is Risk.WRITE_LOCAL


def test_tab_tools_round_trip(ex, sid, site):
    listed = ex.execute("browser_tabs_list", {}, Ctx())
    assert listed.ok and "Popup" in listed.value.text
    new = ex.execute("browser_tab_new", {"url": site.base + "/price"}, Ctx())
    assert new.ok and "Widget" in new.value.text
    first = ex.execute("browser_tabs_list", {}, Ctx()).value.text.splitlines()[0].split()[0].strip("[]*")
    assert ex.execute("browser_tab_switch", {"tab_id": first}, Ctx()).ok
    blocked = ex.execute("browser_tab_new", {"url": "http://10.0.0.5/"}, Ctx())
    assert blocked.status == "error" and blocked.error_code == "BLOCKED_URL"

