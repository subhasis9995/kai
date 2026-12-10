"""PTM-53/54: a skill with `team:` runs as that team; lint checks the name; a team run offers to become a skill (a person's command)."""
import asyncio
from types import SimpleNamespace

import pytest

from kai.onebrain.catalog import Capability, Catalog
from kai.skills import SkillLibrary
from kai.skillstudio.author import Draft, parse_draft, parse_draft_from_text
from kai.skillstudio.lint import lint
from kai.teams.chat import TeamChat
from kai.teams.spec import Caps, RoleSpec, TeamSpec

pytestmark = pytest.mark.fast
CAT = Catalog([Capability("web_search", description="search", risk="READ")])


def mk(**over):
    d = dict(name="idea-lab", description="brainstorm ideas with several agents", when_to_use="ideas", examples=["idea lab for x", "ideas please"], triggers=[],
             negative_phrases=["what is an idea"], tools=["web_search"], body="1. Run the team.\n2. If unsure, ask the user.", positive=["a", "b", "c"],
             negative=["x", "y", "z"], sample_input="ideas for a podcast", acceptance=["calls:web_search"], python=None)
    d.update(over)
    return Draft(**d)


def test_draft_writes_and_reads_the_team_line():
    d = mk(team="brainstorm")
    text = d.to_skill_md()
    assert "team: brainstorm" in text and parse_draft_from_text(text, "idea-lab").team == "brainstorm"
    assert "team:" not in mk().to_skill_md()                         # an ordinary skill's file is unchanged


def test_parse_draft_reads_team_and_defaults_to_empty():
    base = {"name": "a-b", "description": "d", "examples": ["x", "y"], "body": "1. do", "tests": {"positive": ["a"], "negative": ["b"], "sample_input": "s"}}
    assert parse_draft(__import__("json").dumps(base)).team == ""
    assert parse_draft(__import__("json").dumps({**base, "team": "Research"})).team == "research"


def test_lint_checks_the_playbook_name_only_when_it_knows_the_playbooks():
    assert "TEAM_UNKNOWN" in {f.code for f in lint(mk(team="nope"), CAT, teams=["brainstorm"]).errors}
    assert lint(mk(team="brainstorm"), CAT, teams=["brainstorm"]).ok
    assert lint(mk(team="nope"), CAT).ok                              # teams not given: skill lint behaves exactly as before


class FakeSvc:
    def __init__(self, lib, names):
        from kai.teams.service import TeamService  # noqa: PLC0415
        self.skill_team = lambda n: TeamService.skill_team(SimpleNamespace(skills_lib=lib, planner=SimpleNamespace(pbs=SimpleNamespace(names=lambda: names))), n)


def test_a_skill_with_team_frontmatter_resolves_to_its_playbook(tmp_path):
    lib = SkillLibrary(tmp_path)
    lib.add_skill("idea-lab", "---\ndescription: ideas\nteam: brainstorm\n---\n1. go\n")
    lib.add_skill("plain", "---\ndescription: ordinary\n---\n1. go\n")
    lib.add_skill("ghost", "---\ndescription: bad\nteam: gone\n---\n1. go\n")
    s = FakeSvc(lib, ["brainstorm"])
    assert s.skill_team("skill:idea-lab") == "brainstorm" and s.skill_team("plain") == "" and s.skill_team("ghost") == "" and s.skill_team("missing") == ""


def test_save_skill_hands_the_procedure_to_skill_studio_as_a_forced_request_and_never_saves_itself():
    t = TeamSpec("t", "T", "fanout_join", [RoleSpec.from_dict({"role_id": "a", "title": "A", "tools": ["web_search"], "deliverable": "notes", "persona_prompt": "p"})],
                 {"join": "a"}, Caps(), "playbook:brainstorm")
    run = {"run_id": "tr_1", "status": "done", "task_text": "brainstorm podcast names", "team": t}
    sent = []

    class SkillChat:
        async def request(self, text):
            sent.append(text)
            return "preview", {"skill_preview": {}}

    class Store:
        def list_runs(self, *a, **k):
            return [run]

        def get_run(self, rid):
            return run if rid == "tr_1" else None
    face = TeamChat(SimpleNamespace(store=Store(), agents_lib=None), SkillChat())
    out = asyncio.run(face.request("save-skill tr_1", "c"))
    assert out == ("preview", {"skill_preview": {}}) and len(sent) == 1
    assert sent[0].endswith("!") and "brainstorm podcast names" in sent[0] and "team to `brainstorm`" in sent[0]
    face2 = TeamChat(SimpleNamespace(store=Store(), agents_lib=None), None)
    assert "not available" in asyncio.run(face2.request("save-skill tr_1", "c"))[0]
    run["status"] = "running"
    assert "finished" in asyncio.run(face.request("save-skill tr_1", "c"))[0]
