"""PB-17 / BF-C3: a snapshot always shows the search controls and what is on screen, even on long pages, and can be filtered by a
query. The pure tests use synthetic snapshots; the last ones run a real browser against the "shop" fixture."""
import pytest
from tests.test_browser_flow_repro import (
    cleanup,  # noqa: F401 - fixture
    make_flow,
    site,  # noqa: F401 - fixture
    skip_if_no_browser,
)

from kai.browser.snapshot import format_query, format_snapshot, format_tree, prioritize


def el(i, role="link", name=None, y=2000, search=False, form=None, near="", **kw):
    return {"ref": f"e{i}", "role": role, "name": name or f"Item {i}", "type": "", "value": "", "checked": False, "disabled": False,
            "href": f"/i/{i}", "x": 10, "y": y, "w": 80, "h": 20, "search": search, "form": form, "near": near, "frame": "", **kw}


def snap(elements, vh=800, y=0):
    return {"url": "https://shop.example.com/", "title": "Shop", "text": "page text", "elements": elements,
            "scroll": {"y": y, "h": 5000, "vh": vh}}


SEARCH_FORM = {"method": "get", "same_origin": True, "sensitive": False, "search": True}


def long_page():
    """120 off-screen links, then the search field and its button at the very end of the DOM."""
    els = [el(i) for i in range(1, 121)]
    els.append(el(121, role="textbox", name="Search the shop", search=True, form=SEARCH_FORM))
    els.append(el(122, role="button", name="Search", form=SEARCH_FORM))
    return snap(els)


# ---- prioritize --------------------------------------------------------------------------------------------------------

def test_a_short_page_is_shown_whole_in_dom_order():
    s = snap([el(i, y=10 * i) for i in range(1, 11)])
    shown, hidden = prioritize(s, 80)
    assert [e["ref"] for e in shown] == [f"e{i}" for i in range(1, 11)] and hidden == 0


def test_search_controls_are_shown_even_when_they_are_past_the_cap():
    shown, hidden = prioritize(long_page(), 80)
    refs = {e["ref"] for e in shown}
    assert {"e121", "e122"} <= refs and len(shown) == 80 and hidden == 122 - 80


def test_the_visible_part_of_the_page_beats_the_far_below_part():
    els = [el(i, y=3000) for i in range(1, 101)] + [el(101, y=100), el(102, y=300)]
    shown, _ = prioritize(snap(els), 20)
    assert {"e101", "e102"} <= {e["ref"] for e in shown}


def test_the_chosen_elements_keep_page_order():
    shown, _ = prioritize(long_page(), 80)
    nums = [int(e["ref"][1:]) for e in shown]
    assert nums == sorted(nums)


def test_landmarks_are_capped_so_a_page_full_of_search_boxes_cannot_flood_the_prompt():
    els = [el(i, role="textbox", name=f"Search {i}", search=True, form=SEARCH_FORM) for i in range(1, 60)]
    shown, _ = prioritize(snap(els), 20)
    assert len(shown) == 20


def test_a_search_form_button_counts_as_a_landmark_but_an_ordinary_button_does_not():
    els = [el(i) for i in range(1, 101)] + [el(101, role="button", name="Buy", form={"method": "post", "search": False})]
    shown, _ = prioritize(snap(els), 20)
    assert "e101" not in {e["ref"] for e in shown}


# ---- the formatted text ------------------------------------------------------------------------------------------------

def test_full_snapshot_keeps_the_search_controls_and_points_at_the_query_option():
    out = format_snapshot(long_page(), max_text=2500, max_elements=80)
    assert 'textbox "Search the shop"' in out and 'button "Search"' in out
    assert "42 more elements not shown" in out and "query" in out


def test_tree_snapshot_keeps_the_search_controls_too():
    out = format_tree(long_page(), max_elements=80)
    assert 'textbox "Search the shop"' in out and "more elements not shown" in out


def test_a_page_under_the_cap_has_no_not_shown_line():
    assert "not shown" not in format_snapshot(snap([el(1, y=5)]))


# ---- query ------------------------------------------------------------------------------------------------------------

def test_query_returns_only_the_matching_elements_best_first():
    els = [el(1, name="Home"), el(2, name="Deals of the day"), el(3, name="Deals"), el(4, name="All deals and offers")]
    out = format_query(snap(els), "deals")
    lines = [ln for ln in out.splitlines() if ln.startswith("[e")]
    assert [ln.split("]")[0][1:] for ln in lines] == ["e3", "e2", "e4"]      # exact, then starts-with, then contains
    assert "Home" not in out and "3 matches" in out


def test_query_search_finds_the_search_box_and_button_by_what_they_are():
    out = format_query(long_page(), "search")
    assert 'textbox "Search the shop"' in out and 'button "Search"' in out


def test_query_matches_the_heading_an_element_sits_under():
    els = [el(1, name="See more", near="Phones"), el(2, name="See more", near="Tablets")]
    out = format_query(snap(els), "tablets")
    assert "[e2]" in out and "[e1]" not in out


def test_query_with_no_match_says_so_and_suggests_what_to_do():
    out = format_query(snap([el(1, name="Home")]), "checkout")
    assert "no element matches" in out and "browser_read" in out


def test_query_is_limited_to_twenty_matches():
    out = format_query(snap([el(i, name=f"Phone {i}") for i in range(1, 60)]), "phone")
    assert len([ln for ln in out.splitlines() if ln.startswith("[e")]) == 20 and "59 matches" in out


def test_query_is_case_and_space_insensitive():
    assert "[e1]" in format_query(snap([el(1, name="Today's   Deals")]), "  TODAY'S deals ")


# ---- in a real browser -------------------------------------------------------------------------------------------------

@pytest.fixture
def longpage(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, interact=True, asks=lambda k, p: None)
    cleanup.append(b)
    skip_if_no_browser(b)
    sid = b.manager.open(site.base + "/shop/long")["id"]
    return b, sid


def run_snapshot(b, sid, **args):
    from kai.policy import Ctx
    res = b.hands.executor.execute("browser_snapshot", {"session_id": sid, **args}, Ctx(actor="user", user_text="x"))
    assert res.status == "ok", res
    return res.value.text


def test_the_default_snapshot_of_a_long_page_still_shows_the_search_box_and_button(longpage):
    b, sid = longpage
    out = run_snapshot(b, sid)
    assert "Search the shop" in out and 'button "Search"' in out


def test_the_query_option_returns_just_the_search_controls(longpage):
    b, sid = longpage
    out = run_snapshot(b, sid, query="search")
    assert "Search the shop" in out and 'button "Search"' in out and "Category 7" not in out
    assert len(out) < 700


def test_tree_mode_of_a_long_page_keeps_the_search_controls(longpage):
    b, sid = longpage
    out = run_snapshot(b, sid, mode="tree")
    assert "Search the shop" in out and 'button "Search"' in out


def test_the_snapshot_tool_says_tree_has_no_page_text_where_the_model_chooses_the_mode():
    """A small model picked `tree` for "what is the heading" and kept re-snapshotting: tree lists controls only. The mode's own
    description now says so, in the tool list the model reads when it chooses."""
    from kai.browser.tools import SnapArgs
    desc = SnapArgs.model_json_schema()["properties"]["mode"]["description"].lower()
    assert "tree" in desc and "no page text" in desc and "full" in desc
