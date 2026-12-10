"""An agent that calls other agents: patterns -> team layout, the coordinator shape, orchestration lint, and the builder/review REST."""
import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.test_agent_studio import Ask, good, make
from tests.test_teams_e2e import build, no_model, says

from kai.errors import install_handlers
from kai.orchestrator_barrier import BarrierManager
from kai.store import Store
from kai.teams import orchestrate
from kai.teams.agent_chat import AgentChat
from kai.teams.agent_studio import lint_agent
from kai.teams.api import make_teams_api
from kai.teams.playbooks import role_from_text, role_to_text
from kai.teams.runner import MemberResult, TeamRunner
from kai.teams.shapes import parse_calls
from kai.teams.spec import RoleSpec
from kai.teams.store import TeamStore

pytestmark = pytest.mark.fast
PARENT = frozenset({"web_search"})


def role(rid, **kw):
    return RoleSpec.from_dict({"role_id": rid, "title": rid.title(), "tools": ["web_search"], "deliverable": "notes", "persona_prompt": f"you are {rid}. {{task}}", **kw})


def test_orchestration_round_trips_through_agent_md():
    r = role("lead", pattern="critique", members=["a", "b"], rounds=2)
    back = role_from_text("lead", role_to_text(r))
    assert (back.pattern, back.members, back.rounds) == ("critique", ["a", "b"], 2)
    assert "pattern" not in role_to_text(role("solo"))        # a plain agent's file is unchanged


@pytest.mark.parametrize("pat,shape,edges", [
    ("sequential", "pipeline", {"order": ["a", "b", "lead"]}), ("critique", "pipeline", {"order": ["lead", "a", "b"]}),
    ("parallel", "fanout_join", {"join": "lead"}), ("debate", "debate", {"sides": ["a", "b"], "decider": "lead", "rounds": 1}),
    ("coordinator", "coordinator", {"lead": "lead"})])
def test_every_pattern_becomes_a_team_the_engine_can_run(pat, shape, edges):
    lead = role("lead", pattern=pat, members=["a", "b"])
    team = orchestrate.team_for(lead, [role("a"), role("b")], "do it")
    assert (team.shape, team.edges) == (shape, edges) and [r.pattern for r in team.roles] == ["single"] * 3
    assert all("do it" in r.persona_prompt for r in team.roles) and team.source == "agent:lead"


def test_layout_is_what_the_page_draws():
    cols = lambda p: [[c["id"] for c in col] for col in orchestrate.layout(p, "L", ["a", "b"])]   # noqa: E731
    assert cols("sequential") == [["a"], ["b"], ["L"]] and cols("parallel") == [["a", "b"], ["L"]]
    assert cols("coordinator") == [["L"], ["a", "b"], ["L"]] and cols("single") == [["L"]]


def test_parse_calls_keeps_known_agents_once():
    txt = 'sure {"calls":[{"agent":"a","ask":"x"},{"agent":"ghost"},{"agent":"a"},{"agent":"b","ask":"y"}]}'
    assert parse_calls(txt, ["a", "b"]) == [("a", "x"), ("b", "y")] and parse_calls("no json", ["a"]) == []


def run_team(tmp_path, lead, members, fn):
    st = Store(tmp_path / "s.db")
    ts = TeamStore(st)
    tr = TeamRunner(ts, BarrierManager(st), fn)
    team = orchestrate.team_for(lead, members, "the task")
    rid = ts.create_run("c", "the task", team)
    return ts, asyncio.run(tr.run(rid, "the task", parent_tools=PARENT))


def test_coordinator_calls_only_the_chosen_agents_then_combines(tmp_path):
    seen = []

    async def fn(job):
        seen.append(job.role.role_id)
        if job.role.role_id == "lead" and "Decide which" in job.goal:
            return MemberResult(True, '{"calls":[{"agent":"a","ask":"look at costs"}]}')
        if job.role.role_id == "lead":
            return MemberResult(True, "combined: " + ("a out" if "a out" in job.goal else "?") + ("" if "b out" not in job.goal else " BAD"))
        return MemberResult(True, f"{job.role.role_id} out")
    ts, out = run_team(tmp_path, role("lead", pattern="coordinator", members=["a", "b"]), [role("a"), role("b")], fn)
    assert seen == ["lead", "a", "lead"] and out["status"] == "done" and "combined: a out" in out["answer"] and "BAD" not in out["answer"]
    assert {m["role_id"]: m["status"] for m in ts.members(out["run_id"])}["b"] == "skipped"


def test_coordinator_with_an_unreadable_plan_calls_everyone_and_says_partial(tmp_path):
    async def fn(job):
        return MemberResult(True, "no json here" if "Decide which" in job.goal else f"{job.role.role_id} out")
    ts, out = run_team(tmp_path, role("lead", pattern="coordinator", members=["a", "b"]), [role("a"), role("b")], fn)
    assert out["status"] == "partial" and {m["role_id"]: m["status"] for m in ts.members(out["run_id"])}["b"] == "done"


# ------------------------------------------------------------------ lint
def draft_of(studio, **over):
    from kai.teams.agent_view import draft_from_form
    return draft_from_form({"name": "boss", "title": "Boss", "description": "leads other agents on research jobs", "persona": "You lead. {task}", "deliverable": "a brief",
                            "tools": ["web_search"], "examples": "lead research, run a research team", **over})


def codes(studio, **over):
    d = draft_of(studio, **over)
    return {f.code for f in lint_agent(d, studio.catalog_fn(), parent_tools=studio.parent_tools_fn(), existing=studio._existing(), agents=studio._agents()).findings}


def test_lint_checks_who_an_agent_calls(tmp_path):
    studio, lib, st = make(tmp_path, Ask([good()]))
    lib.add_skill("worker", role_to_text(role("worker")), source="hand", status="active")
    lib.add_skill("loopy", role_to_text(role("loopy", pattern="parallel", members=["boss"])), source="hand", status="active")
    lib.add_skill("fresh", role_to_text(role("fresh")), source="hand", status="draft")
    assert "MEMBER_UNKNOWN" in codes(studio, pattern="parallel", members="ghost")
    assert "SELF_CALL" in codes(studio, pattern="parallel", members="boss,worker")
    assert "MEMBERS_FEW" in codes(studio, pattern="debate", members="worker")
    assert "MEMBERS_FEW" in codes(studio, pattern="sequential", members="")
    assert "MEMBER_NOT_LIVE" in codes(studio, pattern="critique", members="fresh")
    assert "CALL_CYCLE" in codes(studio, pattern="parallel", members="loopy")
    assert "MEMBERS_IGNORED" in codes(studio, pattern="single", members="worker")
    ok = codes(studio, pattern="sequential", members="worker")
    assert not ({"MEMBER_UNKNOWN", "SELF_CALL", "MEMBERS_FEW", "CALL_CYCLE"} & ok)


# ------------------------------------------------------------------ REST
@pytest.fixture
def api(tmp_path):
    studio, lib, st = make(tmp_path, Ask([good()]))
    lib.add_skill("worker", role_to_text(role("worker")), source="hand", status="active")
    app = FastAPI()
    install_handlers(app)
    svc, ts, chat = build(tmp_path / "t", says, no_model)
    app.include_router(make_teams_api(svc, AgentChat(studio)))
    return TestClient(app), lib


FORM = {"name": "boss", "title": "Boss", "description": "leads other agents on research jobs", "persona": "You lead. {task}", "deliverable": "a brief",
        "tools": ["web_search"], "pattern": "parallel", "members": ["worker"], "examples": ["lead research", "run a research team"]}


def test_options_lists_what_the_builder_can_pick(api):
    c, _ = api
    j = c.get("/api/agent-builder/options").json()
    assert {t["name"] for t in j["tools"]} >= {"web_search"} and "skill_create" not in {t["name"] for t in j["tools"]}
    assert [a["name"] for a in j["agents"]] == ["worker"] and {p["id"] for p in j["patterns"]} == set(orchestrate.INFO)


def test_preview_describes_without_saving_and_flags_problems(api):
    c, lib = api
    j = c.post("/api/agent-builder/preview", json={"form": {**FORM, "members": ["worker", "ghost"]}}).json()
    assert [m["id"] for m in j["members"]] == ["worker", "ghost"] and not j["members"][1]["exists"]
    assert any(f["code"] == "MEMBER_UNKNOWN" for f in j["findings"]) and not j["ok"]
    assert j["layout"] == [[{"id": "worker", "role": "worker"}, {"id": "ghost", "role": "worker"}], [{"id": "boss", "role": "lead"}]]
    assert [a["name"] for a in lib.all_skills()] == ["worker"]


def test_compose_saves_a_draft_a_person_must_approve_and_inspect_shows_it(api):
    c, lib = api
    assert c.post("/api/agents/compose", json={"form": {**FORM, "members": ["ghost"]}}).status_code == 400
    r = c.post("/api/agents/compose", json={"form": FORM})
    assert r.status_code == 200 and r.json()["kind"] == "drafted"
    j = c.get("/api/agents/boss/inspect").json()
    assert j["status"] == "draft" and j["pattern"] == "parallel" and j["members"][0]["id"] == "worker" and j["verified"] is True
    assert j["tools"][0]["name"] == "web_search" and j["tools"][0]["via"] == ["agent"] and j["report"]["manual"]
    assert c.post("/api/agents/boss/approve").json()["status"] == "active"


def test_editing_a_live_agent_stages_a_change_and_inspect_shows_the_difference(api):
    c, lib = api
    c.post("/api/agents/compose", json={"form": FORM})
    c.post("/api/agents/boss/approve")
    r = c.post("/api/agents/compose", json={"form": {**FORM, "tools": ["web_search", "read_page"], "pattern": "sequential"}})
    assert r.json()["kind"] == "staged"
    j = c.get("/api/agents/boss/inspect").json()
    assert j["staged"] and j["changes"]["tools_added"] == ["read_page"] and j["changes"]["pattern"] == ["parallel", "sequential"]
    assert j["live"]["pattern"] == "parallel"


def test_describe_fills_the_form_and_try_runs_it_without_saving(api):
    c, lib = api
    r = c.post("/api/agent-builder/suggest", json={"request": "check portuguese freelancer tax filing rules and deadlines"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["form"]["name"] == "tax-checker" and j["form"]["tools"] == ["web_search", "read_page"] and j["view"]["tools"]
    assert [a["name"] for a in lib.all_skills()] == ["worker"]                       # describing saves nothing
    assert c.post("/api/agent-builder/suggest", json={"request": " "}).status_code == 400
    t = c.post("/api/agent-builder/try", json={"form": {**FORM, "pattern": "single", "members": []}, "sample": "find deadlines"}).json()
    assert t["status"] and "steps" in t and [a["name"] for a in lib.all_skills()] == ["worker"]
    blocked = c.post("/api/agent-builder/try", json={"form": {**FORM, "members": ["ghost"]}}).json()
    assert blocked["status"] == "blocked" and not blocked["passed"]


def test_view_lists_files_and_mcp_tools(api):
    c, _ = api
    v = c.post("/api/agent-builder/preview", json={"form": {**FORM, "pattern": "single", "members": [], "tools": ["web_search", "mcp_gh_list_issues"]}}).json()
    assert v["files"][0]["name"] == "AGENT.md" and v["files"][0]["text"], v
    assert any(t["kind"] == "mcp" and t["server"] == "gh" for t in v["tools"]) and v["mcp"] == [{"server": "gh", "tools": ["mcp_gh_list_issues"]}]
    assert all(t["kind"] == "tool" for t in v["tools"] if not t["name"].startswith("mcp_"))


def test_a_built_in_agent_cannot_be_deleted(api):
    c, lib = api
    lib.add_skill("shipped", "---\nname: shipped\ndescription: x\n---\nbody\n", source="hand", status="active")
    assert c.delete("/api/agents/shipped").status_code == 400
    assert c.delete("/api/agents/shipped?builtin=true").status_code == 400
    assert any(a["name"] == "shipped" for a in lib.all_skills())
