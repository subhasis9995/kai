"""PB-06 / BF-A2: after a human approves the FIRST interaction with a site in a run, the rest of that run's low-risk interactions on that
site are not reviewed again. It dies with the run, never covers purchases/submits/logins, and can be switched off."""
import pytest
from tests.test_browser_flow_repro import (
    J,
    Script,
    approve_and_resume,
    cleanup,  # noqa: F401 - fixture
    make_flow,
    ref_in,
    site,  # noqa: F401 - fixture
    skip_if_no_browser,
)


def two_clicks(base):
    return Script([J("browser_open", {"url": base + "/shop"}), J("browser_snapshot"),
                   lambda p: J("browser_click", {"ref": ref_in(p, "link", "Today's Deals")}), J("browser_snapshot"),
                   lambda p: J("browser_click", {"ref": ref_in(p, "link", "Deal of the day")}), J(final="Opened the deal.")])


@pytest.fixture
def shop(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, asks=two_clicks(site.base))
    cleanup.append(b)
    skip_if_no_browser(b)
    return b, site


def test_one_approval_covers_the_rest_of_the_run_on_that_site(shop):
    b, srv = shop
    rid = b.runs.start("open the first deal")["id"]
    assert approve_and_resume(b, rid) == 1
    got = b.runs.get(rid)
    assert got["status"] == "done" and got["approvals"] == 1
    assert got["allowed_domains"] == ["127.0.0.1"]


def test_the_allowance_is_not_a_stored_grant(shop):
    b, srv = shop
    rid = b.runs.start("open the first deal")["id"]
    approve_and_resume(b, rid)
    assert not b.hands.grants.covers("127.0.0.1", "interact")


def test_a_new_run_starts_without_the_allowance(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, asks=two_clicks(site.base))
    cleanup.append(b)
    skip_if_no_browser(b)
    rid = b.runs.start("first run")["id"]
    approve_and_resume(b, rid)
    b.agent.local.ask = two_clicks(site.base)   # a fresh script for a second run
    second = b.runs.start("second run")["id"]
    assert b.runs.get(second)["status"] == "awaiting_review"
    assert b.runs.get(second)["allowed_domains"] == []


def test_a_rejection_grants_nothing(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, asks=Script([J("browser_open", {"url": site.base + "/shop"}), J("browser_snapshot"),
                                               lambda p: J("browser_click", {"ref": ref_in(p, "link", "Today's Deals")}),
                                               J(final="ok")]))
    cleanup.append(b)
    skip_if_no_browser(b)
    rid = b.runs.start("deals")["id"]
    b.hands.executor.resolve(b.runs.get(rid)["review_id"], False)
    b.runs.resume(rid)
    assert b.runs.get(rid)["allowed_domains"] == []


def test_the_allowance_can_be_switched_off(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, asks=two_clicks(site.base))
    b.st.set_setting("browser.run_allowance", False)
    cleanup.append(b)
    skip_if_no_browser(b)
    rid = b.runs.start("open the first deal")["id"]
    assert approve_and_resume(b, rid) == 2   # every interaction is reviewed again
    assert b.runs.get(rid)["allowed_domains"] == []


def test_the_allowance_never_covers_a_purchase_in_the_same_run(tmp_path, site, cleanup):  # noqa: F811
    script = Script([J("browser_open", {"url": site.base + "/shop"}), J("browser_snapshot"),
                     lambda p: J("browser_click", {"ref": ref_in(p, "link", "Today's Deals")}),
                     J("browser_open", {"url": site.base + "/shop/checkout"}), J("browser_snapshot"),
                     lambda p: J("browser_click", {"ref": ref_in(p, "button", "Buy now")}), J(final="bought")])
    b = make_flow(tmp_path, site, asks=script)
    cleanup.append(b)
    skip_if_no_browser(b)
    rid = b.runs.start("buy it")["id"]
    reviews = approve_and_resume(b, rid, limit=1)      # only the first-interaction review
    got = b.runs.get(rid)
    assert reviews == 1 and got["status"] == "awaiting_review"   # the Buy now click is waiting for a human again
    assert site.state["posts"] == []
