"""PB-04: what invalidates a snapshot ref, measured in a real browser against the "shop" fixture (analysis B-02, B-16).

Unmarked tests state facts that hold TODAY and that the design in SPEC-browserflow BF-B1..B3 builds on. `xfail(strict=True)` tests
describe the wanted behaviour; the fix task removes the marker."""
import pytest
from tests.test_browser_flow_repro import (
    J,
    cleanup,  # noqa: F401 - fixture
    make_flow,
    site,  # noqa: F401 - fixture
    skip_if_no_browser,
)

from kai.errors import NotFound
from kai.policy import Ctx


def alive(mgr, sid, ref):
    try:
        mgr.hover(sid, ref)  # READ-level probe: resolves the ref in the page and moves the mouse
        return True
    except NotFound:
        return False


def refs(snap):
    return {e["name"]: e["ref"] for e in snap["elements"] if e["name"]}


@pytest.fixture
def shop(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, interact=True, asks=lambda k, p: J(final="x"))
    cleanup.append(b)
    skip_if_no_browser(b)
    sid = b.manager.open(site.base + "/shop")["id"]
    old = refs(b.manager.snapshot(sid))
    return b, sid, old, site


def test_navigation_kills_every_old_ref_but_the_cache_keeps_them(shop):
    b, sid, old, srv = shop
    b.manager.click(sid, old["Today's Deals"])
    assert all(not alive(b.manager, sid, r) for n, r in old.items() if n in ("Home", "Today's Deals", "Go"))
    # the pre-review check (`check_ref`) only looks at this cache, so it keeps accepting refs that no longer exist
    assert all(r in b.manager.sessions[sid].elements for n, r in old.items() if n in ("Home", "Today's Deals", "Go"))


def test_reload_of_the_same_url_kills_every_ref(shop):
    b, sid, old, srv = shop
    b.manager.open(srv.base + "/shop", session_id=sid)
    assert not any(alive(b.manager, sid, r) for n, r in old.items() if n in ("Home", "Today's Deals", "Search shop"))


def test_autosuggest_rerender_kills_only_the_input_ref(shop):
    b, sid, old, srv = shop
    b.manager.type(sid, old["Search shop"], "ab")
    assert not alive(b.manager, sid, old["Search shop"])
    assert alive(b.manager, sid, old["Today's Deals"]) and alive(b.manager, sid, old["Go"])


def test_scroll_keeps_refs(shop):
    b, sid, old, srv = shop
    b.manager.scroll(sid, 300)
    assert all(alive(b.manager, sid, old[n]) for n in ("Home", "Today's Deals", "Search shop"))


def test_late_loading_content_keeps_existing_refs(shop):
    b, sid, old, srv = shop
    b.manager.open(srv.base + "/shop/search?q=x", session_id=sid)
    before = refs(b.manager.snapshot(sid))
    b.manager.wait_for(sid, text="Late arrival", seconds=3)
    assert all(alive(b.manager, sid, before[n]) for n in ("Home", "Today's Deals"))


def test_a_new_tab_click_moves_the_session_to_the_new_page_and_old_refs_die(shop):
    b, sid, old, srv = shop
    b.manager.open(srv.base + "/shop/popup", session_id=sid)
    link = refs(b.manager.snapshot(sid))["Open deals in a new tab"]
    b.manager.click(sid, link)
    assert b.manager.url_of(sid).endswith("/shop/deals")
    assert not alive(b.manager, sid, link)


def test_ref_numbers_are_never_reused_across_pages(shop):
    b, sid, old, srv = shop
    before = {e["ref"]: (e["role"], e["name"]) for e in b.manager.snapshot(sid)["elements"]}
    b.manager.click(sid, old["Today's Deals"])
    after = {e["ref"]: (e["role"], e["name"]) for e in b.manager.snapshot(sid)["elements"]}
    retargeted = {r: (before[r], after[r]) for r in before if r in after and before[r] != after[r]}
    assert not retargeted, f"old refs now point at different elements: {retargeted}"


def test_a_ref_from_the_previous_page_is_rejected_before_any_review(shop):
    b, sid, old, srv = shop
    b.manager.click(sid, old["Today's Deals"])
    b.manager.snapshot(sid)  # the agent looked at the new page, then reused a ref from the old one
    ctx = Ctx(actor="user", user_text="x", autonomy=b.hands.autonomy())
    res = b.hands.executor.execute("browser_type", {"session_id": sid, "ref": old["Search shop"], "text": "mobiles"}, ctx)
    assert res.status == "error", f"{res.status}: a human would be asked to approve typing into the wrong element"
