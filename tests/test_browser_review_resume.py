"""PB-09 / BF-A5: cancelling a run rejects its pending review (so it can never be approved into an action later), and a decision
resumes the waiting run in the same step (`BrowserRuns.resume_for_review`). Real browser, "shop" fixture."""
import pytest
from tests.test_browser_flow_repro import (
    J,
    Script,
    cleanup,  # noqa: F401 - fixture
    make_flow,
    ref_in,
    site,  # noqa: F401 - fixture
    skip_if_no_browser,
)

from kai.errors import Conflict


def deals_script(base):
    return Script([J("browser_open", {"url": base + "/shop"}), J("browser_snapshot"),
                   lambda p: J("browser_click", {"ref": ref_in(p, "link", "Today's Deals")}), J(final="Looked at the deals.")])


@pytest.fixture
def waiting(tmp_path, site, cleanup):  # noqa: F811
    """A run parked on a review (first interaction with the site, no grant)."""
    b = make_flow(tmp_path, site, asks=deals_script(site.base))
    cleanup.append(b)
    skip_if_no_browser(b)
    run = b.runs.start("look at the deals")
    got = b.runs.get(run["id"])
    assert got["status"] == "awaiting_review" and got["review_id"]
    return b, run["id"], got["review_id"], site


def deals_hits(fixture_site):
    return sum(1 for _, path in fixture_site.state["hits"] if path == "/shop/deals")


def test_cancelling_a_waiting_run_rejects_its_review(waiting):
    b, rid, review, srv = waiting
    assert b.runs.cancel(rid)["status"] == "cancelled"
    assert b.hands.reviews.get(review)["status"] == "rejected"
    assert all(r["id"] != review for r in b.hands.reviews.pending())


def test_a_review_of_a_cancelled_run_cannot_be_approved_into_an_action(waiting):
    b, rid, review, srv = waiting
    b.runs.cancel(rid)
    with pytest.raises(Conflict):
        b.hands.executor.resolve(review, True)
    assert deals_hits(srv) == 0


def test_cancelling_a_run_that_already_had_its_review_executed_leaves_the_review_alone(waiting):
    b, rid, review, srv = waiting
    b.hands.executor.resolve(review, True)
    b.runs.cancel(rid)
    assert b.hands.reviews.get(review)["status"] == "executed"


def test_decision_resumes_the_waiting_run_after_approval(waiting):
    b, rid, review, srv = waiting
    b.hands.executor.resolve(review, True)
    assert b.runs.resume_for_review(review)["status"] == "done"
    assert deals_hits(srv) >= 1


def test_decision_resumes_the_waiting_run_after_rejection_and_tells_the_agent(tmp_path, site, cleanup):  # noqa: F811
    seen = []

    def asks(kind, prompt):
        seen.append(prompt)
        n = len(seen)
        if n == 1:
            return J("browser_open", {"url": site.base + "/shop"})
        if n == 2:
            return J("browser_snapshot")
        if n == 3:
            return J("browser_click", {"ref": ref_in(prompt, "link", "Today's Deals")})
        assert "did not approve" in prompt
        return J(final="Okay, not doing that.")
    b = make_flow(tmp_path, site, asks=asks)
    cleanup.append(b)
    skip_if_no_browser(b)
    run = b.runs.start("deals")
    review = b.runs.get(run["id"])["review_id"]
    b.hands.executor.resolve(review, False)
    assert b.runs.resume_for_review(review)["status"] == "done"
    assert deals_hits(site) == 0


def test_resume_for_review_is_idempotent_and_ignores_unknown_reviews(waiting):
    b, rid, review, srv = waiting
    assert b.runs.resume_for_review("no-such-review") is None
    b.hands.executor.resolve(review, True)
    assert b.runs.resume_for_review(review)["status"] == "done"
    assert b.runs.resume_for_review(review) is None  # the run is no longer waiting: nothing to resume


def test_resume_for_review_does_nothing_while_the_review_is_still_pending(waiting):
    b, rid, review, srv = waiting
    assert b.runs.resume_for_review(review) is None or b.runs.get(rid)["status"] == "awaiting_review"
    assert b.runs.get(rid)["status"] == "awaiting_review"
