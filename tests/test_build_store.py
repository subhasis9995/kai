"""PBD-01 / BD-1, BD-L5: build job persistence, state moves, attempt counters, restart."""
from __future__ import annotations

import pytest

from kai.build.store import ACTIVE, PHASES, STATUSES, STOPPED, TERMINAL, WAITING, BuildStore
from kai.errors import Conflict, NotFound, Validation
from kai.store import Store


@pytest.fixture
def bs(tmp_path):
    return BuildStore(Store(tmp_path / "b.db"))


def new(bs, **kw):
    return bs.create_job("A tiny todo CLI", workspace="C:/p/todo", session="s1", **kw)


def test_create_starts_queued_in_bootstrap_with_defaults(bs):
    jid = new(bs)
    j = bs.get_job(jid)
    assert jid.startswith("bld_") and j["status"] == "queued" and j["phase"] == "bootstrap"
    assert j["idea"] == "A tiny todo CLI" and j["workspace"] == "C:/p/todo" and j["session"] == "s1"
    assert j["cost"] == 0.0 and j["error"] == "" and j["flags"] == {}


def test_title_defaults_to_the_idea_and_is_cut(bs):
    j = bs.get_job(bs.create_job("x" * 300, workspace="w"))
    assert j["title"] == "x" * 80
    assert bs.get_job(new(bs, title="Todo"))["title"] == "Todo"


def test_get_unknown_job_is_not_found(bs):
    with pytest.raises(NotFound):
        bs.get_job("bld_nope")


def test_list_is_newest_first_and_limited(bs):
    ids = [new(bs) for _ in range(3)]
    assert [j["id"] for j in bs.list_jobs()] == ids[::-1]
    assert len(bs.list_jobs(limit=2)) == 2


def test_move_rejects_unknown_status_and_keeps_error(bs):
    jid = new(bs)
    with pytest.raises(Validation):
        bs.move(jid, "flying")
    bs.move(jid, "blocked", error="story 1.2: plan failed ready-for-development standard")
    assert bs.get_job(jid)["status"] == "blocked" and "1.2" in bs.get_job(jid)["error"]
    bs.move(jid, "running")
    assert bs.get_job(jid)["error"] == ""


def test_terminal_jobs_cannot_be_revived(bs):
    jid = new(bs)
    bs.move(jid, "cancelled")
    with pytest.raises(Conflict):
        bs.move(jid, "running")
    bs.move(jid, "cancelled")           # same status is allowed (idempotent cancel)
    done = new(bs)
    bs.move(done, "done")
    with pytest.raises(Conflict):
        bs.move(done, "failed")


def test_set_phase_and_step_and_cost(bs):
    jid = new(bs)
    bs.set_phase(jid, "prd", step="Writing the PRD")
    bs.add_cost(jid, 0.4)
    bs.add_cost(jid, 0.35)
    j = bs.get_job(jid)
    assert j["phase"] == "prd" and j["step"] == "Writing the PRD" and j["cost"] == pytest.approx(0.75)
    with pytest.raises(Validation):
        bs.set_phase(jid, "party")
    assert PHASES[0] == "bootstrap" and PHASES[-1] == "deliver"


def test_counters_count_per_key_and_reset(bs):
    jid = new(bs)
    assert bs.bump(jid, "rev:prd") == 1
    assert bs.bump(jid, "rev:prd") == 2
    assert bs.bump(jid, "story:1.1") == 1
    assert bs.get_job(jid)["flags"]["counters"] == {"rev:prd": 2, "story:1.1": 1}
    bs.reset_counter(jid, "rev:prd")
    assert bs.count(jid, "rev:prd") == 0 and bs.count(jid, "story:1.1") == 1


def test_flags_merge_without_losing_counters(bs):
    jid = new(bs)
    bs.bump(jid, "rev:prd")
    bs.set_flags(jid, gates=["prd", "architecture"], last_blocked="plan failed")
    f = bs.get_job(jid)["flags"]
    assert f["gates"] == ["prd", "architecture"] and f["last_blocked"] == "plan failed" and f["counters"] == {"rev:prd": 1}


def test_attempt_records_keep_the_last_few_for_the_stall_rule(bs):
    jid = new(bs)
    for i in range(5):
        bs.record_attempt(jid, "1.1", {"blocked_reason": "same", "diff": "", "n": i})
    got = bs.attempts(jid, "1.1")
    assert [a["n"] for a in got] == [2, 3, 4]       # newest three, oldest first
    assert bs.attempts(jid, "9.9") == []


def test_mark_interrupted_only_touches_active_jobs(bs):
    a, b, c, d = new(bs), new(bs), new(bs), new(bs)
    bs.move(b, "running")
    bs.move(c, "awaiting_approval")
    bs.move(d, "done")
    assert bs.mark_interrupted() == 2             # queued (a) and running (b)
    assert bs.get_job(a)["status"] == "interrupted" and bs.get_job(a)["error"] == "app restarted"
    assert bs.get_job(b)["status"] == "interrupted"
    assert bs.get_job(c)["status"] == "awaiting_approval" and bs.get_job(d)["status"] == "done"


def test_reopen_resumes_a_stopped_job_but_not_a_finished_one(bs):
    jid = new(bs)
    bs.move(jid, "blocked", error="x")
    bs.reopen(jid)
    j = bs.get_job(jid)
    assert j["status"] == "running" and j["error"] == ""
    bs.move(jid, "done")
    bs.reopen(jid)
    assert bs.get_job(jid)["status"] == "done"


def test_status_groups_are_consistent():
    assert set(ACTIVE) | set(WAITING) | set(TERMINAL) | {"blocked", "failed", "interrupted"} == STATUSES
    assert set(WAITING) <= set(STOPPED) and "blocked" in STOPPED and not set(TERMINAL) & set(STOPPED)
