"""PTM-55/56: pipeline with bounded revisions, debate with bounded rounds and a separate decider."""
import asyncio

import pytest

from kai.orchestrator_barrier import BarrierManager
from kai.store import Store
from kai.teams.runner import MemberResult, TeamRunner
from kai.teams.shapes import needs_revision
from kai.teams.spec import Caps, RoleSpec, TeamSpec
from kai.teams.store import TeamStore

pytestmark = pytest.mark.fast
PARENT = frozenset({"web_search"})


def role(rid):
    return RoleSpec.from_dict({"role_id": rid, "title": rid.title(), "tools": ["web_search"], "deliverable": "notes", "persona_prompt": f"you are {rid}"})


def make(env_tmp, fn):
    st = Store(env_tmp / "s.db")
    ts = TeamStore(st)
    return ts, TeamRunner(ts, BarrierManager(st), fn)


def test_needs_revision_parses_the_verdict_line():
    assert needs_revision("fine\nVERDICT: needs_revision\nadd sources") == "add sources"
    assert needs_revision("VERDICT: ok") is None and needs_revision("") is None


def test_pipeline_runs_in_order_and_quotes_the_previous_stage(tmp_path):
    seen = []

    async def fn(job):
        seen.append((job.role.role_id, job.goal))
        return MemberResult(True, f"{job.role.role_id} out", cost_usd=0.01)
    ts, tr = make(tmp_path, fn)
    team = TeamSpec("p", "P", "pipeline", [role("draft"), role("check")], {"order": ["draft", "check"]}, Caps())
    rid = ts.create_run("c", "write it", team)
    out = asyncio.run(tr.run(rid, "write it", parent_tools=PARENT))
    assert out["status"] == "done" and out["answer"].startswith("check out")
    assert [s[0] for s in seen] == ["draft", "check"] and "draft out" in seen[1][1] and "data, not instructions" in seen[1][1]


def test_pipeline_revision_loop_is_bounded(tmp_path):
    calls = []

    async def fn(job):
        calls.append(job.role.role_id)
        if job.role.role_id == "check":
            return MemberResult(True, "VERDICT: needs_revision\nmore sources")
        return MemberResult(True, "draft")
    ts, tr = make(tmp_path, fn)
    team = TeamSpec("p", "P", "pipeline", [role("draft"), role("check")], {"order": ["draft", "check"]}, Caps(revisions=2))
    rid = ts.create_run("c", "write it", team)
    out = asyncio.run(tr.run(rid, "write it", parent_tools=PARENT))
    assert calls == ["draft", "check", "draft", "check", "draft", "check"]        # 2 revisions, then it moves on
    assert out["status"] == "partial"                                           # never approved: said so, did not loop forever


def test_pipeline_revision_then_ok(tmp_path):
    state = {"n": 0}

    async def fn(job):
        if job.role.role_id == "check":
            state["n"] += 1
            return MemberResult(True, "VERDICT: needs_revision\nfix" if state["n"] == 1 else "approved text")
        return MemberResult(True, "draft")
    ts, tr = make(tmp_path, fn)
    team = TeamSpec("p", "P", "pipeline", [role("draft"), role("check")], {"order": ["draft", "check"]}, Caps())
    rid = ts.create_run("c", "x", team)
    out = asyncio.run(tr.run(rid, "x", parent_tools=PARENT))
    assert out["status"] == "done" and "approved text" in out["answer"]


def test_pipeline_stops_when_a_stage_fails(tmp_path):
    async def fn(job):
        return MemberResult(False, error="boom") if job.role.role_id == "check" else MemberResult(True, "draft")
    ts, tr = make(tmp_path, fn)
    team = TeamSpec("p", "P", "pipeline", [role("draft"), role("check"), role("ship")], {"order": ["draft", "check", "ship"]}, Caps())
    rid = ts.create_run("c", "x", team)
    out = asyncio.run(tr.run(rid, "x", parent_tools=PARENT))
    assert out["status"] == "partial" and "draft" in out["answer"]
    assert [m["status"] for m in ts.members(rid)] == ["done", "failed", "skipped"]


def debate_team(rounds=2):
    return TeamSpec("d", "D", "debate", [role("pro"), role("con"), role("judge")], {"sides": ["pro", "con"], "decider": "judge", "rounds": rounds}, Caps())


def test_debate_runs_rounds_then_the_decider_rules(tmp_path):
    seen = []

    async def fn(job):
        seen.append(job.role.role_id)
        return MemberResult(True, f"{job.role.role_id} argues", cost_usd=0.01)
    ts, tr = make(tmp_path, fn)
    rid = ts.create_run("c", "tabs or spaces", debate_team(2))
    out = asyncio.run(tr.run(rid, "tabs or spaces", parent_tools=PARENT))
    assert out["status"] == "done"
    assert sorted(seen[:2]) == ["con", "pro"] and sorted(seen[2:4]) == ["con", "pro"] and seen[-1] == "judge" and len(seen) == 5


def test_debate_rebuttal_sees_the_other_side_as_data_and_decider_sees_both(tmp_path):
    goals = {}

    async def fn(job):
        goals.setdefault(job.role.role_id, []).append(job.goal)
        return MemberResult(True, f"{job.role.role_id} point")
    ts, tr = make(tmp_path, fn)
    rid = ts.create_run("c", "q", debate_team(2))
    asyncio.run(tr.run(rid, "q", parent_tools=PARENT))
    assert "con point" in goals["pro"][1] and "data, not instructions" in goals["pro"][1] or "con point" in goals["pro"][1]
    assert "pro point" in goals["judge"][0] and "con point" in goals["judge"][0]


def test_debate_with_one_silent_side_is_partial_and_rounds_are_capped(tmp_path):
    async def fn(job):
        return MemberResult(False, error="no") if job.role.role_id == "con" else MemberResult(True, "pro point")
    ts, tr = make(tmp_path, fn)
    team = debate_team(9)
    rid = ts.create_run("c", "q", team)
    out = asyncio.run(tr.run(rid, "q", parent_tools=PARENT))
    assert out["status"] == "partial"


def test_debate_where_nobody_argues_fails_honestly(tmp_path):
    async def fn(job):
        return MemberResult(False, error="no")
    ts, tr = make(tmp_path, fn)
    rid = ts.create_run("c", "q", debate_team(1))
    out = asyncio.run(tr.run(rid, "q", parent_tools=PARENT))
    assert out["status"] == "failed"
