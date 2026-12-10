"""PX-19 / X-B4: drag, upload (path allowlist), element screenshot, wait_idle, pdf_export."""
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
    root = tmp_path_factory.mktemp("more")
    m = BrowserManager(root, allow_hosts=["127.0.0.1"])
    m.upload_roots = [root / "uploads"]
    (root / "uploads").mkdir()
    try:
        m.close(m.open(site.base + "/")["id"])
    except Exception as e:  # noqa: BLE001
        m.close_all()
        pytest.skip(f"no usable browser: {e}")
    yield m
    m.close_all()


@pytest.fixture
def ex(tmp_path, mgr):
    for sid in list(mgr.sessions):
        mgr.close(sid)
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    reg = ToolRegistry()
    register_browser_tools(reg, mgr)
    e = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st, audit), KillSwitch(st))
    e.grants.allow("127.0.0.1", "interact")
    e.reg_, e.mgr_ = reg, mgr
    return e


def ref(ex, needle):
    snap = ex.execute("browser_snapshot", {}, Ctx()).value.text
    return next(ln.split("]")[0][1:] for ln in snap.splitlines() if needle in ln)


def test_registered_with_risk(ex):
    assert ex.reg_.get("browser_drag").risk is Risk.WRITE_LOCAL
    assert ex.reg_.get("browser_upload").risk is Risk.WRITE_LOCAL
    assert ex.reg_.get("browser_wait_idle").risk is Risk.READ
    assert ex.reg_.get("browser_pdf_export").risk is Risk.READ


def test_drag_moves_between_two_refs_and_rejects_bad_refs(ex, site):
    ex.execute("browser_open", {"url": site.base + "/drag"}, Ctx())
    r = ex.execute("browser_drag", {"ref_from": ref(ex, '"Card"'), "ref_to": ref(ex, '"Zone"')}, Ctx())
    assert r.ok
    assert "dropped" in ex.execute("browser_read", {}, Ctx()).value.text
    bad = ex.execute("browser_drag", {"ref_from": "e999", "ref_to": ref(ex, '"Zone"')}, Ctx())
    assert bad.status == "error" and "no element with ref" in bad.reason


def test_upload_inside_the_allowlist_works_outside_is_refused(ex, site, tmp_path):
    ex.execute("browser_open", {"url": site.base + "/upload"}, Ctx())
    ok_file = ex.mgr_.upload_roots[0] / "hello.txt"
    ok_file.write_text("hi")
    f = ref(ex, "Pick a file")
    assert ex.execute("browser_upload", {"ref": f, "path": str(ok_file)}, Ctx()).ok
    assert "file:hello.txt" in ex.execute("browser_read", {}, Ctx()).value.text
    secret = tmp_path / "secret.txt"
    secret.write_text("x")
    for bad in (str(secret), str(ex.mgr_.upload_roots[0] / ".." / "secret.txt"), "/etc/passwd"):
        r = ex.execute("browser_upload", {"ref": f, "path": bad}, Ctx())
        assert r.status in ("error", "denied") and "allowed" in r.reason.lower()


def test_upload_to_a_non_file_input_is_a_validation_error(ex, site):
    ex.execute("browser_open", {"url": site.base + "/form"}, Ctx())
    f = ex.mgr_.upload_roots[0] / "a.txt"
    f.write_text("a")
    r = ex.execute("browser_upload", {"ref": ref(ex, 'textbox "Your name"'), "path": str(f)}, Ctx())
    assert r.status == "error" and "file input" in r.reason.lower()


def test_element_screenshot_is_smaller_than_the_page(ex, site):
    ex.execute("browser_open", {"url": site.base + "/drag"}, Ctx())
    full = ex.execute("browser_screenshot", {}, Ctx()).value
    el = ex.execute("browser_screenshot", {"ref": ref(ex, '"Zone"')}, Ctx()).value
    size = lambda t: int(t.split("(")[-1].split(" ")[0])  # noqa: E731
    assert size(el) < size(full)


def test_wait_idle_and_pdf_export(ex, site):
    ex.execute("browser_open", {"url": site.base + "/price"}, Ctx())
    assert "idle" in ex.execute("browser_wait_idle", {}, Ctx()).value.lower()
    r = ex.execute("browser_pdf_export", {}, Ctx())
    assert r.ok
    path = r.value.split("saved: ")[1].split(" ")[0]
    assert open(path, "rb").read(5) == b"%PDF-"


def test_pdf_export_is_not_registered_when_the_browser_is_headed(tmp_path):
    m = BrowserManager(tmp_path / "h", headless=False)
    reg = ToolRegistry()
    register_browser_tools(reg, m)
    assert "browser_pdf_export" not in [t.name for t in reg.list()]
