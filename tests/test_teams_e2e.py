"""PTM-37/43/44: first end-to-end (mocked models), creation authority, and the gap-task path with an over-privileged draft rejected."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from kai.onebrain.catalog import Capability, Catalog
from kai.orchestrator_barrier import BarrierManager
from kai.paths import resource_root
from kai.store import Store
from kai.teams.agents import AgentLibrary
from kai.teams.catalog import planner_catalog
from kai.teams.chat import TeamChat, on_team_finished, on_team_started
from kai.teams.planner import TeamPlanner
from kai.teams.playbooks import Playbooks
from kai.teams.runner import MemberResult, TeamRunner
from kai.teams.service import TeamService
from kai.teams.spec import RoleSpec, TeamSpec
from kai.teams.store import TeamStore
from kai.tools_registry import Risk
from kai.work import team_rows

pytestmark = pytest.mark.fast
TOOLS = ("web_search", "read_page", "recall_memory", "file_write", "skill_create", "team_start", "agent_create")


def base():
    return Catalog([Capability(name=n, kind="tool", description=f"{n} tool", risk="READ" if n != "file_write" else "WRITE_LOCAL") for n in TOOLS])


class Reg:
    def list(self, *a):
        return [SimpleNamespace(name=n, tags=()) for n in TOOLS]


class FakeChat:
    def __init__(self):
        self.posts = []
        self.st = SimpleNamespace(a=SimpleNamespace(set_session_unread=self._unread))
        self.event_bus = None

    async def _unread(self, sid, v):
        pass

    async def _final(self, sid, kind, body, meta=None):
        self.posts.append((sid, body, meta))
        return body


def build(tmp_path, exec_fn, ask, home=None):
    st = Store(tmp_path / "s.db")
    ts = TeamStore(st)
    if home is None:
        home = resource_root()
    pbs = Playbooks(home)
    cat_fn = lambda: planner_catalog(base(), pbs)   # noqa: E731
    chat = FakeChat()
    svc = TeamService(ts, TeamRunner(ts, BarrierManager(st), exec_fn), TeamPlanner(ask, pbs, cat_fn), registry=Reg(), catalog_fn=cat_fn,
                      agents_lib=AgentLibrary(tmp_path), on_start=lambda r: on_team_started(chat, r), on_finish=lambda r: on_team_finished(chat, r))
    return svc, ts, chat


async def no_model(*a, **k):
    raise AssertionError("a playbook team must not need a planning model call")


async def says(job):
    return MemberResult(True, f"{job.role.role_id}: finding [source: example.org]", cost_usd=0.02, steps=3)


def test_brainstorm_task_becomes_a_team_waits_for_your_yes_then_joins_and_lands_in_the_chat_and_on_the_board(tmp_path):
    svc, ts, chat = build(tmp_path, says, no_model)
    face = TeamChat(svc)

    async def go():
        text, meta = await face.request("brainstorm ideas for a side business with several angles", "c1")
        assert "needs your yes" in text and meta["team"]["status"] == "awaiting_plan" and ts.get_run(meta["team"]["id"])["cost_usd"] == 0
        assert [a["label"] for a in meta["team"]["actions"]] == ["Start", "Cancel"] and chat.posts[0][2]["team"]["status"] == "awaiting_plan"
        text2, meta2 = await face.request("go", "c1")
        assert text2.startswith("Started")
        await svc.wait(meta["team"]["id"])
        return meta
    meta = asyncio.run(go())
    assert len(meta["team"]["members"]) >= 5
    sid, body, m = chat.posts[-1]
    assert "Who did what" in body and sid == "c1" and m["team"]["status"] == "done" and m["agent"] == "team"
    rows = team_rows(ts)
    assert rows[0]["kind"] == "team" and rows[0]["status"] == "done" and sum(1 for r in rows if r["kind"] == "team_member") == len(meta["team"]["members"])


def test_a_plain_chat_task_stays_with_one_agent(tmp_path):
    svc, ts, chat = build(tmp_path, says, no_model)
    text, meta = asyncio.run(TeamChat(svc).request("write a polite email to my landlord about the heater", "c1"))
    assert meta is None and "one agent" in text.lower() and ts.list_runs() == []


def test_slash_team_forces_a_team_and_status_cancel_work(tmp_path):
    gate = asyncio.Event()

    async def slow(job):
        await gate.wait()
        return MemberResult(True, "x")
    svc, ts, chat = build(tmp_path, slow, no_model)
    face = TeamChat(svc)

    async def go():
        _, meta = await face.request("brainstorm names for a bakery", "c1", forced=True)
        rid = meta["team"]["id"]
        await face.request("go", "c1")
        await asyncio.sleep(0.05)
        st_text, st_meta = await face.request("status", "c1")
        assert rid in st_text and st_meta["team"]["status"] == "running"
        c_text, _ = await face.request("cancel", "c1")
        assert "Cancelled" in c_text
        await svc.wait(rid)
        return rid
    rid = asyncio.run(go())
    assert ts.get_run(rid)["status"] == "cancelled"


def test_an_unknown_subcommand_without_a_waiting_plan_says_so(tmp_path):
    svc, ts, chat = build(tmp_path, says, no_model)
    text, _ = asyncio.run(TeamChat(svc).request("go", "c1"))
    assert "no team plan" in text.lower()


# ---------------------------------------------------------------- PTM-43 creation authority
def role(rid, tools, **kw):
    return RoleSpec.from_dict({"role_id": rid, "title": rid, "tools": tools, "deliverable": "notes", "persona_prompt": "p", **kw})


def test_a_member_never_gets_a_creation_or_team_tool_even_if_the_parent_has_it():
    r = role("sneaky", ["web_search", "skill_create", "team_start", "agent_create"])
    parent = frozenset(TOOLS)
    assert r.effective_tools(parent) == frozenset({"web_search"})
    scope = r.to_scope(parent, Risk.WRITE_LOCAL)
    assert not any(t.startswith(("skill_", "agent_", "team_")) for t in scope.allowed_tools) and scope.strict is True


def test_a_drafted_role_listing_skill_create_is_rejected_by_lint():
    from kai.teams.lint import lint_team  # noqa: PLC0415

    t = TeamSpec("t", "t", "fanout_join", [role("a", ["skill_create"]), role("j", ["web_search"])], {"join": "j"})
    rep = lint_team(t, base(), parent_tools=frozenset(TOOLS))
    assert "CREATION_TOOL" in {f.code for f in rep.errors}


def test_the_members_of_a_started_team_cannot_start_another_team(tmp_path):
    seen = []

    async def spy(job):
        seen.append(job.scope.allowed_tools)
        return MemberResult(True, "x")
    svc, ts, chat = build(tmp_path, spy, no_model)

    async def go():
        face = TeamChat(svc)
        _, meta = await face.request("brainstorm names for a bakery with several angles", "c", forced=True)
        await face.request("go", "c")
        await svc.wait(meta["team"]["id"])
    asyncio.run(go())
    assert seen and all(not any(t.startswith(("skill_", "agent_", "team_")) for t in tools) for tools in seen)
    assert len(ts.list_runs()) == 1


# ---------------------------------------------------------------- PTM-44 gap task: drafted role + drafted skill, over-privileged draft rejected
def plan_json(role_tools):
    return json.dumps({"name": "gap team", "shape": "fanout_join", "edges": {"join": "n3"}, "needs": [
        {"id": "n1", "title": "Tax rules checker", "description": "check the filing rules for freelancers in Portugal", "persona": "You check official tax rules and cite the page.",
         "tools": list(role_tools), "risk_ceiling": "READ", "deliverable": "deadlines and rules with sources",
         "procedure": ["search the official tax site", "list the deadlines", "cite the page"]},
        {"id": "n2", "title": "Cost modeller", "description": "estimate yearly cost of each option", "persona": "You estimate costs with stated assumptions.",
         "tools": ["web_search"], "risk_ceiling": "READ", "deliverable": "a cost table"},
        {"id": "n3", "title": "Joiner", "description": "join the findings", "persona": "You join findings into one answer.", "tools": ["recall_memory"],
         "risk_ceiling": "READ", "deliverable": "one answer"}]})


class Claude:
    def __init__(self, *texts):
        self.texts, self.calls = list(texts), 0

    async def __call__(self, kind, prompt, **kw):
        self.calls += 1
        return SimpleNamespace(text=self.texts.pop(0) if len(self.texts) > 1 else self.texts[0])


def test_gap_task_drafts_a_role_and_a_skill_runs_and_leaves_the_library_untouched(tmp_path):
    claude = Claude(plan_json(["web_search"]))
    svc, ts, chat = build(tmp_path, says, claude, home=tmp_path)   # an empty home: no saved roles, so every need is a gap

    async def go():
        text, meta = await TeamChat(svc).request("plan my freelance tax filing in Portugal and compare the costs of the options", "c", forced=True)
        if meta is None:
            return text, meta
        await svc.wait(meta["team"]["id"])
        return text, meta
    text, meta = asyncio.run(go())
    assert claude.calls >= 1 and meta is not None, text
    drafted = [m for m in meta["team"]["members"] if m["origin"] == "drafted"]
    assert drafted
    run = ts.get_run(meta["team"]["id"])
    assert run["status"] == "done" and run["team"].ephemeral_skills, run
    assert not (tmp_path / "agents").exists() or not any((tmp_path / "agents").iterdir())   # nothing was saved: only a person saves


def test_an_over_privileged_draft_is_not_run(tmp_path):
    bad = plan_json(["web_search", "skill_create", "mail_send"])
    claude = Claude(bad, bad, bad)
    svc, ts, chat = build(tmp_path, says, claude, home=tmp_path)
    text, meta = asyncio.run(TeamChat(svc).request("plan my freelance tax filing in Portugal and compare the costs of the options", "c", forced=True))
    run_ids = [r["run_id"] for r in ts.list_runs()]
    for rid in run_ids:   # whatever was planned, no member holds a creation tool or one the parent does not have
        for r in ts.get_run(rid)["team"].roles:
            assert not any(t.startswith(("skill_", "agent_", "team_")) for t in r.tools) and "mail_send" not in r.tools
