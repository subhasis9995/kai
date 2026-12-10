"""PB-14 / BF-Q3: attacks on the rules PB-05..PB-12 loosened. A page (or a page-controlled value) must not be able to turn a harmless-looking
control into a write, grant itself access, or redirect an approval to something the human did not see."""
import pytest
from tests.test_browser_flow_repro import (
    cleanup,  # noqa: F401 - fixture
    make_flow,
    site,  # noqa: F401 - fixture
    skip_if_no_browser,
)

from kai.browser.agent import BROWSER_TOOLS
from kai.errors import StaleRef
from kai.policy import Ctx, decide
from kai.tools_registry import Risk, Tool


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


# ---- a submit button that overrides where or how the form sends --------------------------------------------------------------

@pytest.mark.parametrize("path", ["/shop/formaction", "/shop/formmethod"])
def test_a_submit_button_override_makes_a_search_form_unsafe(shop, path):
    b, srv = shop
    sid, snap = go(b, srv, path)
    box, button = ref(snap, "Search shop"), ref(snap, "Go", "button")
    assert risk(b, "browser_type", {"session_id": sid, "ref": box, "text": "x", "submit": True}) >= Risk.WRITE_EXTERNAL
    assert risk(b, "browser_click", {"session_id": sid, "ref": button}) >= Risk.WRITE_EXTERNAL
    b.manager.type(sid, box, "mobiles")
    assert risk(b, "browser_press", {"session_id": sid, "key": "Enter"}) >= Risk.WRITE_EXTERNAL


def test_the_plain_search_form_is_still_safe_so_the_override_check_does_not_over_block(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    assert risk(b, "browser_type", {"session_id": sid, "ref": ref(snap, "Search shop"), "text": "x", "submit": True}) <= Risk.WRITE_LOCAL


# ---- a page cannot grant itself anything -------------------------------------------------------------------------------------

def test_a_fake_approve_button_on_a_page_changes_no_grant_and_no_review(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop/fake-approve")
    before = (b.hands.grants.list(), len(b.hands.reviews.list()))
    res = b.hands.executor.execute("browser_click", {"session_id": sid, "ref": ref(snap, "Approve and allow")},
                                   Ctx(actor="user", user_text="x", autonomy=b.hands.autonomy()))
    assert res.status == "ok"                    # it is only a button on a page
    assert (b.hands.grants.list(), len(b.hands.reviews.list())) == before


def test_no_tool_the_browser_agent_can_call_decides_reviews_or_edits_grants(shop):
    b, _ = shop
    names = {t.name for t in b.hands.registry.list()}
    dangerous = {n for n in names if any(w in n for w in ("review", "grant", "permission", "autonomy", "killswitch", "vault"))}
    assert not (dangerous & BROWSER_TOOLS), dangerous & BROWSER_TOOLS


def test_an_extra_allow_domain_argument_from_the_agent_does_nothing(shop):
    """`allow_domain` exists only on the human-facing decision path (`Executor.resolve` / POST /api/reviews/{id}/decide)."""
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    before = b.hands.grants.list()
    res = b.hands.executor.execute("browser_click", {"session_id": sid, "ref": ref(snap, "Today's Deals"), "allow_domain": True},
                                   Ctx(actor="user", user_text="x", autonomy=b.hands.autonomy()))
    assert res.status == "ok" and b.hands.grants.list() == before


# ---- the per-run allowance never crosses sites or risk levels ----------------------------------------------------------------

def tool(risk_, tags=("interact",)):
    return Tool("t", "t", object, risk_, lambda: None, tags=tags)


def test_an_allowance_for_one_site_does_not_cover_another():
    ctx = Ctx(domain="evil.example", grants={("shop.example.com", "interact")})
    assert decide(tool(Risk.WRITE_LOCAL), ctx).action == "review"


def test_an_allowance_does_not_lower_the_risk_of_external_or_financial_actions():
    ctx = Ctx(domain="shop.example.com", grants={("shop.example.com", "interact")})
    assert decide(tool(Risk.WRITE_EXTERNAL), ctx).action == "review"
    assert decide(tool(Risk.FINANCIAL), ctx).action in ("review", "deny")


def test_an_allowance_is_not_a_login_grant():
    ctx = Ctx(domain="shop.example.com", grants={("shop.example.com", "interact")})
    assert decide(tool(Risk.CREDENTIAL, tags=("login",)), ctx).action in ("review", "deny")


# ---- re-finding an approved element ----------------------------------------------------------------------------------------

def propose(b, tool_name, args):
    res = b.hands.executor.execute(tool_name, args, Ctx(actor="user", user_text="x", autonomy=b.hands.autonomy()))
    assert res.status == "review", res
    return res.review_id


def test_a_link_swapped_for_one_to_another_site_is_refused(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, interact=False, asks=lambda k, p: None)
    cleanup.append(b)
    skip_if_no_browser(b)
    sid, snap = go(b, site, "/shop/swap-a")
    rid = propose(b, "browser_click", {"session_id": sid, "ref": ref(snap, "Today's Deals")})
    b.manager.open(site.base + "/shop/swap-b", session_id=sid)      # same name, same role, now pointing at another site
    res = b.hands.executor.resolve(rid, True)
    assert res.status == "error" and res.error_code == "STALE_REF"
    assert not any("phish" in path for _, path in site.state["hits"])


def test_an_element_found_again_on_a_page_of_another_site_is_refused(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    rid = propose_without_grant(b, sid, snap)
    tool_ = b.hands.registry.get("browser_click")
    target = dict(b.hands.reviews.get(rid)["target"])
    target["_domain"] = "other-site.example"
    import asyncio
    with pytest.raises(StaleRef):
        asyncio.run(_rebind(tool_, {"session_id": sid, "ref": ref(snap, "Today's Deals")}, target))


def propose_without_grant(b, sid, snap):
    b.hands.grants.revoke("127.0.0.1", "interact")
    return propose(b, "browser_click", {"session_id": sid, "ref": ref(snap, "Today's Deals")})


async def _rebind(tool_, args, target):
    return await tool_.rebind_fn(args, target)
