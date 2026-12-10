"""PTM-34/35/50/51/53: start, approval, background run, cancel, learning loop, offers, callbacks."""
import asyncio
from types import SimpleNamespace

import pytest

from kai.orchestrator_barrier import BarrierManager
from kai.store import Store
from kai.teams.planner import Plan
from kai.teams.runner import MemberResult, TeamRunner
from kai.teams.service import TeamService
from kai.teams.spec import RoleSpec, TeamSpec
from kai.teams.store import TeamStore
from kai.tools_registry import INTERNAL_TAG

pytestmark = pytest.mark.fast


def role(rid, **kw):
    return RoleSpec.from_dict({"role_id": rid, "title": rid, "tools": ["web_search"], "deliverable": "notes", "persona_prompt": "p", **kw})


def team(n=2, **kw):
    return TeamSpec("t", "T", "fanout_join", [role(f"w{i}", **kw) for i in range(n)] + [role("judge")], {"join": "judge"}, source="playbook:brainstorm")


class Planner:
    def __init__(self, plan):
        self.plan_, self.calls = plan, []

    async def plan(self, task, **kw):
        self.calls.append((task, kw))
        return self.plan_


class Reg:
    def __init__(self, names, internal=()):
        self._t = [SimpleNamespace(name=n, tags=((INTERNAL_TAG,) if n in internal else ())) for n in names]

    def list(self, *a):
        return self._t


class Lib:
    def __init__(self):
        self.used = []

    def record_use(self, name, ok):
        self.used.append((name, ok))


def make(tmp_path, plan, fn=None, **kw):
    st = Store(tmp_path / "s.db")
    ts = TeamStore(st)

    async def ok(job):
        return MemberResult(True, f"{job.role.role_id} done", cost_usd=0.01)
    runner = TeamRunner(ts, BarrierManager(st), fn or ok)
    events = {"start": [], "finish": []}
    svc = TeamService(ts, runner, Planner(plan), registry=Reg(["web_search", "skill_create", "team_run", "agent_list", "secret_internal", "file_write"], internal=("secret_internal",)),
                      catalog_fn=lambda: SimpleNamespace(all=lambda healthy_only=False: [SimpleNamespace(kind="skill", name="skill:standup", body="1. do it")]),
                      on_start=events["start"].append, on_finish=events["finish"].append, **kw)
    return svc, ts, events


def team_plan(t=None, approval="", est=0.3):
    return Plan("team", "ok", t or team(), approval, est)


def test_parent_tools_exclude_internal_and_creation_tools(tmp_path):
    svc, *_ = make(tmp_path, team_plan())
    assert svc.parent_tools() == frozenset({"web_search", "file_write"})


def test_start_runs_in_background_and_reports_to_the_chat(tmp_path):
    svc, ts, ev = make(tmp_path, team_plan())

    async def go():
        s = await svc.start("brainstorm ideas for a side business", "chat1")
        assert s.kind == "started" and ts.get_run(s.run_id)["status"] in ("running", "done")
        await svc.wait(s.run_id)
        return s
    s = asyncio.run(go())
    run = ts.get_run(s.run_id)
    assert run["status"] == "done" and "Who did what" in run["result_text"]
    assert len(ev["start"]) == 1 and ev["finish"][0]["status"] == "done" and ev["finish"][0]["session"] == "chat1" and ev["finish"][0]["answer"]


def test_a_single_verdict_creates_no_run(tmp_path):
    svc, ts, ev = make(tmp_path, team_plan())
    s = asyncio.run(svc.start("write an email to my landlord", "c"))
    assert s.kind == "single" and "one agent" in s.message.lower() and ts.list_runs() == []
    svc2, ts2, _ = make(tmp_path / "b", Plan("single", "Claude is down"))
    s = asyncio.run(svc2.start("brainstorm ideas for a podcast name", "c"))
    assert s.kind == "single" and s.message == "Claude is down" and ts2.list_runs() == []


def test_a_plan_needing_approval_waits_and_nothing_runs_until_yes(tmp_path):
    ran = []

    async def fn(job):
        ran.append(job.role.role_id)
        return MemberResult(True, "x")
    svc, ts, ev = make(tmp_path, team_plan(approval="6 agents is more than 4"), fn)

    async def go():
        s = await svc.start("brainstorm ideas for a podcast name", "c")
        assert s.kind == "awaiting_plan" and "6 agents" in s.message and ran == []
        assert ts.get_run(s.run_id)["status"] == "awaiting_plan" and ev["start"][0]["status"] == "awaiting_plan"
        a = await svc.approve(s.run_id)
        assert a.kind == "started"
        await svc.wait(s.run_id)
        again = await svc.approve(s.run_id)
        return s, again
    s, again = asyncio.run(go())
    assert ts.get_run(s.run_id)["status"] == "done" and again.kind == "refused" and len(ran) == 3


def test_cancel_while_waiting_for_approval_and_while_running(tmp_path):
    svc, ts, _ = make(tmp_path, team_plan(approval="big"))

    async def go():
        s = await svc.start("brainstorm ideas for a podcast name", "c")
        assert await svc.cancel(s.run_id) is True and await svc.cancel(s.run_id) is False
        return s
    s = asyncio.run(go())
    assert ts.get_run(s.run_id)["status"] == "cancelled" and {m["status"] for m in ts.members(s.run_id)} == {"cancelled"}

    started = asyncio.Event()

    async def slow(job):
        started.set()
        await asyncio.sleep(30)
        return MemberResult(True, "x")
    svc2, ts2, _ = make(tmp_path / "b", team_plan(), slow)

    async def go2():
        s = await svc2.start("brainstorm ideas for a podcast name", "c")
        await started.wait()
        assert await svc2.cancel(s.run_id) is True
        await svc2.wait(s.run_id)
        return s
    s = asyncio.run(go2())
    assert ts2.get_run(s.run_id)["status"] == "cancelled"


def test_learning_loop_records_attached_skills_and_saved_roles_only(tmp_path):
    skills, agents = Lib(), Lib()
    t = team()
    t.roles[0].skills, t.roles[0].base_id, t.roles[0].origin = ["standup"], "researcher", "library"
    t.roles[1].origin = "drafted"
    svc, ts, _ = make(tmp_path, team_plan(t), skills_lib=skills, agents_lib=agents)

    async def go():
        s = await svc.start("brainstorm ideas for a podcast name", "c")
        await svc.wait(s.run_id)
    asyncio.run(go())
    assert skills.used == [("standup", True)] and agents.used == [("researcher", True)]


def test_a_failed_member_is_recorded_as_a_failure(tmp_path):
    agents = Lib()
    t = team(1)
    t.roles[0].base_id, t.roles[0].origin = "researcher", "library"

    async def fn(job):
        return MemberResult(job.role.role_id != "w0", "x", error="boom")
    svc, ts, _ = make(tmp_path, team_plan(t), fn, agents_lib=agents)

    async def go():
        s = await svc.start("brainstorm ideas for a podcast name", "c")
        await svc.wait(s.run_id)
    asyncio.run(go())
    assert agents.used == [("researcher", False)]


def test_same_drafted_role_in_two_runs_offers_to_save_it(tmp_path):
    t1, t2 = team(1), team(1)
    for t in (t1, t2):
        t.roles[0].origin, t.roles[0].title, t.roles[0].tools = "drafted", "Tax helper", ["web_search"]
    svc, ts, ev = make(tmp_path, team_plan(t1))

    async def go(plan):
        svc.planner.plan_ = plan
        s = await svc.start("brainstorm ideas for a podcast name", "c")
        await svc.wait(s.run_id)
        return s
    asyncio.run(go(team_plan(t1)))
    assert ev["finish"][-1]["offers"] == [] or all(o["kind"] != "agent" for o in ev["finish"][-1]["offers"])
    s2 = asyncio.run(go(team_plan(t2)))
    offers = ev["finish"][-1]["offers"]
    assert any(o["kind"] == "agent" and o["command"].startswith(f"/agent promote {s2.run_id} w0") for o in offers)


def test_a_repeatable_task_offers_to_save_a_skill(tmp_path):
    svc, ts, ev = make(tmp_path, team_plan())

    async def go(task):
        s = await svc.start(task, "c")
        await svc.wait(s.run_id)
        return s
    asyncio.run(go("brainstorm ideas for a podcast name about cooking"))
    s2 = asyncio.run(go("brainstorm ideas for a podcast name about travel"))
    assert any(o["kind"] == "skill" and o["command"] == f"/team save-skill {s2.run_id}" for o in ev["finish"][-1]["offers"])


def test_a_weak_saved_skill_or_role_gets_an_improve_offer_that_a_person_sends(tmp_path):
    from kai.teams import learning  # noqa: PLC0415

    class L:
        def __init__(self, uses, rate):
            self.m = {"uses": uses, "success_rate": rate}

        def _meta(self, name):
            return self.m
    t = TeamSpec("t", "T", "fanout_join", [role("a", skills=["standup"], base_id="researcher", origin="library"), role("j")], {"join": "j"})
    run = {"team": t, "run_id": "tr_1"}
    got = learning.improve_offers(run, L(8, 0.4), L(8, 0.5))
    assert {o.kind for o in got} == {"improve"} and {o.name for o in got} == {"standup", "researcher"}
    assert any(o.command.startswith("/skill edit standup ") for o in got) and any(o.command.startswith("/agent edit researcher ") for o in got)
    assert learning.improve_offers(run, L(3, 0.1), L(3, 0.1)) == []            # too few uses to judge
    assert learning.improve_offers(run, L(9, 0.9), L(9, 0.9)) == []            # healthy
