"""PX-20 / X-B4: console_log / network_log - bounded, and nothing secret-looking leaves them."""
import time

import pytest

from kai.audit import Audit
from kai.browser.fixtures import FixtureSite
from kai.browser.manager import BrowserManager
from kai.browser.redact import redact_text, redact_url
from kai.browser.tools import register_browser_tools
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.policy import Ctx
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import Risk, ToolRegistry


def test_redact_url_hides_sensitive_query_values_only():
    out = redact_url("https://x.com/a?token=SECRET&q=widget&api_key=K&page=2#frag")
    assert "SECRET" not in out and "=K&" not in out and "q=widget" in out and "page=2" in out


def test_redact_text_hides_bearer_jwt_and_key_value_secrets():
    t = redact_text("Authorization: Bearer abcdefghijklmnopqrstuv password=hunter2 ok eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abcdefghijkl cookie: sid=abc123")
    for leaked in ("abcdefghijklmnopqrstuv", "hunter2", "eyJhbGci", "abc123"):
        assert leaked not in t
    assert "ok" in t


pytest.importorskip("playwright.async_api")


@pytest.fixture(scope="module")
def site():
    s = FixtureSite().start()
    yield s
    s.stop()


@pytest.fixture(scope="module")
def mgr(tmp_path_factory, site):
    m = BrowserManager(tmp_path_factory.mktemp("logs"), allow_hosts=["127.0.0.1"])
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
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    reg = ToolRegistry()
    register_browser_tools(reg, mgr)
    e = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st, audit), KillSwitch(st))
    e.reg_ = reg
    e.execute("browser_open", {"url": site.base + "/logs"}, Ctx())
    time.sleep(0.8)
    return e


def test_tools_are_read_risk_and_untrusted(ex):
    for n in ("browser_console_log", "browser_network_log"):
        t = ex.reg_.get(n)
        assert t.risk is Risk.READ and t.untrusted_output


def test_console_log_is_redacted_and_bounded(ex):
    text = ex.execute("browser_console_log", {"limit": 200}, Ctx()).value.text
    assert "hello world" in text
    for leaked in ("abcdefghijklmnopqrstuvwxyz0123", "hunter2", "eyJhbGci"):
        assert leaked not in text
    assert len(ex.execute("browser_console_log", {}, Ctx()).value.text.splitlines()) <= 50  # default limit
    big = ex.execute("browser_console_log", {"limit": 200}, Ctx()).value.text
    assert len(big.splitlines()) <= 200 and "spam 299" in big and "spam 0\n" not in big  # only the newest are kept
    assert ex.execute("browser_console_log", {"limit": 1000}, Ctx()).status == "error"  # over the cap is refused


def test_network_log_shows_status_and_failures_without_secrets(ex):
    text = ex.execute("browser_network_log", {}, Ctx()).value.text
    assert "/price" in text and "q=widget" in text and "200" in text
    assert "SECRET123" not in text and "KEY456" not in text
    assert "/missing-thing" in text and "404" in text
    assert "cookie" not in text.lower() and "authorization" not in text.lower()  # headers are never recorded


def test_clear_empties_the_log(ex):
    ex.execute("browser_console_log", {"clear": True}, Ctx())
    assert "no console" in ex.execute("browser_console_log", {}, Ctx()).value.text.lower()
