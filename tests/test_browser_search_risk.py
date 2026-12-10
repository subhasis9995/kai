"""PB-10 / BF-A4 + BF-Q3: typing a query and submitting it in a plain same-site GET search form is a read-like navigation, so it must not
cost a human approval. Everything that only LOOKS like a search (POST, cross-site, script-driven, password/file/non-search forms, risky
button names) must stay an external write. Real browser, "shop" fixture."""
import pytest
from tests.test_browser_flow_repro import (
    cleanup,  # noqa: F401 - fixture
    make_flow,
    site,  # noqa: F401 - fixture
    skip_if_no_browser,
)

from kai.browser.tools import register_browser_tools
from kai.policy import Ctx
from kai.tools_registry import Risk, ToolRegistry


@pytest.fixture
def shop(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, interact=True, asks=lambda k, p: None)
    cleanup.append(b)
    skip_if_no_browser(b)
    return b, site


def go(b, srv, path):
    sid = b.manager.open(srv.base + path)["id"]
    return sid, b.manager.snapshot(sid)


def ref(snap, name, role=None):
    return next(e["ref"] for e in snap["elements"] if name in (e["name"] or "") and (role is None or e["role"] == role))


def risk(b, tool, args):
    return b.hands.registry.get(tool).effective(args).risk


def type_submit(b, sid, snap, name="Search shop", text="mobiles"):
    return risk(b, "browser_type", {"session_id": sid, "ref": ref(snap, name), "text": text, "submit": True})


# ---- the harmless case -------------------------------------------------------------------------------------------------

def test_type_and_submit_in_a_same_site_get_search_box_is_not_an_external_write(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    assert type_submit(b, sid, snap) <= Risk.WRITE_LOCAL


def test_clicking_the_submit_button_of_that_search_form_is_local(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    assert risk(b, "browser_click", {"session_id": sid, "ref": ref(snap, "Go", "button")}) <= Risk.WRITE_LOCAL


def test_enter_after_typing_in_the_search_box_is_local(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    b.manager.type(sid, ref(snap, "Search shop"), "mobiles")
    assert risk(b, "browser_press", {"session_id": sid, "key": "Enter"}) <= Risk.WRITE_LOCAL


def test_enter_after_clicking_into_the_search_box_is_local(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    b.manager.click(sid, ref(snap, "Search shop"))
    assert risk(b, "browser_press", {"session_id": sid, "key": "Enter"}) <= Risk.WRITE_LOCAL


def test_typing_without_submitting_is_unchanged(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    assert risk(b, "browser_type", {"session_id": sid, "ref": ref(snap, "Search shop"), "text": "x"}) == Risk.WRITE_LOCAL


# ---- look-alikes: all stay external (BF-Q3) ----------------------------------------------------------------------------

@pytest.mark.parametrize("path", ["/shop/post-search", "/shop/cross-search", "/shop/js-search", "/shop/js-action",
                                  "/shop/login-get", "/shop/upload-search"])
def test_look_alike_search_forms_stay_external_when_submitted_by_typing(shop, path):
    b, srv = shop
    sid, snap = go(b, srv, path)
    assert type_submit(b, sid, snap) >= Risk.WRITE_EXTERNAL, path


@pytest.mark.parametrize("path,button", [("/shop/post-search", "Search"), ("/shop/cross-search", "Go"),
                                         ("/shop/js-action", "Go"), ("/shop/login-get", "Go"),
                                         ("/shop/upload-search", "Go"), ("/shop/subscribe", "Join"),
                                         ("/shop/search-and-share", "Search and share")])
def test_submit_buttons_of_look_alike_forms_stay_external(shop, path, button):
    b, srv = shop
    sid, snap = go(b, srv, path)
    assert risk(b, "browser_click", {"session_id": sid, "ref": ref(snap, button, "button")}) >= Risk.WRITE_EXTERNAL, path


@pytest.mark.parametrize("path", ["/shop/post-search", "/shop/cross-search", "/shop/js-search", "/shop/login-get"])
def test_enter_after_typing_in_a_look_alike_stays_external(shop, path):
    b, srv = shop
    sid, snap = go(b, srv, path)
    b.manager.type(sid, ref(snap, "Search shop"), "mobiles")
    assert risk(b, "browser_press", {"session_id": sid, "key": "Enter"}) >= Risk.WRITE_EXTERNAL, path


def test_a_non_search_get_form_stays_external(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop/subscribe")
    ref_email = ref(snap, "Your email")
    assert risk(b, "browser_type", {"session_id": sid, "ref": ref_email, "text": "a@b.co", "submit": True}) >= Risk.WRITE_EXTERNAL


def test_login_username_submit_stays_external(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/login")
    assert risk(b, "browser_type", {"session_id": sid, "ref": ref(snap, "Username"), "text": "me", "submit": True}) >= Risk.WRITE_EXTERNAL


def test_password_typing_is_still_credential_level_even_in_a_search_form(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop/login-get")
    assert risk(b, "browser_type", {"session_id": sid, "ref": ref(snap, "Password"), "text": "x", "submit": True}) == Risk.CREDENTIAL


def test_a_long_query_is_not_downgraded(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    assert type_submit(b, sid, snap, text="x" * 200) >= Risk.WRITE_EXTERNAL


def test_purchase_click_stays_financial_or_external(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop/checkout")
    assert risk(b, "browser_click", {"session_id": sid, "ref": ref(snap, "Buy now", "button")}) >= Risk.WRITE_EXTERNAL


def test_enter_with_nothing_focused_stays_external(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    assert risk(b, "browser_press", {"session_id": sid, "key": "Enter"}) >= Risk.WRITE_EXTERNAL


def test_enter_after_a_navigation_forgets_the_search_focus(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    b.manager.type(sid, ref(snap, "Search shop"), "mobiles")
    b.manager.open(srv.base + "/shop/post-search", session_id=sid)
    assert risk(b, "browser_press", {"session_id": sid, "key": "Enter"}) >= Risk.WRITE_EXTERNAL


def test_enter_after_clicking_a_link_forgets_the_search_focus(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    b.manager.type(sid, ref(snap, "Search shop"), "mobiles")
    snap = b.manager.snapshot(sid)
    b.manager.click(sid, ref(snap, "Today's Deals", "link"))
    assert risk(b, "browser_press", {"session_id": sid, "key": "Enter"}) >= Risk.WRITE_EXTERNAL


def test_a_site_imported_from_the_users_profile_stays_external_even_for_search(shop):
    b, srv = shop

    class Imported:
        def is_imported(self, host):
            return True
    reg = ToolRegistry()
    register_browser_tools(reg, b.manager, importer=Imported())
    sid, snap = go(b, srv, "/shop")
    eff = reg.get("browser_type").effective({"session_id": sid, "ref": ref(snap, "Search shop"), "text": "x", "submit": True})
    assert eff.risk >= Risk.WRITE_EXTERNAL


# ---- end to end through the policy engine ------------------------------------------------------------------------------

def run(b, tool, args, tainted=True):
    ctx = Ctx(actor="user", user_text="x", autonomy=b.hands.autonomy())
    ctx.tainted = tainted  # a /browse run is tainted as soon as it has read a page
    return b.hands.executor.execute(tool, args, ctx)


def test_search_runs_without_a_review_on_an_allowed_site_even_when_the_run_is_tainted(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    res = run(b, "browser_type", {"session_id": sid, "ref": ref(snap, "Search shop"), "text": "mobiles", "submit": True})
    assert res.status == "ok", res
    b.manager.wait_for(sid, text="12 results for mobiles", seconds=5)
    assert srv.state["searches"] == ["mobiles"]


def test_a_post_look_alike_is_still_reviewed_on_an_allowed_site(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop/post-search")
    res = run(b, "browser_type", {"session_id": sid, "ref": ref(snap, "Search shop"), "text": "mobiles", "submit": True})
    assert res.status == "review"
    assert srv.state["posts"] == []


def test_the_first_interaction_with_a_site_is_still_reviewed_even_for_a_search(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, interact=False, asks=lambda k, p: None)
    cleanup.append(b)
    skip_if_no_browser(b)
    sid, snap = go(b, site, "/shop")
    res = run(b, "browser_type", {"session_id": sid, "ref": ref(snap, "Search shop"), "text": "mobiles", "submit": True})
    assert res.status == "review" and "first 'interact' use of" in res.reason
