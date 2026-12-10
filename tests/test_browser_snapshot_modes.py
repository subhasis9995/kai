"""PX-22 / X-B5: snapshot modes `full` / `tree` / `diff`, and the token saving of `tree` measured on the fixture pages."""
import pytest

from kai.audit import Audit
from kai.browser.fixtures import FixtureSite
from kai.browser.manager import BrowserManager
from kai.browser.snapshot import diff_snapshot, format_snapshot, format_tree
from kai.browser.tools import register_browser_tools
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.policy import Ctx
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import ToolRegistry

PAGES = ["/", "/form", "/login", "/price", "/popup", "/hover", "/frame"]


def el(ref, role="button", name="x", **kw):
    return {"ref": ref, "role": role, "name": name, "value": "", "checked": False, "disabled": False, "href": "",
            "tag": "", "type": "", **kw}


def snap(elements, url="http://h/", text="body text", title="T"):
    return {"url": url, "title": title, "text": text, "elements": elements, "truncated_elements": False,
            "scroll": {"y": 0, "h": 100, "vh": 50}}


def tokens(s: str) -> int:
    return max(1, len(s) // 4)  # the repo-wide estimate (chars / 4)


def test_tree_has_roles_names_values_refs_and_no_layout_noise():
    s = snap([el("e1", "link", "Home", href="/very/long/path/that/costs/tokens"), el("e2", "textbox", "Name", value="Ada"),
              el("e3", "checkbox", "I agree", checked=True), el("e4", "button", "Go", disabled=True)])
    t = format_tree(s)
    assert '[e1] link "Home"' in t and 'value="Ada"' in t and "checked" in t and "disabled" in t
    assert "href" not in t and "SCROLL" not in t and "body text" not in t


def test_diff_reports_added_removed_changed_and_falls_back_on_navigation():
    a = snap([el("e1", "link", "Home"), el("e2", "textbox", "Name"), el("e3", "button", "Old")])
    b = snap([el("e1", "link", "Home"), el("e2", "textbox", "Name", value="Ada"), el("e4", "button", "New")])
    d = diff_snapshot(a, b)
    assert '+ [e4] button "New"' in d and '- [e3] button "Old"' in d and '~ [e2] textbox "Name"' in d and "Ada" in d
    assert "[e1]" not in d  # unchanged elements are not repeated
    assert diff_snapshot(a, snap(b["elements"], url="http://h/other")) == format_snapshot(snap(b["elements"], url="http://h/other"), max_text=2500, max_elements=80)
    assert diff_snapshot(None, b) == format_snapshot(b, max_text=2500, max_elements=80)
    assert "no changes" in diff_snapshot(b, b).lower()


# ---- against the real fixture pages ------------------------------------------------------------------------------------
pytest.importorskip("playwright.async_api")


@pytest.fixture(scope="module")
def site():
    s = FixtureSite().start()
    yield s
    s.stop()


@pytest.fixture(scope="module")
def mgr(tmp_path_factory, site):
    m = BrowserManager(tmp_path_factory.mktemp("snapm"), allow_hosts=["127.0.0.1"])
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
    return e


def test_tree_saves_at_least_40_percent_of_tokens_on_fixture_pages(ex, site, mgr, capsys):
    sid = mgr.open(site.base + "/")["id"]
    full_total = tree_total = 0
    rows = []
    for path in PAGES:
        mgr.navigate(sid, site.base + path)
        snap_ = mgr.snapshot(sid)
        f, t = tokens(format_snapshot(snap_, max_text=2500, max_elements=80)), tokens(format_tree(snap_))
        full_total, tree_total = full_total + f, tree_total + t
        rows.append((path, f, t))
    saving = 1 - tree_total / full_total
    with capsys.disabled():
        print("\nPX-22 token measurement (chars/4): " + ", ".join(f"{p}: full={f} tree={t}" for p, f, t in rows)
              + f" | total full={full_total} tree={tree_total} saving={saving:.0%}")
    assert saving >= 0.40
    assert all(t < f for _, f, t in rows)


def test_snapshot_tool_modes_end_to_end(ex, site):
    ex.execute("browser_open", {"url": site.base + "/form"}, Ctx())
    full = ex.execute("browser_snapshot", {}, Ctx()).value.text
    assert "SCROLL:" in full  # default stays `full`
    tree = ex.execute("browser_snapshot", {"mode": "tree"}, Ctx()).value.text
    assert "SCROLL:" not in tree and 'textbox "Your name"' in tree
    first = ex.execute("browser_snapshot", {"mode": "diff"}, Ctx()).value.text  # the previous snapshot (any mode) is the baseline
    assert "no changes" in first.lower()
    ref = next(ln.split("]")[0][1:] for ln in tree.splitlines() if 'textbox "Your name"' in ln)
    ex.execute("browser_type", {"ref": ref, "text": "Ada"}, Ctx())
    changed = ex.execute("browser_snapshot", {"mode": "diff"}, Ctx()).value.text
    assert "~ [" in changed and "Ada" in changed and "Contact form" not in changed
    ex.execute("browser_open", {"url": site.base + "/price"}, Ctx())
    nav = ex.execute("browser_snapshot", {"mode": "diff"}, Ctx()).value.text
    assert "URL:" in nav and "Widget" in nav and "SCROLL:" in nav  # navigation -> full snapshot


def test_unknown_mode_is_a_validation_error(ex, site):
    ex.execute("browser_open", {"url": site.base + "/"}, Ctx())
    r = ex.execute("browser_snapshot", {"mode": "weird"}, Ctx())
    assert r.status == "error"
