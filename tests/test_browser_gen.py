"""PB-13 / BF-B3: session-unique ref numbers, a validity flag on the element cache, and STALE_REF before any review."""
import pytest
from tests.test_browser_flow_repro import (
    J,
    cleanup,  # noqa: F401 - fixture
    make_flow,
    site,  # noqa: F401 - fixture
    skip_if_no_browser,
)

from kai.errors import NotFound, StaleRef
from kai.policy import Ctx


@pytest.fixture
def shop(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, interact=True, asks=lambda k, p: J(final="x"))
    cleanup.append(b)
    skip_if_no_browser(b)
    sid = b.manager.open(site.base + "/shop")["id"]
    snap = b.manager.snapshot(sid)
    return b, sid, snap, site


def by_name(snap):
    return {e["name"]: e["ref"] for e in snap["elements"] if e["name"]}


def num(ref):
    return int(ref[1:])


def run(b, name, args):
    return b.hands.executor.execute(name, args, Ctx(actor="user", user_text="x", autonomy=b.hands.autonomy()))


def test_stale_ref_is_a_not_found_so_existing_handlers_still_catch_it():
    assert issubclass(StaleRef, NotFound)
    assert StaleRef("x").code == "STALE_REF"


def test_fresh_ref_is_ok(shop):
    b, sid, snap, _ = shop
    assert b.manager.ref_check(sid, by_name(snap)["Today's Deals"]) == "ok"


def test_ref_numbers_keep_counting_up_across_navigations(shop):
    b, sid, snap, srv = shop
    first = max(num(e["ref"]) for e in snap["elements"])
    b.manager.click(sid, by_name(snap)["Today's Deals"])
    second = b.manager.snapshot(sid)
    assert min(num(e["ref"]) for e in second["elements"]) > first
    b.manager.open(srv.base + "/shop", session_id=sid)
    third = b.manager.snapshot(sid)
    assert min(num(e["ref"]) for e in third["elements"]) > max(num(e["ref"]) for e in second["elements"])


def test_two_snapshots_of_the_same_page_keep_the_same_refs(shop):
    b, sid, snap, _ = shop
    again = b.manager.snapshot(sid)
    assert by_name(again)["Today's Deals"] == by_name(snap)["Today's Deals"]


def test_old_page_refs_report_page_changed_until_a_new_snapshot(shop):
    b, sid, snap, _ = shop
    old = by_name(snap)
    b.manager.click(sid, old["Today's Deals"])
    assert b.manager.ref_check(sid, old["Home"]) == "page_changed"
    b.manager.snapshot(sid)
    assert b.manager.ref_check(sid, old["Home"]) == "unknown"  # unknown, not silently another element


def test_a_hallucinated_ref_is_unknown_and_keeps_the_old_wording(shop):
    b, sid, snap, _ = shop
    assert b.manager.ref_check(sid, "textarea") == "unknown"
    res = run(b, "browser_click", {"session_id": sid, "ref": "textarea"})
    assert res.status == "error" and res.error_code == "STALE_REF" and "no element with ref" in res.reason


def test_an_element_removed_by_a_re_render_is_gone(shop):
    b, sid, snap, _ = shop
    box = by_name(snap)["Search shop"]
    b.manager.type(sid, box, "ab")
    assert b.manager.ref_check(sid, box) == "gone"
    assert b.manager.ref_check(sid, by_name(snap)["Today's Deals"]) == "ok"


def test_switching_tab_invalidates_the_cache(shop):
    b, sid, snap, srv = shop
    b.manager.open(srv.base + "/shop/popup", session_id=sid)
    link = by_name(b.manager.snapshot(sid))["Open deals in a new tab"]
    b.manager.click(sid, link)  # the session moves to the new tab
    assert b.manager.ref_check(sid, link) == "page_changed"


def test_stale_refs_never_reach_a_review_for_any_interacting_tool(shop):
    b, sid, snap, _ = shop
    old = by_name(snap)
    b.manager.click(sid, old["Today's Deals"])
    for tool, extra in (("browser_click", {}), ("browser_type", {"text": "x"}), ("browser_hover", {}),
                        ("browser_drag", {"ref_from": old["Home"], "ref_to": old["Go"]})):
        args = {"session_id": sid, **extra}
        if tool != "browser_drag":
            args["ref"] = old["Home"]
        res = run(b, tool, args)
        assert res.status == "error" and res.error_code == "STALE_REF" and res.review_id is None, (tool, res)


def test_a_valid_ref_still_works_end_to_end(shop):
    b, sid, snap, _ = shop
    res = run(b, "browser_click", {"session_id": sid, "ref": by_name(snap)["Today's Deals"]})
    assert res.status == "ok", res
    assert b.manager.url_of(sid).endswith("/shop/deals")


def test_unknown_session_is_left_to_the_real_call(shop):
    b, sid, snap, _ = shop
    res = run(b, "browser_click", {"session_id": "no-such-session", "ref": "e1"})
    assert res.status == "error" and res.error_code != "STALE_REF"
