"""PSK-20/21: plain words reach the `skill_author` card, nothing else is stolen by it, `/skill run` pins a skill, the tools are registered."""
import pytest

from kai.onebrain import routing_eval as R
from kai.onebrain.brain import Brain
from kai.onebrain.catalog import Catalog
from kai.onebrain.request import Request
from kai.onebrain.selector import Selector

GOLDEN = R.GOLDEN.with_name("routing_skills.jsonl")


def test_skill_golden_set_passes_the_bar():
    rows = R.load(GOLDEN)
    assert len(rows) >= 15
    s = R.score(Selector(Catalog.build()).rank, rows)
    assert s["passed"] and s["all"]["top1"] >= 0.9, s["misses"]


def test_the_card_is_curated_and_a_host_wired_agent():
    c = Catalog.build().get("skill_author")
    assert c is not None and c.kind == "agent" and c.risk == "WRITE_LOCAL" and c.examples and c.triggers


@pytest.mark.parametrize("text", [
    "run my standup skill on today's notes", "use the skill I made for emails", "improve my communication skills", "what skills should I learn for data science",
    "I want to study Docker networking", "do a deep research on skill gaps in India", "write a technical blog on Kafka", "stock analysis of Reliance",
    "what is a skill tree in games",
])
def test_other_requests_are_not_taken_by_skill_author(text):
    s = Selector(Catalog.build()).select(text)
    assert not (s.strong and s.top == "skill_author"), (text, s.as_meta())


async def test_skill_run_pins_that_skill_or_says_why_not(tmp_path):
    from kai.skills import SkillLibrary  # noqa: PLC0415
    lib = SkillLibrary(tmp_path)
    lib.add_skill("standup", "---\ndescription: summarise standup notes\nexamples: summarise my standup\ntools: mail_search\n---\n1. read the notes\n")
    lib.add_skill("old", "---\ndescription: an old one\n---\n1. x\n", status="disabled")
    brain = Brain(lambda k, p: "chat", catalog_fn=lambda: Catalog.build(skills_dir=tmp_path / "skills"))
    d = await brain.decide(Request(text="today's notes", origin="slash", hints=("skill:standup",), slash="skill", raw="/skill run standup today's notes"))
    assert d.shape == "loop" and d.capability == "skill:standup"
    assert "standup" in brain.playbook_for(d.plan if False else brain.select("today's notes", ("skill:standup",)), "skill:standup")
    d = await brain.decide(Request(text="x", origin="slash", hints=("skill:old",), slash="skill", raw="/skill run old x"))
    assert d.shape == "unavailable" and "disabled" in d.arg
    d = await brain.decide(Request(text="x", origin="slash", hints=("skill:ghost",), slash="skill", raw="/skill run ghost x"))
    assert d.shape == "unavailable"


def test_skill_tools_register_and_there_is_no_approve_tool():
    from kai.skillstudio.tools import register_skill_tools  # noqa: PLC0415
    from kai.tools_registry import Risk, ToolRegistry  # noqa: PLC0415

    class Studio:
        lib = None
    chat = type("C", (), {"studio": Studio()})()
    reg = ToolRegistry()
    names = register_skill_tools(reg, chat)
    assert set(names) == {"skill_create", "skill_update", "skill_delete", "skill_restore", "skill_run", "skill_list"}
    assert not any("approve" in n for n in names)
    assert reg.get("skill_delete").risk == Risk.DESTRUCTIVE and reg.get("skill_list").risk == Risk.READ
