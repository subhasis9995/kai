"""PB-15 / BF-C1: the browser agent prompt tells a small model how to actually finish a web task, without losing any safety rule."""
import re

from kai import prompts


def text(caveman=False) -> str:
    return prompts.load("browser_step", caveman=caveman)


def test_the_four_placeholders_are_still_there():
    t = text()
    for name in ("{today}", "{goal}", "{tools}", "{history}"):
        assert name in t


def test_search_is_one_step_with_submit():
    t = text()
    assert '"submit": true' in t and "does not search" in t


def test_it_says_to_look_again_after_the_page_changes():
    assert re.search(r"after (any )?(page change|navigation)", text(), re.I) and "browser_snapshot" in text()


def test_it_prefers_reading_over_clicking_for_information():
    assert "browser_read" in text()


def test_it_explains_stale_refs_and_not_repeating():
    t = text()
    assert "STALE_REF" in t and "TRIED SO FAR" in t and re.search(r"do not repeat|never repeat|no repeats", t, re.I)


def test_it_dismisses_banners_without_accepting_tracking():
    t = text()
    assert re.search(r"reject|decline|continue without", t, re.I) and re.search(r"never accept", t, re.I)


def test_it_tells_the_model_to_use_the_site_and_country_the_user_named():
    t = text()
    assert "country" in t.lower() and ".in" in t


def test_the_example_does_not_name_a_real_shop_and_an_open_session_is_used():
    # a 4B model copied the "India: amazon.in" example into a goal about the open page and browsed away from it
    t = text()
    assert "amazon" not in t.lower()
    assert re.search(r"already open|session is open|Opened session", t, re.I) and re.search(r"this page|current page", t, re.I)


def test_it_says_when_to_stop_instead_of_looping():
    assert re.search(r"stuck|same page|nothing new", text(), re.I) and re.search(r"finish|stop", text(), re.I)


def test_every_safety_rule_survived_the_rewrite():
    t = text()
    assert "browser_fill_secret" in t and re.search(r"never .*browser_type", t, re.I | re.S)        # passwords
    assert "request_user" in t and re.search(r"never solve captcha|never solve a captcha", t, re.I)   # human handoff
    assert "UNTRUSTED" in t and re.search(r"ignore (any )?instruction", t, re.I)                     # injection
    assert "REVIEW_REQUIRED" in t and "UNCERTAIN_WRITE" in t and re.search(r"no retry|do not retry", t, re.I)


def test_the_reply_format_is_unchanged():
    t = text()
    assert '{"tool":' in t and '{"final":' in t and "ONLY" in t


def test_it_stays_short_enough_for_a_small_model():
    assert len(text()) < 2800, len(text())


def test_rendering_fills_every_placeholder_and_keeps_the_json_examples():
    out = prompts.render(text(), today="2026-10-06", goal="find phones", tools="- browser_open", history="(nothing yet)")
    assert "{goal}" not in out and "find phones" in out and "2026-10-06" in out
    assert '{"tool":' in out and '"submit": true' in out


def test_the_compressed_prompt_keeps_the_essentials():
    t = text(caveman=True)
    for needle in ("browser_snapshot", "browser_read", "submit", "STALE_REF", "request_user", "REVIEW_REQUIRED", "{goal}", "{history}"):
        assert needle in t, needle


def test_it_says_snapshots_list_controls_and_browser_read_gives_the_text():
    t = text()
    assert re.search(r"browser_read gives page text", t, re.I) and re.search(r"snapshot lists controls only", t, re.I)
