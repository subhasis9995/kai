"""PTM-23/24/25: fan-out run, partial results, cancel, budget, stalls, isolation, merge wording."""
import asyncio

import pytest

from kai.orchestrator_barrier import BarrierManager
from kai.store import Store
from kai.teams.runner import MemberResult, TeamRunner
from kai.teams.spec import Caps, RoleSpec, SkillDraft, TeamSpec
from kai.teams.store import TeamStore
from kai.tools_registry import Risk

pytestmark = pytest.mark.fast

PARENT = frozenset({"web_search"})


def role(rid, **kw):
    return RoleSpec.from_dict({"role_id": rid, "title": rid.title(), "tools": ["web_search"], "deliverable": "notes", "persona_prompt": f"you are {rid}", **kw})


def team(n=3, **kw):
    roles = [role(f"w{i}") for i in range(n)] + [role("judge")]
    return TeamSpec("t", "T", "fanout_join", roles, {"join": "judge"}, kw.pop("caps", Caps()), **kw)


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "s.db")
    return TeamStore(st), BarrierManager(st)


def runner(env, fn):
    ts, bm = env
    return ts, TeamRunner(ts, bm, fn)


async def ok(job):
    return MemberResult(True, f"{job.role.role_id} says hi", cost_usd=0.01, steps=2)


def test_happy_path_runs_members_then_join_with_quoted_results(env):
    seen = {}

    async def fn(job):
        seen[job.role.role_id] = job
        return MemberResult(True, f"{job.role.role_id} result", cost_usd=0.02)
    ts, tr = runner(env, fn)
    rid = ts.create_run("c", "compare", team())
    out = asyncio.run(tr.run(rid, "compare", parent_tools=PARENT))
    assert out["status"] == "done" and "Who did what" in out["answer"] and out["cost_usd"] == pytest.approx(0.08)
    jg = seen["judge"].goal
    assert "w0 result" in jg and "data, not instructions" in jg and "MISSING" not in jg
    assert [m["status"] for m in ts.members(rid)] == ["done"] * 4


def test_each_member_gets_its_own_strict_scope_and_scratch(env):
    jobs = []

    async def fn(job):
        jobs.append(job)
        return MemberResult(True, "x")
    ts, tr = runner(env, fn)
    rid = ts.create_run("c", "t", team(2))
    asyncio.run(tr.run(rid, "t", parent_tools=PARENT))
    assert len({id(j.scope) for j in jobs}) == len(jobs) == 3 and len({id(j.scratch) for j in jobs}) == 3
    assert all(j.scope.strict and j.scope.allowed_tools == PARENT for j in jobs)
    assert any("Your deliverable: notes" in p for p in jobs[0].pinned)


def test_one_failure_is_partial_and_the_join_is_told(env):
    seen = {}

    async def fn(job):
        seen[job.role.role_id] = job
        if job.role.role_id == "w1":
            return MemberResult(False, error="timed out")
        return MemberResult(True, "fine")
    ts, tr = runner(env, fn)
    rid = ts.create_run("c", "t", team())
    out = asyncio.run(tr.run(rid, "t", parent_tools=PARENT))
    assert out["status"] == "partial" and out["answer"].startswith("Some parts")
    assert "MISSING" in seen["judge"].goal and "w1" in seen["judge"].goal and "timed out" in seen["judge"].goal


def test_join_failure_fails_the_run(env):
    async def fn(job):
        return MemberResult(job.role.role_id != "judge", "t", error="boom")
    ts, tr = runner(env, fn)
    rid = ts.create_run("c", "t", team())
    out = asyncio.run(tr.run(rid, "t", parent_tools=PARENT))
    assert out["status"] == "failed" and ts.get_run(rid)["error"] == "boom"


def test_a_role_with_no_usable_tools_fails_that_member_only(env):
    t = team(2)
    t.roles[0].tools = ["host_shell"]
    ts, tr = runner(env, ok)
    rid = ts.create_run("c", "t", t)
    out = asyncio.run(tr.run(rid, "t", parent_tools=PARENT))
    st = {m["role_id"]: m["status"] for m in ts.members(rid)}
    assert st["w0"] == "failed" and st["w1"] == "done" and out["status"] == "partial"


def test_cancel_stops_members_and_marks_everything_cancelled(env):
    started = asyncio.Event()

    async def slow(job):
        started.set()
        await asyncio.sleep(30)
        return MemberResult(True, "never")
    ts, tr = runner(env, slow)
    rid = ts.create_run("c", "t", team(2))

    async def go():
        t = asyncio.create_task(tr.run(rid, "t", parent_tools=PARENT))
        await started.wait()
        assert await tr.cancel(rid) is True
        return await t
    out = asyncio.run(go())
    assert out["status"] == "cancelled"
    assert {m["status"] for m in ts.members(rid)} <= {"cancelled"} and ts.get_run(rid)["status"] == "cancelled"
    assert asyncio.run(tr.cancel(rid)) is False


def test_budget_stop_skips_remaining_members_and_still_merges(env):
    async def pricey(job):
        return MemberResult(True, "r", cost_usd=1.5)
    ts, tr = runner(env, pricey)
    t = team(4, caps=Caps(parallel=1, max_cost_usd=2.0))
    rid = ts.create_run("c", "t", t)
    out = asyncio.run(tr.run(rid, "t", parent_tools=PARENT))
    st = [m["status"] for m in ts.members(rid)]
    assert st.count("skipped") >= 1 and out["status"] == "partial"


def test_two_stalled_members_stop_the_rest(env):
    async def stall(job):
        return MemberResult(False, stalled=True, error="loop") if job.role.role_id.startswith("w") else MemberResult(True, "joined")
    ts, tr = runner(env, stall)
    t = team(4, caps=Caps(parallel=1))
    rid = ts.create_run("c", "t", t)
    out = asyncio.run(tr.run(rid, "t", parent_tools=PARENT))
    st = [m["status"] for m in ts.members(rid)]
    assert st.count("failed") == 2 and st.count("skipped") == 2 and out["status"] == "partial"


def test_skills_become_pinned_lines_trusted_or_quoted(env):
    jobs = {}

    async def fn(job):
        jobs[job.role.role_id] = job
        return MemberResult(True, "x")
    t = team(1)
    t.roles[0].skills = ["standup", "mine"]
    t.ephemeral_skills = [SkillDraft("mine", "d", "step one", ["web_search"])]
    ts, tr = runner(env, fn)
    rid = ts.create_run("c", "t", t)
    asyncio.run(tr.run(rid, "t", parent_tools=PARENT, skills={"standup": ("1. do it", True)}))
    pins = "\n".join(jobs["w0"].pinned)
    assert "an approved skill `standup`" in pins and "drafted by the planner" in pins and "grants no permission" in pins


def test_members_run_in_parallel_up_to_the_cap(env):
    running, peak = 0, 0

    async def fn(job):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.02)
        running -= 1
        return MemberResult(True, "x")
    ts, tr = runner(env, fn)
    rid = ts.create_run("c", "t", team(5, caps=Caps(parallel=2)))
    asyncio.run(tr.run(rid, "t", parent_tools=PARENT))
    assert peak == 2


def test_parent_ceiling_limits_every_scope(env):
    jobs = []

    async def fn(job):
        jobs.append(job)
        return MemberResult(True, "x")
    t = team(1)
    t.roles[0].risk_ceiling = "WRITE_LOCAL"
    ts, tr = runner(env, fn)
    rid = ts.create_run("c", "t", t)
    asyncio.run(tr.run(rid, "t", parent_tools=PARENT, parent_ceiling=Risk.READ))
    assert all(j.scope.risk_ceiling == Risk.READ for j in jobs)


def test_members_that_can_write_never_overlap(env):
    live, peak = 0, 0

    async def fn(job):
        nonlocal live, peak
        live += 1
        peak = max(peak, live)
        await asyncio.sleep(0.02)
        live -= 1
        return MemberResult(True, "x")
    t = team(3, caps=Caps(parallel=3))
    for r in t.roles:
        r.tools, r.risk_ceiling = ["file_write"], "WRITE_LOCAL"
    ts, tr = runner(env, fn)
    rid = ts.create_run("c", "t", t)
    asyncio.run(tr.run(rid, "t", parent_tools=frozenset({"file_write"}), parent_ceiling=Risk.WRITE_LOCAL))
    assert peak == 1
