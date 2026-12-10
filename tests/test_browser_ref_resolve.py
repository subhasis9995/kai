"""PB-11 / BF-B1: snapshot elements carry ordinal/count/near/frame, and one strict matcher finds an element again by role + name
(+ heading) only when exactly one qualifies. The pure matcher tests need no browser."""
import pytest
from tests.test_browser_flow_repro import (
    cleanup,  # noqa: F401 - fixture
    make_flow,
    site,  # noqa: F401 - fixture
    skip_if_no_browser,
)

from kai.browser.recipes import find_target
from kai.browser.snapshot import match_target, target_of


def el(role="link", name="See more", near="", type_="", ref="e1", **kw):
    return {"ref": ref, "role": role, "name": name, "near": near, "type": type_, **kw}   # `href` etc. come through **kw


# ---- the matcher, in isolation -----------------------------------------------------------------------------------------

def test_a_single_exact_match_is_found():
    els = [el(name="Home", ref="e1"), el(name="Today's Deals", ref="e2")]
    found, why = match_target(els, {"role": "link", "name": "Today's Deals"})
    assert found["ref"] == "e2" and why == "exact"


def test_name_matching_ignores_case_and_extra_spaces():
    found, _ = match_target([el(name="Today's   Deals", ref="e2")], {"role": "link", "name": "today's deals"})
    assert found["ref"] == "e2"


def test_nothing_on_the_page_is_none_with_a_reason():
    found, why = match_target([el(name="Home")], {"role": "link", "name": "Deals"})
    assert found is None and "none" in why


def test_the_role_must_match():
    found, _ = match_target([el(role="button", name="Deals")], {"role": "link", "name": "Deals"})
    assert found is None


def test_the_type_must_match_when_the_target_has_one():
    els = [el(role="textbox", name="Search", type_="email", ref="e1"), el(role="textbox", name="Search", type_="search", ref="e2")]
    found, _ = match_target(els, {"role": "textbox", "name": "Search", "type": "search"})
    assert found["ref"] == "e2"


def test_two_same_named_elements_are_ambiguous_without_a_heading():
    found, why = match_target([el(ref="e1"), el(ref="e2")], {"role": "link", "name": "See more"})
    assert found is None and "2 matches" in why


def test_the_heading_above_an_element_breaks_a_tie():
    els = [el(near="Phones", ref="e1"), el(near="Tablets", ref="e2")]
    found, why = match_target(els, {"role": "link", "name": "See more", "near": "Tablets"})
    assert found["ref"] == "e2" and "heading" in why


def test_a_tie_under_the_same_heading_stays_ambiguous():
    els = [el(name="Buy", near="Cases", ref="e1"), el(name="Buy", near="Cases", ref="e2")]
    found, why = match_target(els, {"role": "link", "name": "Buy", "near": "Cases"})
    assert found is None and "2 matches" in why


def test_it_never_falls_back_to_a_fuzzy_guess():
    found, _ = match_target([el(name="Today's Deals and more")], {"role": "link", "name": "Today's Deals"})
    assert found is None


def test_target_of_keeps_only_identifying_facts():
    t = target_of({"ref": "e9", "role": "link", "name": "X", "type": "", "ordinal": 0, "count": 2, "near": "Phones", "frame": "", "href": "/x", "x": 3})
    assert t == {"role": "link", "name": "X", "ordinal": 0, "count": 2, "near": "Phones"}


def test_recipes_use_the_strict_match_first_and_keep_their_drift_tolerance():
    els = [el(name="Send message", ref="e1"), el(name="Send", ref="e2")]
    assert find_target(els, {"role": "link", "name": "Send"})["ref"] == "e2"          # exact wins over the substring hit
    assert find_target([el(name="Send the message now", ref="e5")], {"role": "link", "name": "Send"})["ref"] == "e5"   # tolerance kept


def test_a_relative_link_and_an_absolute_link_to_the_same_host_are_the_same_destination():
    target = target_of(el(name="Deals", href="/deals"), page_host="shop.example.com")
    found, _ = match_target([el(name="Deals", href="https://shop.example.com/deals", ref="e9")], target, page_host="shop.example.com")
    assert found["ref"] == "e9" and "href_host" not in target


def test_a_link_to_another_site_is_a_different_element_even_with_the_same_name():
    target = target_of(el(name="Deals", href="/deals"), page_host="shop.example.com")
    found, why = match_target([el(name="Deals", href="http://evil.example/deals")], target, page_host="shop.example.com")
    assert found is None and "none" in why


def test_the_other_site_a_link_goes_to_is_part_of_what_was_approved():
    target = target_of(el(name="Partner", href="https://partner.example.org/x"), page_host="shop.example.com")
    assert target["href_host"] == "partner.example.org"
    assert match_target([el(name="Partner", href="https://partner.example.org/y", ref="e4")], target, page_host="shop.example.com")[0]["ref"] == "e4"
    assert match_target([el(name="Partner", href="https://other.example.net/x")], target, page_host="shop.example.com")[0] is None


def test_non_http_links_are_treated_as_same_site():
    target = target_of(el(name="Mail", href="mailto:a@b.co"), page_host="shop.example.com")
    assert "href_host" not in target


# ---- the snapshot facts, in a real browser -------------------------------------------------------------------------------

@pytest.fixture
def dupes(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, interact=True, asks=lambda k, p: None)
    cleanup.append(b)
    skip_if_no_browser(b)
    sid = b.manager.open(site.base + "/shop/dupes")["id"]
    return b, sid, b.manager.snapshot(sid)


def test_snapshot_elements_carry_ordinal_count_near_and_frame(dupes):
    b, sid, snap = dupes
    more = [e for e in snap["elements"] if e["name"] == "See more"]
    assert [(e["near"], e["ordinal"], e["count"]) for e in more] == [("Phones", 0, 2), ("Tablets", 1, 2)]
    buys = [e for e in snap["elements"] if e["name"] == "Buy"]
    assert [(e["near"], e["ordinal"], e["count"]) for e in buys] == [("Cases", 0, 2), ("Cases", 1, 2)]
    assert all(e["frame"] == "" for e in snap["elements"])


def test_the_matcher_works_on_a_real_snapshot(dupes):
    b, sid, snap = dupes
    tablets = next(e for e in snap["elements"] if e["name"] == "See more" and e["near"] == "Tablets")
    found, _ = match_target(snap["elements"], target_of(tablets))
    assert found["ref"] == tablets["ref"]
    buy = next(e for e in snap["elements"] if e["name"] == "Buy")
    assert match_target(snap["elements"], target_of(buy))[0] is None   # two identical Buy links under one heading


def test_iframe_elements_say_which_frame_they_are_in(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, interact=True, asks=lambda k, p: None)
    cleanup.append(b)
    skip_if_no_browser(b)
    sid = b.manager.open(site.base + "/frame")["id"]
    inner = next(e for e in b.manager.snapshot(sid)["elements"] if e["name"] == "Inner action")
    assert inner["frame"] == "/inner"
