"""PB-21 / BF-D1: `steps` is the whole run's action count, `cycles` counts resumes, `approvals` counts decided reviews."""
from tests.test_browser_flow_repro import (
    J,
    Script,
    actions,
    approve_and_resume,
    cleanup,  # noqa: F401 - fixture
    make_flow,
    ref_in,
    site,  # noqa: F401 - fixture
    skip_if_no_browser,
)


def deals_script(base):
    return Script([J("browser_open", {"url": base + "/shop"}), J("browser_snapshot"),
                   lambda p: J("browser_click", {"ref": ref_in(p, "link", "Today's Deals")}),
                   J("browser_snapshot"), J(final="Looked at the deals.")])


def test_steps_count_every_action_of_the_run_not_just_the_last_cycle(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, asks=deals_script(site.base))
    cleanup.append(b)
    skip_if_no_browser(b)
    rid = b.runs.start("look at the deals")["id"]
    approve_and_resume(b, rid)
    got = b.runs.get(rid)
    assert got["status"] == "done"
    assert got["steps"] == len(actions(got["history"])) == 4


def test_cycles_and_approvals_are_counted(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, asks=deals_script(site.base))
    cleanup.append(b)
    skip_if_no_browser(b)
    rid = b.runs.start("look at the deals")["id"]
    first = b.runs.get(rid)
    assert first["cycles"] == 1 and first["approvals"] == 0
    approve_and_resume(b, rid)
    got = b.runs.get(rid)
    assert got["cycles"] == 2 and got["approvals"] == 1


def test_a_rejected_review_counts_as_a_decided_approval_request(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, asks=Script([J("browser_open", {"url": site.base + "/shop"}), J("browser_snapshot"),
                                               lambda p: J("browser_click", {"ref": ref_in(p, "link", "Today's Deals")}),
                                               J(final="ok, not doing that")]))
    cleanup.append(b)
    skip_if_no_browser(b)
    rid = b.runs.start("deals")["id"]
    b.hands.executor.resolve(b.runs.get(rid)["review_id"], False)
    b.runs.resume(rid)
    assert b.runs.get(rid)["approvals"] == 1


def test_the_run_list_carries_the_counters(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, asks=deals_script(site.base))
    cleanup.append(b)
    skip_if_no_browser(b)
    rid = b.runs.start("look at the deals")["id"]
    row = next(r for r in b.runs.list() if r["id"] == rid)
    assert {"steps", "cycles", "approvals", "step_limit", "agent_ms"} <= set(row)
    assert "history" not in row
