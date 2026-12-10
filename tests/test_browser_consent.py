"""PB-20 / BF-C7: a cookie/consent banner is pointed out to the model with its least-invasive way out; tracking is never accepted for the user.
The pure tests use synthetic snapshots; the last ones run a real browser against the "shop" fixture banner."""
import pytest
from tests.test_browser_flow_repro import (
    cleanup,  # noqa: F401 - fixture
    make_flow,
    site,  # noqa: F401 - fixture
    skip_if_no_browser,
)

from kai.browser.snapshot import classify_click, consent_hint, format_snapshot, format_tree
from kai.policy import Ctx
from kai.tools_registry import Risk


def btn(ref, name, role="button"):
    return {"ref": ref, "role": role, "name": name, "type": "", "value": "", "checked": False, "disabled": False, "href": "",
            "x": 0, "y": 700, "w": 80, "h": 20, "search": False, "form": None, "near": "", "frame": ""}


def snap(elements, text="Welcome to the shop"):
    return {"url": "https://shop.example.com/", "title": "Shop", "text": text, "elements": elements,
            "scroll": {"y": 0, "h": 2000, "vh": 800}}


@pytest.mark.parametrize("reject", ["Reject all", "Reject", "Decline", "Decline all cookies", "Deny", "Only necessary", "Necessary only",
                                    "Essential cookies only", "Continue without accepting", "No thanks", "Refuse all"])
def test_a_banner_with_a_reject_option_points_at_it(reject):
    hint = consent_hint(snap([btn("e5", reject), btn("e6", "Accept all")]))
    assert hint and "[e5]" in hint and reject in hint


@pytest.mark.parametrize("accept", ["Accept all", "Accept", "I agree", "Allow all", "Agree and continue", "Got it"])
def test_the_hint_never_points_at_an_accept_button(accept):
    hint = consent_hint(snap([btn("e5", "Reject all"), btn("e6", accept)]))
    assert "[e6]" not in hint


def test_it_says_never_to_accept_tracking():
    assert "never accept" in consent_hint(snap([btn("e5", "Reject all"), btn("e6", "Accept all")])).lower()


def test_a_reject_button_alone_on_an_ordinary_page_is_not_a_banner():
    assert consent_hint(snap([btn("e5", "Reject")])) is None      # e.g. an approvals page: no accept button, no mention of cookies


def test_a_banner_with_only_accept_and_the_word_cookies_says_to_ask_the_user():
    hint = consent_hint(snap([btn("e6", "Accept all")], text="We use cookies to improve your experience."))
    assert hint and "request_user" in hint and "[e6]" not in hint


def test_an_accept_button_on_a_page_that_does_not_mention_cookies_is_not_a_banner():
    assert consent_hint(snap([btn("e6", "Accept")], text="Terms of service")) is None


def test_a_close_button_counts_when_the_page_talks_about_cookies():
    hint = consent_hint(snap([btn("e5", "Close"), btn("e6", "Accept all")], text="This site uses cookies"))
    assert hint and "[e5]" in hint


def test_a_plain_page_has_no_hint():
    assert consent_hint(snap([btn("e1", "Home", "link"), btn("e2", "Deals", "link")])) is None


def test_a_links_named_like_a_reject_option_count_too():
    assert "[e5]" in consent_hint(snap([btn("e5", "Reject all", "link"), btn("e6", "Accept all")]))


def test_the_hint_is_part_of_both_full_and_tree_snapshots():
    s = snap([btn("e5", "Reject all"), btn("e6", "Accept all")])
    assert "BANNER:" in format_snapshot(s) and "BANNER:" in format_tree(s)
    assert "BANNER:" not in format_snapshot(snap([btn("e1", "Home", "link")]))


# ---- in a real browser -------------------------------------------------------------------------------------------------

@pytest.fixture
def shop(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, interact=True, asks=lambda k, p: None)
    cleanup.append(b)
    skip_if_no_browser(b)
    sid = b.manager.open(site.base + "/shop")["id"]
    return b, sid


def snapshot_text(b, sid):
    res = b.hands.executor.execute("browser_snapshot", {"session_id": sid}, Ctx(actor="user", user_text="x"))
    assert res.status == "ok", res
    return res.value.text


def test_the_fixture_banner_is_pointed_out_with_its_reject_ref(shop):
    b, sid = shop
    text = snapshot_text(b, sid)
    banner = next(ln for ln in text.splitlines() if ln.startswith("BANNER:"))
    reject = next(e["ref"] for e in b.manager.sessions[sid].elements.values() if e["name"] == "Reject all")
    accept = next(e["ref"] for e in b.manager.sessions[sid].elements.values() if e["name"] == "Accept all")
    assert f"[{reject}]" in banner and f"[{accept}]" not in banner


def test_clicking_the_suggested_reject_button_clears_the_hint(shop):
    b, sid = shop
    snapshot_text(b, sid)
    reject = next(e["ref"] for e in b.manager.sessions[sid].elements.values() if e["name"] == "Reject all")
    res = b.hands.executor.execute("browser_click", {"session_id": sid, "ref": reject}, Ctx(actor="user", user_text="x", autonomy=b.hands.autonomy()))
    assert res.status == "ok", res
    assert "BANNER:" not in snapshot_text(b, sid)


def test_rejecting_is_a_low_risk_click_and_accepting_is_not_suggested_anywhere_else(shop):
    b, sid = shop
    snapshot_text(b, sid)
    els = b.manager.sessions[sid].elements.values()
    reject = next(e["ref"] for e in els if e["name"] == "Reject all")
    assert b.hands.registry.get("browser_click").effective({"session_id": sid, "ref": reject}).risk <= Risk.WRITE_LOCAL


def test_a_page_without_a_banner_gets_no_hint(shop, site):  # noqa: F811
    b, sid = shop
    b.manager.open(site.base + "/shop/deals", session_id=sid)
    assert "BANNER:" not in snapshot_text(b, sid)


# ---- clicking those buttons ----------------------------------------------------------------------------------------------

POST_FORM = {"method": "post", "same_origin": True, "sensitive": False, "search": False}


@pytest.mark.parametrize("name", ["Reject all", "Decline", "Only necessary", "Close", "Show more", "See all", "Next", "Previous", "Menu", "Sort by"])
def test_a_ui_only_button_outside_any_form_is_a_local_click(name):
    assert classify_click("button", name, "submit", None) == "local"


def test_the_same_names_inside_a_form_stay_external():
    assert classify_click("button", "Close", "submit", POST_FORM) == "external"


def test_an_unknown_name_outside_a_form_keeps_the_conservative_default():
    assert classify_click("button", "Do it", "submit", None) == "external"


def test_risky_names_outside_a_form_are_still_caught():
    assert classify_click("button", "Place order", "submit", None) == "financial"
    assert classify_click("button", "Send", "submit", None) == "external"
    assert classify_click("button", "Confirm", "submit", None) == "external"


def test_accepting_is_not_in_the_benign_list():
    assert classify_click("button", "Accept all", "submit", None) == "external"


def test_when_the_form_is_not_known_the_old_behaviour_is_kept():
    assert classify_click("button", "Reject all", "submit") == "external"
