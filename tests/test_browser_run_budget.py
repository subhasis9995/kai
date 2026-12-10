"""PB-19 / BF-C5: one step budget for a whole run, counted across resumes and approvals; a manual Continue grants one more
batch; an agent-time cap ends a slow run cleanly. Real browser, "shop" fixture."""
import time

import pytest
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


def wander(counter):
    def tail(prompt, i):
        counter["n"] += 1
        return J("browser_scroll", {"dy": 100 + counter["n"]})
    return tail


def make_wanderer(tmp_path, site, max_steps, **kw):  # noqa: F811
    counter = {"n": 0}
    script = Script([J("browser_open", {"url": site.base + "/shop"})], tail=wander(counter))
    b = make_flow(tmp_path, site, interact=True, max_steps=max_steps, asks=script, **kw)
    return b, script


def test_total_actions_stop_at_the_budget_and_there_is_no_silent_extra_try(tmp_path, site, cleanup):  # noqa: F811
    b, _ = make_wanderer(tmp_path, site, 4)
    cleanup.append(b)
    skip_if_no_browser(b)
    got = b.runs.get(b.runs.start("wander")["id"])
    assert len(actions(got["history"])) == 4
    assert got["status"] == "max_steps" and got["auto_resumed"] == 0
    assert "budget" in got["final"].lower()


def test_continue_grants_one_more_batch_not_unlimited_steps(tmp_path, site, cleanup):  # noqa: F811
    b, _ = make_wanderer(tmp_path, site, 4)
    cleanup.append(b)
    skip_if_no_browser(b)
    rid = b.runs.start("wander")["id"]
    again = b.runs.resume(rid)
    got = b.runs.get(again["id"])
    assert len(actions(got["history"])) == 8 and got["status"] == "max_steps"
    assert got["step_limit"] == 8


def test_a_stalled_run_still_gets_its_one_automatic_retry_inside_the_budget(tmp_path, site, cleanup):  # noqa: F811
    calls = {"n": 0}

    def ask(kind, prompt):
        calls["n"] += 1
        if calls["n"] == 1:
            return J("browser_open", {"url": site.base + "/shop"})
        return J("browser_scroll", {"dy": 100}) if calls["n"] <= 4 else J(final="done after the automatic retry")
    b = make_flow(tmp_path, site, interact=True, max_steps=25, asks=ask)
    cleanup.append(b)
    skip_if_no_browser(b)
    got = b.runs.get(b.runs.start("scroll around")["id"])
    assert got["status"] == "done" and got["auto_resumed"] == 1


def test_approvals_do_not_reset_the_budget(tmp_path, site, cleanup):  # noqa: F811
    counter = {"n": 0}
    script = Script([J("browser_open", {"url": site.base + "/shop"}), J("browser_snapshot"),
                     lambda p: J("browser_click", {"ref": ref_in(p, "link", "Today's Deals")})], tail=wander(counter))
    b = make_flow(tmp_path, site, interact=False, max_steps=6, asks=script)
    cleanup.append(b)
    skip_if_no_browser(b)
    rid = b.runs.start("deals then wander")["id"]
    approve_and_resume(b, rid)
    got = b.runs.get(rid)
    assert len(actions(got["history"])) <= 6, len(actions(got["history"]))
    assert got["status"] == "max_steps"


def test_the_agent_time_cap_ends_a_slow_run_cleanly(tmp_path, site, cleanup):  # noqa: F811
    def slow(kind, prompt):
        time.sleep(0.7)
        return J("browser_scroll", {"dy": int(time.monotonic() * 1000) % 500 + 1})
    b = make_flow(tmp_path, site, interact=True, max_steps=50, asks=slow)
    b.st.set_setting("browser.max_agent_seconds", 2)
    cleanup.append(b)
    skip_if_no_browser(b)
    got = b.runs.get(b.runs.start("slow")["id"])
    assert got["status"] == "max_steps" and "time budget" in got["final"].lower()
    assert 1 <= len(actions(got["history"])) <= 6


def test_agent_time_is_remembered_across_resumes(tmp_path, site, cleanup):  # noqa: F811
    b, _ = make_wanderer(tmp_path, site, 3)
    cleanup.append(b)
    skip_if_no_browser(b)
    rid = b.runs.start("wander")["id"]
    first = b.runs.get(rid)["agent_ms"]
    b.runs.resume(rid)
    assert b.runs.get(rid)["agent_ms"] > first > 0


@pytest.mark.parametrize("value", [0, -1])
def test_zero_means_no_time_cap(tmp_path, site, cleanup, value):  # noqa: F811
    b, _ = make_wanderer(tmp_path, site, 3)
    b.st.set_setting("browser.max_agent_seconds", value)
    cleanup.append(b)
    skip_if_no_browser(b)
    got = b.runs.get(b.runs.start("wander")["id"])
    assert got["status"] == "max_steps" and "time budget" not in got["final"].lower()
