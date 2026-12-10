"""PTM-32: the team gate, table-driven."""
import pytest

from kai.teams.gate import decide_gate

pytestmark = pytest.mark.fast

TEAM = [
    ("brainstorm ideas for a small side business I can run alone", "brainstorm"),
    ("compare Postgres, MySQL and SQLite for my app and tell me which one to pick", "brainstorm"),
    ("give me several different approaches to reduce our cloud bill and evaluate them", "research"),
    ("review this design from several different perspectives", "review"),
    ("I want a devil's advocate and a second opinion on my launch plan", "review"),
    ("research React, Vue, Svelte and Angular and what each is good for in 2026", "research"),
]
SINGLE = [
    "write an email to my landlord about the broken heater",
    "what is the capital of Australia",
    "summarise this paragraph for me please",
    "open the browser and go to my bank",
    "hi",
    "remind me to call mum tomorrow at six",
]


@pytest.mark.parametrize(("text", "hint"), TEAM)
def test_team_for_parallel_or_critic_work(text, hint):
    g = decide_gate(text)
    assert g.mode == "team" and g.playbook == hint, g


@pytest.mark.parametrize("text", SINGLE)
def test_single_agent_for_linear_work(text):
    assert decide_gate(text).mode == "single"


def test_the_user_can_refuse_and_force():
    assert decide_gate("brainstorm ideas for a podcast, just do it yourself").mode == "single"
    assert decide_gate("brainstorm ideas for a podcast name", forced=False).mode == "single"
    g = decide_gate("write my cover letter", forced=True)
    assert g.mode == "team" and "asked for a team" in g.reason
    assert decide_gate("a", forced=True).mode == "team"


def test_a_dedicated_job_is_never_re_routed():
    g = decide_gate("do a deep research comparing several options for solar panels", owned_job="deep_research")
    assert g.mode == "single" and "deep_research" in g.reason
