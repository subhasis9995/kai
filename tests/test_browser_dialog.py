"""PX-18 / X-B4: JS dialogs are reported and controllable (`browser_dialog`), not blindly dismissed."""
import time

import pytest

from kai.audit import Audit
from kai.browser.fixtures import FixtureSite
from kai.browser.manager import BrowserManager
from kai.browser.tools import register_browser_tools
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
    m = BrowserManager(tmp_path_factory.mktemp("dlg"), allow_hosts=["127.0.0.1"])
    try:
        m.close(m.open(site.base + "/")["id"])
    except Exception as e:  # noqa: BLE001
        m.close_all()
        pytest.skip(f"no usable browser: {e}")
    yield m
    m.close_all()


@pytest.fixture
def ex(tmp_path, mgr, site):
    for sid in list(mgr.sessions):
        mgr.close(sid)
    mgr.dialog_grace = 15.0
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    reg = ToolRegistry()
    register_browser_tools(reg, mgr)
    e = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st, audit), KillSwitch(st))
    e.grants.allow("127.0.0.1", "interact")
    e.reg_ = reg
    e.execute("browser_open", {"url": site.base + "/dialog"}, Ctx())
    return e


def ref(ex, name):
    snap = ex.execute("browser_snapshot", {}, Ctx()).value.text
    return next(ln.split("]")[0][1:] for ln in snap.splitlines() if f'button "{name}"' in ln)


def answer(ex, **args):
    """accept on a confirm/prompt is an external write: it needs the human's approval (resolved here)."""
    r = ex.execute("browser_dialog", args, Ctx())
    return ex.resolve(r.review_id, True) if r.status == "review" else r


def out(ex):
    return ex.execute("browser_read", {}, Ctx()).value.text


def test_click_that_opens_a_dialog_returns_and_reports_it(ex):
    r = ex.execute("browser_click", {"ref": ref(ex, "Ask")}, Ctx())
    assert r.ok and "dialog" in r.value.text.lower() and "Delete everything?" in r.value.text
    again = ex.execute("browser_snapshot", {}, Ctx())  # must not hang behind the open dialog
    assert again.ok and "Delete everything?" in again.value.text and "browser_dialog" in again.value.text


def test_accept_and_dismiss_reach_the_page(ex):
    ex.execute("browser_click", {"ref": ref(ex, "Ask")}, Ctx())
    assert answer(ex, action="accept").ok
    assert "yes" in out(ex)
    ex.execute("browser_click", {"ref": ref(ex, "Ask")}, Ctx())
    assert ex.execute("browser_dialog", {"action": "dismiss"}, Ctx()).ok
    assert "no" in out(ex)


def test_prompt_text_is_passed_on_accept(ex):
    ex.execute("browser_click", {"ref": ref(ex, "Prompt")}, Ctx())
    assert answer(ex, action="accept", text="Ada").ok
    assert "name:Ada" in out(ex)


def test_unhandled_dialog_is_dismissed_after_the_grace_period_and_reported(ex, mgr):
    mgr.dialog_grace = 0.3
    ex.execute("browser_click", {"ref": ref(ex, "Ask")}, Ctx())
    time.sleep(1.0)
    snap = ex.execute("browser_snapshot", {}, Ctx()).value.text
    assert "auto-dismissed" in snap and "Delete everything?" in snap
    assert "auto-dismissed" not in ex.execute("browser_snapshot", {}, Ctx()).value.text  # reported once


def test_dialog_tool_without_a_dialog_is_a_clear_error(ex):
    r = ex.execute("browser_dialog", {"action": "accept"}, Ctx())
    assert r.status == "error" and "no dialog" in r.reason.lower()


def test_accepting_is_riskier_than_dismissing(ex):
    t = ex.reg_.get("browser_dialog")
    assert t.effective({"action": "dismiss"}).risk is Risk.WRITE_LOCAL
    ex.execute("browser_click", {"ref": ref(ex, "Ask")}, Ctx())
    assert t.effective({"action": "accept"}).risk is Risk.WRITE_EXTERNAL  # a confirm() is open
