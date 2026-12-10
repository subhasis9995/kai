"""PTM-57: the shipped playbooks load, instantiate to lint-clean teams, and route (planner catalog) from their own examples."""
import pytest

from kai.onebrain.catalog import Capability, Catalog
from kai.paths import resource_root
from kai.teams.lint import lint_team
from kai.teams.playbooks import Playbooks

pytestmark = pytest.mark.fast
HOME = resource_root()
ALL = frozenset({"web_search", "read_page", "recall_memory"})
CAT = Catalog([Capability(name=n, kind="tool", description=n, risk="READ") for n in ALL])


@pytest.mark.parametrize("name,shape", [("brainstorm", "fanout_join"), ("research", "fanout_join"), ("review", "fanout_join"), ("decision", "debate")])
def test_shipped_playbook_instantiates_and_lints_clean(name, shape):
    pbs = Playbooks(HOME)
    team = pbs.instantiate(name, "decide between Postgres and MySQL for a small app", {"researcher": 3, "critic": 3})
    assert team is not None and team.shape == shape and team.source == f"playbook:{name}"
    rep = lint_team(team, CAT, parent_tools=ALL)
    assert not rep.errors, [f.code for f in rep.errors]


def test_debate_edges_expand_to_the_two_advocates():
    team = Playbooks(HOME).instantiate("decision", "tabs or spaces")
    assert team.edges["sides"] == ["advocate-1", "advocate-2"] and team.edges["decider"] == "evaluator" and team.edges["rounds"] == 2
    assert team.edges["rounds"] <= team.caps.revisions


def test_every_shipped_role_exists_and_is_read_only():
    pbs = Playbooks(HOME)
    for rid in ("researcher", "evaluator", "synthesizer", "critic", "fact-checker", "advocate"):
        r = pbs.role(rid)
        assert r is not None and r.risk_ceiling == "READ"


@pytest.mark.parametrize("text,name", [
    ("brainstorm ideas for a podcast name", "brainstorm"),
    ("review this plan from several perspectives with independent critics", "review"),
    ("debate whether to use Postgres or MySQL, argue both sides", "decision"),
    ("research this from several angles and combine what you find", "research"),
])
def test_the_gate_hints_the_shipped_playbook_and_it_exists(text, name):
    from kai.teams.gate import decide_gate  # noqa: PLC0415

    g = decide_gate(text)
    assert g.mode == "team" and g.playbook == name, g
    assert Playbooks(HOME).get(name) is not None
