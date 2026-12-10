"""PTM-20: RoleSpec / TeamSpec, the permission formula (TM-I2) and strict scopes."""
import pytest

from kai.teams.spec import Caps, EmptyToolsError, RoleSpec, SkillDraft, SpecError, TeamSpec
from kai.tools_registry import Risk

pytestmark = pytest.mark.fast

PARENT = frozenset({"web_search", "file_write", "mail_search"})


def role(**kw):
    return RoleSpec.from_dict({"role_id": "researcher", "title": "Researcher", "tools": ["web_search"], **kw})


def test_effective_tools_are_role_plus_skill_tools_limited_to_the_parent():
    r = role(skills=["standup"], tools=["web_search", "shell_exec"])
    eff = r.effective_tools(PARENT, {"standup": ["mail_search", "host_shell"]})
    assert eff == frozenset({"web_search", "mail_search"})        # shell_exec and host_shell are not in the parent turn


def test_ceiling_is_the_lower_of_role_and_parent():
    assert role(risk_ceiling="WRITE_LOCAL").effective_ceiling(Risk.READ) == Risk.READ
    assert role(risk_ceiling="READ").effective_ceiling(Risk.WRITE_EXTERNAL) == Risk.READ
    assert role(risk_ceiling="NONSENSE").risk_ceiling == "READ"   # unknown risk name falls to the safer side


def test_to_scope_is_strict_and_carries_persona():
    s = role(persona_prompt="be careful", risk_ceiling="WRITE_LOCAL").to_scope(PARENT, Risk.WRITE_EXTERNAL)
    assert s.strict is True and s.allowed_tools == frozenset({"web_search"}) and s.persona_prompt == "be careful"
    assert s.risk_ceiling == Risk.WRITE_LOCAL and s.scope_id == "researcher"


def test_empty_effective_tools_raise_instead_of_becoming_allow_all():
    with pytest.raises(EmptyToolsError):
        role(tools=["host_shell"]).to_scope(PARENT, Risk.READ)
    with pytest.raises(EmptyToolsError):
        role(tools=[]).to_scope(PARENT, Risk.READ)


def test_signature_ignores_case_order_and_spacing_but_not_tools():
    a = role(title="Market  Analyst", tools=["b", "a"])
    b = role(title="market analyst", tools=["a", "b"])
    assert a.signature == b.signature
    assert a.signature != role(title="market analyst", tools=["a"]).signature


def test_role_round_trip_and_defaults():
    r = RoleSpec.from_dict({"role_id": "x", "tier": "bad", "origin": "weird"})
    assert r.tier == "H1" and r.origin == "library"
    assert RoleSpec.from_dict(r.to_dict()) == r
    with pytest.raises(SpecError):
        RoleSpec.from_dict({"title": "no id"})


def test_team_round_trip_and_shape_check():
    t = TeamSpec("t1", "Brainstorm", "fanout_join", [role(), role(role_id="judge")], {"join": "judge"}, Caps(max_agents=4), "playbook:brainstorm",
                 [SkillDraft("s", "d", "body", ["web_search"])])
    back = TeamSpec.from_dict(t.to_dict())
    assert back == t and back.role("judge").role_id == "judge" and back.caps.max_agents == 4
    with pytest.raises(SpecError):
        TeamSpec.from_dict({"team_id": "t", "shape": "swarm"})


def test_caps_clamp_can_only_tighten():
    hard = Caps()
    c = hard.clamp(Caps(max_agents=20, revisions=1, max_cost_usd=99.0))
    assert c.max_agents == 8 and c.revisions == 1 and c.max_cost_usd == 3.0
