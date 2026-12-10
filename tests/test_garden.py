"""PG-01: the Garden read (docs/analysis/ANALYSIS-garden-2026-12-04.md). One read joins skills, agents, teams and build phases."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.test_teams_e2e import build, no_model, says

from kai.errors import install_handlers
from kai.paths import resource_root
from kai.skills import SkillLibrary
from kai.teams import garden
from kai.teams.agents import AgentLibrary
from kai.teams.api import make_teams_api
from kai.teams.playbooks import Playbooks

pytestmark = pytest.mark.fast

AGENT = "---\ntitle: Sceptic\ndescription: Doubts claims\ntools: web_search\nskills: cite-sources\ntier: H1\nrisk_ceiling: READ\ndeliverable: a list of doubts\n---\nDoubt {task}\n"
SKILL = "---\nname: cite-sources\ndescription: Always cite where a fact came from\n---\nCite every fact.\n"


@pytest.fixture
def libs(tmp_path):
    skills, agents = SkillLibrary(tmp_path), AgentLibrary(tmp_path)
    skills.add_skill("cite-sources", SKILL, source="studio", created_by="chat")
    skills.add_skill("hand-made", SKILL.replace("cite-sources", "hand-made"), source="hand", created_by="kai")
    agents.add_skill("sceptic", AGENT, source="studio", created_by="chat", status="draft")
    return skills, agents, Playbooks(tmp_path, agents)


def by(rows, name):
    return next(r for r in rows if r["name"] == name)


def test_every_item_says_where_it_came_from_and_what_it_links_to(libs):
    skills, agents, pbs = libs
    g = garden.build(skills, pbs)
    sk, ag = by(g["skills"], "cite-sources"), by(g["agents"], "sceptic")
    assert sk["kind"] == "skill" and sk["origin"] == "chat" and by(g["skills"], "hand-made")["origin"] == "built-in"
    assert ag["kind"] == "agent" and ag["status"] == "draft" and ag["origin"] == "chat" and ag["title"] == "Sceptic"
    assert ag["carries"] == ["cite-sources"] and sk["carried_by"] == ["sceptic"]
    assert ag["risk"] == "READ" and ag["tools"] == ["web_search"]


def test_a_staged_change_and_a_failing_item_are_flagged(libs):
    skills, agents, pbs = libs
    skills.stage("cite-sources", SKILL + "More.\n")
    for _ in range(6):
        skills.record_use("hand-made", False)
    g = garden.build(skills, pbs)
    assert by(g["skills"], "hand-made")["weak"] is True
    assert by(g["skills"], "cite-sources")["staged"] is True
    assert by(g["skills"], "cite-sources")["weak"] is False


def test_agents_know_the_teams_and_build_phases_they_work_in():
    g = garden.build(None, Playbooks(resource_root()))
    rev = by(g["agents"], "reviewer")
    assert "build team" in rev["works_in"] and "build: review" in rev["works_in"]
    assert "research team" in by(g["agents"], "researcher")["works_in"]
    assert g["skills"] == []


def test_the_garden_endpoint_returns_the_same_read(tmp_path):
    app = FastAPI()
    install_handlers(app)
    svc, *_ = build(tmp_path / "t", says, no_model)
    app.include_router(make_teams_api(svc))
    j = TestClient(app).get("/api/garden").json()
    assert {"agents", "skills"} <= set(j) and by(j["agents"], "reviewer")["kind"] == "agent"


# ------------------------------------------------------------------ PG-03: last runs and their output
def test_skill_runs_are_the_chat_messages_sent_with_that_skill_and_the_answer_that_followed(tmp_path):
    from kai.store import Store
    st = Store(tmp_path / "s.db")
    st.create_session(sid="c1")
    u1 = st.add_chat("c1", "user", "text", "/skill run cite-sources check this claim")
    st.add_chat("c1", "assistant", "text", "Answered with sources.")
    st.add_chat("c1", "user", "text", "/skill run cite-sources-extra other")
    st.add_chat("c1", "assistant", "text", "wrong skill")
    st.add_chat("c1", "user", "text", "plain question")
    rows = garden.runs(st, None, "skill", "cite-sources")
    assert len(rows) == 1
    r = rows[0]
    assert r["kind"] == "skill" and r["name"] == "cite-sources" and r["task"] == "check this claim" and r["output"] == "Answered with sources."
    assert r["session"] == "c1" and r["message_id"] and r["id"] == f"m{u1}"


def test_agent_runs_are_the_solo_team_runs_with_the_chat_message_that_carried_the_answer(tmp_path):
    import asyncio

    svc, ts, chat = build(tmp_path / "t", says, no_model)
    asyncio.run(_solo(svc, "c1"))
    run = ts.list_runs("c1")[0]
    ts.st.create_session(sid="c1")
    mid = ts.st.add_chat("c1", "assistant", "text", "answer text", meta={"team": {"id": run["run_id"], "status": "done"}})
    rows = garden.runs(ts.st, ts, "agent", "reviewer")
    assert len(rows) == 1 and rows[0]["task"].startswith("check my plan") and rows[0]["status"] == "done" and rows[0]["message_id"] == mid
    assert rows[0]["output"].startswith("reviewer:") and rows[0]["cost_usd"] > 0
    assert garden.runs(ts.st, ts, "agent", "researcher") == []


async def _solo(svc, sid):
    s = await svc.start_solo("reviewer", "check my plan", sid)
    await svc.wait(s.run_id)


def test_runs_endpoint_lists_by_item_or_everything_and_a_missing_kind_is_refused(tmp_path):
    import asyncio
    app = FastAPI()
    install_handlers(app)
    svc, ts, _ = build(tmp_path / "t", says, no_model)
    asyncio.run(_solo(svc, "c1"))
    app.include_router(make_teams_api(svc))
    c = TestClient(app)
    assert [r["name"] for r in c.get("/api/garden/runs").json()["runs"]] == ["reviewer"]
    assert c.get("/api/garden/runs", params={"kind": "agent", "name": "reviewer"}).json()["runs"][0]["status"] == "done"
    assert c.get("/api/garden/runs", params={"kind": "agent", "name": "ghost"}).json()["runs"] == []
    assert c.get("/api/garden/runs", params={"kind": "plant"}).status_code == 400


# ------------------------------------------------------------------ PG-04: see a staged change before approving it
def test_a_staged_change_can_be_read_before_it_is_approved(libs):
    skills, agents, pbs = libs
    skills.stage("cite-sources", SKILL + "Staged line.\n")
    assert "Staged line." in garden.pending(skills, pbs, "skill", "cite-sources")
    assert garden.pending(skills, pbs, "skill", "hand-made") == ""
    assert garden.pending(skills, pbs, "agent", "sceptic") == ""
    assert garden.pending(skills, pbs, "skill", "ghost") == ""
    assert garden.pending(None, pbs, "skill", "cite-sources") == ""


def test_pending_endpoint_validates_the_kind(tmp_path):
    app = FastAPI()
    install_handlers(app)
    svc, *_ = build(tmp_path / "t", says, no_model)
    app.include_router(make_teams_api(svc))
    c = TestClient(app)
    assert c.get("/api/garden/pending", params={"kind": "agent", "name": "reviewer"}).json() == {"text": ""}
    assert c.get("/api/garden/pending", params={"kind": "plant", "name": "x"}).status_code == 400
