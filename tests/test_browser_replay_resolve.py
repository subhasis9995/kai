"""PB-12 / BF-B1 + BF-A6: an approved action runs against the page as it is NOW. A dead ref is re-found by role + name (+ heading) only when
exactly one element matches on the same site; otherwise STALE_REF, the review is marked failed and nothing is done."""
import pytest
from tests.test_browser_flow_repro import (
    cleanup,  # noqa: F401 - fixture
    make_flow,
    site,  # noqa: F401 - fixture
    skip_if_no_browser,
)

from kai.errors import StaleRef
from kai.policy import Ctx


@pytest.fixture
def shop(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, interact=False, asks=lambda k, p: None)   # no grant: every interaction creates a review
    cleanup.append(b)
    skip_if_no_browser(b)
    return b, site


def go(b, srv, path):
    sid = b.manager.open(srv.base + path)["id"]
    return sid, b.manager.snapshot(sid)


def ref(snap, name, role=None, near=None):
    return next(e["ref"] for e in snap["elements"] if name in (e["name"] or "") and (role is None or e["role"] == role)
                and (near is None or e["near"] == near))


def propose(b, tool, args):
    res = b.hands.executor.execute(tool, args, Ctx(actor="user", user_text="x", autonomy=b.hands.autonomy()))
    assert res.status == "review", res
    return res.review_id


def hits(srv, path):
    return sum(1 for _, p in srv.state["hits"] if p == path)


def test_a_review_stores_what_the_ref_pointed_at(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    rid = propose(b, "browser_click", {"session_id": sid, "ref": ref(snap, "Today's Deals")})
    target = b.hands.reviews.get(rid)["target"]
    assert target["ref"]["role"] == "link" and target["ref"]["name"] == "Today's Deals" and target["_domain"] == "127.0.0.1"


def test_an_approval_after_a_reload_finds_the_same_link_again(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    rid = propose(b, "browser_click", {"session_id": sid, "ref": ref(snap, "Today's Deals")})
    b.manager.open(srv.base + "/shop?again=1", session_id=sid)       # every old ref is dead now
    res = b.hands.executor.resolve(rid, True)
    assert res.status == "ok", res
    assert b.manager.url_of(sid).endswith("/shop/deals")


def test_an_approval_with_a_live_ref_keeps_that_ref(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    rid = propose(b, "browser_click", {"session_id": sid, "ref": ref(snap, "Today's Deals")})
    assert b.hands.executor.resolve(rid, True).status == "ok"
    assert b.manager.url_of(sid).endswith("/shop/deals")


def test_an_approved_type_lands_in_the_re_found_field(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    rid = propose(b, "browser_type", {"session_id": sid, "ref": ref(snap, "Search shop"), "text": "mobiles", "submit": True})
    b.manager.open(srv.base + "/shop", session_id=sid)
    res = b.hands.executor.resolve(rid, True)
    assert res.status == "ok", res
    b.manager.wait_for(sid, text="12 results for mobiles", seconds=5)
    assert srv.state["searches"] == ["mobiles"]


def test_an_approved_select_and_drag_are_re_found(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/form")
    rid = propose(b, "browser_select", {"session_id": sid, "ref": ref(snap, "Topic"), "option": "Beta"})
    b.manager.open(srv.base + "/form", session_id=sid)
    assert b.hands.executor.resolve(rid, True).status == "ok"
    sid2, snap2 = go(b, srv, "/drag")
    rid2 = propose(b, "browser_drag", {"session_id": sid2, "ref_from": ref(snap2, "Card"), "ref_to": ref(snap2, "Zone")})
    b.manager.open(srv.base + "/drag", session_id=sid2)
    assert b.hands.executor.resolve(rid2, True).status == "ok"


def test_if_the_element_is_gone_nothing_runs_and_the_review_fails(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    rid = propose(b, "browser_click", {"session_id": sid, "ref": ref(snap, "Today's Deals")})
    b.manager.open(srv.base + "/shop/post-search", session_id=sid)      # a page without that link
    res = b.hands.executor.resolve(rid, True)
    assert res.status == "error" and res.error_code == "STALE_REF" and "Today's Deals" in res.reason
    assert b.hands.reviews.get(rid)["status"] == "failed"
    assert hits(srv, "/shop/deals") == 0


def test_two_possible_targets_are_refused_not_guessed(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop/dupes")
    rid = propose(b, "browser_click", {"session_id": sid, "ref": ref(snap, "Buy")})
    b.manager.open(srv.base + "/shop/dupes", session_id=sid)
    res = b.hands.executor.resolve(rid, True)
    assert res.status == "error" and res.error_code == "STALE_REF" and "2 matches" in res.reason
    assert hits(srv, "/shop/item/3") == 0 and hits(srv, "/shop/item/4") == 0


def test_the_heading_picks_the_right_one_of_two_same_named_links(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop/dupes")
    rid = propose(b, "browser_click", {"session_id": sid, "ref": ref(snap, "See more", near="Tablets")})
    b.manager.open(srv.base + "/shop/dupes", session_id=sid)
    assert b.hands.executor.resolve(rid, True).status == "ok"
    assert b.manager.url_of(sid).endswith("/shop/item/2")        # Tablets, not Phones


def test_a_page_that_moved_to_another_site_is_refused(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    rid = propose(b, "browser_click", {"session_id": sid, "ref": ref(snap, "Today's Deals")})
    tool = b.hands.registry.get("browser_click")
    target = b.hands.reviews.get(rid)["target"]
    target["_domain"] = "some-other-site.example"
    with pytest.raises(StaleRef):
        import asyncio
        asyncio.run(_call(tool.rebind_fn, {"session_id": sid, "ref": ref(snap, "Today's Deals")}, target))


async def _call(fn, *a):
    return await fn(*a)


def test_a_tool_without_hooks_is_unaffected(shop):
    b, srv = shop
    sid, _ = go(b, srv, "/shop")
    assert b.hands.registry.get("browser_scroll").rebind_fn is None
    assert b.hands.registry.get("browser_scroll").target_fn is None


def test_the_review_api_row_carries_the_target(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    rid = propose(b, "browser_click", {"session_id": sid, "ref": ref(snap, "Today's Deals")})
    row = next(r for r in b.hands.reviews.pending() if r["id"] == rid)
    assert row["target"]["ref"]["name"] == "Today's Deals"
