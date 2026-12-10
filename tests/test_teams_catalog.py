"""PTM-30/31: roles and playbooks are cards in a separate planner catalog; chat stays untouched."""
import pytest

from kai.onebrain.catalog import ROLE, TEAM, Capability, Catalog
from kai.onebrain.selector import Selector
from kai.paths import resource_root
from kai.teams.agents import AgentLibrary
from kai.teams.catalog import planner_catalog, role_card
from kai.teams.playbooks import Playbooks, parse_playbook, role_from_text, role_to_text

pytestmark = pytest.mark.fast

BASE = Catalog([Capability(name="web_search", kind="tool", description="search the web", risk="READ"),
                Capability(name="read_page", kind="tool", description="read a page", risk="READ"),
                Capability(name="recall_memory", kind="tool", description="recall", risk="READ")])


@pytest.fixture
def pbs(tmp_path):
    (tmp_path / "teams" / "brainstorm").mkdir(parents=True)
    (tmp_path / "teams" / "brainstorm" / "TEAM.md").write_text(
        "---\ndescription: brainstorm and evaluate options\nwhen_to_use: brainstorming ideas, comparing options\nexamples: brainstorm ideas for | compare these options\n"
        "shape: fanout_join\nroles: researcher*3-5, evaluator, synthesizer\njoin: synthesizer\ncaps: max_agents=7, parallel=3\n---\nbody", encoding="utf-8")
    lib = AgentLibrary(tmp_path)
    for rid, tools in (("researcher", "web_search, read_page"), ("evaluator", "web_search"), ("synthesizer", "recall_memory")):
        lib.add_skill(rid, f"---\ntitle: {rid.title()}\ndescription: the {rid}\ntools: {tools}\ndeliverable: notes on {{task}}\nrisk_ceiling: READ\n---\nYou are the {rid} for: {{task}}\n")
    return Playbooks(tmp_path, lib)


def test_roles_round_trip_through_agent_md():
    r = role_from_text("analyst", "---\ntitle: Analyst\ndescription: d\ntools: a, b\nskills: s1\ntier: L\nrisk_ceiling: WRITE_LOCAL\ndeliverable: x\nmax_steps: 5\n---\npersona")
    assert (r.tools, r.skills, r.tier, r.max_steps, r.persona_prompt) == (["a", "b"], ["s1"], "L", 5, "persona")
    assert role_from_text("analyst", role_to_text(r)).to_dict() == r.to_dict()


def test_playbook_parse_ranges_and_edges():
    pb = parse_playbook("p", "---\nroles: researcher*3-5, judge\njoin: judge\ncaps: max_agents=6\nshape: fanout_join\n---\nb")
    assert pb.role_refs == [("researcher", 3, 5), ("judge", 1, 1)] and pb.edges == {"join": "judge"} and pb.caps == {"max_agents": 6}


def test_instantiate_fills_task_clamps_counts_and_expands(pbs):
    t = pbs.instantiate("brainstorm", "side businesses", {"researcher": 9})
    ids = [r.role_id for r in t.roles]
    assert ids == ["researcher-1", "researcher-2", "researcher-3", "researcher-4", "researcher-5", "evaluator", "synthesizer"]
    assert t.source == "playbook:brainstorm" and t.edges == {"join": "synthesizer"} and t.caps.max_agents == 7
    assert "side businesses" in t.roles[0].persona_prompt and "{task}" not in t.roles[0].deliverable
    assert len(pbs.instantiate("brainstorm", "x").roles) == 5          # default is the low end: 3 researchers + evaluator + synthesizer
    assert pbs.instantiate("nope", "x") is None


def test_a_playbook_naming_a_missing_role_is_unhealthy_and_not_instantiable(pbs):
    pbs.agents.delete_skill("evaluator")
    assert pbs.instantiate("brainstorm", "x") is None
    cat = planner_catalog(BASE, pbs)
    assert cat.get("team:brainstorm").healthy is False and "evaluator" in cat.get("team:brainstorm").reason


def test_planner_catalog_has_role_and_team_cards_and_base_is_untouched(pbs):
    before = set(BASE.names())
    cat = planner_catalog(BASE, pbs)
    assert set(BASE.names()) == before and set(cat.names()) >= before
    assert cat.get("role:researcher").kind == ROLE and cat.get("team:brainstorm").kind == TEAM
    sel = Selector(cat)
    assert sel.select("brainstorm ideas for a side business", always_on=False).top == "team:brainstorm"


def test_role_card_is_unhealthy_when_a_tool_is_missing():
    r = role_from_text("x", "---\ntools: web_search, nonexistent\n---\np")
    assert role_card(r, BASE).healthy is False and role_card(r, None).healthy is True


def test_overlay_trial_works_for_a_candidate_role(pbs):
    cat = planner_catalog(BASE, pbs)
    cand = role_card(role_from_text("tax-helper", "---\ntitle: Tax helper\ndescription: explains income tax rules\ntools: web_search\n---\np"), BASE)
    over = cat.with_candidate(cand, healthy=True)
    assert over.get("role:tax-helper") is not None and cat.get("role:tax-helper") is None


def test_shipped_brainstorm_playbook_and_roles_load():
    pbs = Playbooks(resource_root())
    assert "brainstorm" in pbs.names()
    t = pbs.instantiate("brainstorm", "ideas")
    assert t is not None and [r.role_id for r in t.roles][-1] == "synthesizer" and t.edges["join"] == "synthesizer"
