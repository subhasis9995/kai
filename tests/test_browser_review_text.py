"""PB-07 / BF-A3 + BF-B4: a browser review says WHAT will happen (element role + name, text, site), not "browser_click ['ref', ...]"."""
import pytest
from tests.test_browser_flow_repro import (
    cleanup,  # noqa: F401 - fixture
    make_flow,
    site,  # noqa: F401 - fixture
    skip_if_no_browser,
)

from kai.policy import Ctx


@pytest.fixture
def shop(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, interact=False, asks=lambda k, p: None)  # no grant: every interaction creates a review
    cleanup.append(b)
    skip_if_no_browser(b)
    return b, site


def go(b, srv, path):
    sid = b.manager.open(srv.base + path)["id"]
    return sid, b.manager.snapshot(sid)


def ref(snap, name, role=None):
    return next(e["ref"] for e in snap["elements"] if name in (e["name"] or "") and (role is None or e["role"] == role))


def summary(b, tool, args):
    res = b.hands.executor.execute(tool, args, Ctx(actor="user", user_text="x", autonomy=b.hands.autonomy()))
    assert res.status == "review", res
    return b.hands.reviews.get(res.review_id)["summary"]


def test_click_names_the_element_and_the_site(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    text = summary(b, "browser_click", {"session_id": sid, "ref": ref(snap, "Today's Deals")})
    assert "Click" in text and "link" in text and "Today's Deals" in text and "127.0.0.1" in text
    assert "ref" not in text.lower().replace("preferences", "")


def test_type_shows_the_text_and_the_field(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    text = summary(b, "browser_type", {"session_id": sid, "ref": ref(snap, "Search shop"), "text": "mobiles"})
    assert "mobiles" in text and "Search shop" in text and "Type" in text


def test_type_with_submit_says_it_will_submit(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop/post-search")
    text = summary(b, "browser_type", {"session_id": sid, "ref": ref(snap, "Search shop"), "text": "x", "submit": True})
    assert "submit" in text.lower() and "Search shop" in text


def test_a_password_is_never_shown(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/login")
    text = summary(b, "browser_type", {"session_id": sid, "ref": ref(snap, "Password"), "text": "hunter2-SECRET"})
    assert "hunter2" not in text and "SECRET" not in text
    assert "password" in text.lower()


def test_a_long_text_is_shortened(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    text = summary(b, "browser_type", {"session_id": sid, "ref": ref(snap, "Search shop"), "text": "word " * 100})
    assert len(text) < 400 and "…" in text


def test_press_enter_names_the_focused_field(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop/post-search")
    b.manager.type(sid, ref(snap, "Search shop"), "mobiles")
    text = summary(b, "browser_press", {"session_id": sid, "key": "Enter"})
    assert "Enter" in text and "Search shop" in text


def test_press_enter_with_nothing_focused_says_so(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    text = summary(b, "browser_press", {"session_id": sid, "key": "Enter"})
    assert "Enter" in text and "nothing" in text.lower()


def test_select_names_the_dropdown_and_the_choice(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/form")
    text = summary(b, "browser_select", {"session_id": sid, "ref": ref(snap, "Topic"), "option": "Beta"})
    assert "Beta" in text and "Topic" in text


def test_hover_and_drag_name_their_targets(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    hover = b.hands.registry.get("browser_hover")  # READ risk: never reviewed, but its preview is still what the activity log shows
    assert "Today's Deals" in hover.preview_fn({"session_id": sid, "ref": ref(snap, "Today's Deals")})
    sid2, snap2 = go(b, srv, "/drag")
    text = summary(b, "browser_drag", {"session_id": sid2, "ref_from": ref(snap2, "Card"), "ref_to": ref(snap2, "Zone")})
    assert "Card" in text and "Zone" in text


def test_fill_secret_names_the_field_and_handle_but_never_a_value(shop):
    b, srv = shop
    b.hands.vault.put("site-pass", "S3CRET-VALUE-123")
    sid, snap = go(b, srv, "/login")
    text = summary(b, "browser_fill_secret", {"session_id": sid, "ref": ref(snap, "Password"), "handle": "site-pass"})
    assert "Password" in text and "site-pass" in text and "S3CRET" not in text


def test_the_summary_survives_an_unknown_target(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    from kai.browser.tools import register_browser_tools
    from kai.tools_registry import ToolRegistry
    reg = ToolRegistry()
    register_browser_tools(reg, b.manager)
    tool = reg.get("browser_click")
    assert "e999" in tool.preview_fn({"session_id": sid, "ref": "e999"})   # never raises, still says something useful


def test_the_review_api_exposes_the_summary(shop):
    b, srv = shop
    sid, snap = go(b, srv, "/shop")
    res = b.hands.executor.execute("browser_click", {"session_id": sid, "ref": ref(snap, "Today's Deals")},
                                   Ctx(actor="user", user_text="x", autonomy=b.hands.autonomy()))
    row = b.hands.reviews.pending()[0]
    assert row["id"] == res.review_id and "Today's Deals" in row["summary"]
