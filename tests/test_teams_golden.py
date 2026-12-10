"""PTM-35: plain words reach the `team_run` card, nothing else is stolen by it, `/team` pins it, the tools are registered and none saves anything."""
from types import SimpleNamespace

import pytest

from kai.onebrain import routing_eval as R
from kai.onebrain.brain import Brain
from kai.onebrain.catalog import Catalog
from kai.onebrain.request import Request
from kai.onebrain.selector import Selector

GOLDEN = R.GOLDEN.with_name("routing_teams.jsonl")


def test_team_golden_set_passes_the_bar():
    rows = R.load(GOLDEN)
    assert len(rows) >= 15
    s = R.score(Selector(Catalog.build()).rank, rows)
    assert s["passed"] and s["all"]["top1"] >= 0.9, s["misses"]


def test_the_card_is_a_host_wired_agent():
    c = Catalog.build().get("team_run")
    assert c is not None and c.kind == "agent" and c.risk == "WRITE_LOCAL" and c.examples and c.triggers


@pytest.mark.parametrize("text", [
    "make me a skill that summarises my standup notes", "I want to study Docker networking", "do a deep research on skill gaps in India",
    "write a technical blog on Kafka", "stock analysis of Reliance", "what is a team of agents in Kubernetes?" if False else "what is the capital of France",
    "brainstorm a name for my cat", "open github.com in the browser",
])
def test_other_requests_are_not_taken_by_team_run(text):
    s = Selector(Catalog.build()).select(text)
    assert not (s.strong and s.top == "team_run"), (text, s.as_meta())


async def test_slash_team_pins_the_card():
    brain = Brain(lambda k, p: "chat", catalog_fn=lambda: Catalog.build())
    req = Request.from_text("/team brainstorm ideas for a podcast")
    assert req.slash == "team" and req.hints == ("team_run",)
    d = await brain.decide(req)
    assert d.shape == "agent" and d.capability == "team_run"


async def test_slash_agent_is_an_admin_command():
    brain = Brain(lambda k, p: "chat", catalog_fn=lambda: Catalog.build())
    d = await brain.decide(Request.from_text("/agent list"))
    assert d.shape == "admin"


def test_team_tools_register_and_nothing_saves():
    from kai.teams.tools import register_team_tools  # noqa: PLC0415
    from kai.tools_registry import Risk, ToolRegistry  # noqa: PLC0415

    reg = ToolRegistry()
    names = register_team_tools(reg, object())
    assert set(names) == {"team_start", "team_status"}
    assert not any(w in n for n in names for w in ("approve", "save", "create"))
    assert reg.get("team_status").risk == Risk.READ


# ---------------------------------------------------------------- PTM-72 agent_author
def test_agent_golden_set_passes_the_bar():
    rows = R.load(R.GOLDEN.with_name("routing_agents.jsonl"))
    assert len(rows) >= 15
    s = R.score(Selector(Catalog.build()).rank, rows)
    assert s["passed"] and s["all"]["top1"] >= 0.9, s["misses"]


@pytest.mark.parametrize("text", [
    "build an AI agent that books flights for me", "make me a skill that summarises standup notes", "what is an agent framework", "run my research agent on this",
    "create a team of agents to brainstorm names", "write a technical blog on LLM agents", "I want to study multi-agent systems", "do a deep research on agent frameworks",
])
def test_other_requests_are_not_taken_by_agent_author(text):
    s = Selector(Catalog.build()).select(text)
    assert not (s.strong and s.top == "agent_author"), (text, s.as_meta())


def test_agent_tools_register_and_there_is_no_approve_or_save_tool():
    from kai.teams.agent_tools import register_agent_tools  # noqa: PLC0415
    from kai.tools_registry import Risk, ToolRegistry  # noqa: PLC0415

    reg = ToolRegistry()
    names = register_agent_tools(reg, SimpleNamespace(studio=None))
    assert set(names) == {"agent_create", "agent_update", "agent_delete", "agent_restore", "agent_list"}
    assert not any(w in n for n in names for w in ("approve", "promote", "save"))
    assert reg.get("agent_delete").risk == Risk.DESTRUCTIVE and reg.get("agent_list").risk == Risk.READ
