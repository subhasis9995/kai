"""PSK-10: skill authoring and review are Claude-only. Never local, never Gemini, never remapped: if Claude cannot do it, the call
fails honestly and nothing else answers in its place."""
import pytest
from tests.test_gateway_llm import Claude, Gemini, Local, mk

from kai.errors import ProviderDown

KINDS = ("skill_author", "skill_review")


@pytest.mark.parametrize("kind", KINDS)
async def test_goes_to_claude_by_default_and_is_ledgered_with_ref(tmp_path, kind):
    loc, cl = Local(), Claude('{"ok": 1}')
    g, st, lg, au, b = mk(tmp_path, local=loc, claude=cl)
    r = await g.ask(kind, "draft a skill", ref="skill:standup")
    assert r.tier == "claude" and r.text == '{"ok": 1}'
    assert loc.calls == 0 and cl.calls == 1
    assert lg.summary()["today"]["external_tokens"] == 140
    assert au.query(action="llm.call")[0]["meta"]["tier"] == "claude"


@pytest.mark.parametrize("kind", KINDS)
async def test_claude_only_mode_still_uses_claude(tmp_path, kind):
    g, *_ = mk(tmp_path)
    g.mode_fn = lambda: "claude_only"
    assert (await g.ask(kind, "x")).tier == "claude"


@pytest.mark.parametrize("kind", KINDS)
async def test_local_only_mode_refuses_instead_of_using_the_local_model(tmp_path, kind):
    loc, cl = Local(), Claude()
    g, *_ = mk(tmp_path, local=loc, claude=cl)
    g.mode_fn = lambda: "local_only"
    with pytest.raises(ProviderDown) as e:
        await g.ask(kind, "x")
    assert "Claude" in str(e.value)
    assert loc.calls == 0 and cl.calls == 0


@pytest.mark.parametrize("kind", KINDS)
async def test_claude_failure_does_not_fall_back_to_gemini_or_local(tmp_path, kind):
    loc, cl, gem = Local(), Claude(fail=True), Gemini()
    g, *_ = mk(tmp_path, local=loc, claude=cl, gemini=gem)
    with pytest.raises(Exception):  # noqa: B017, PT011 - any typed provider error; the point is who did NOT answer
        await g.ask(kind, "x")
    assert gem.calls == 0 and loc.calls == 0


async def test_other_heavy_kinds_keep_their_gemini_failover(tmp_path):
    """The strict rule is only for skill kinds: `plan` still fails over to Gemini (H1 -> H2, ADR-008)."""
    g, *_ = mk(tmp_path, claude=Claude(fail=True), gemini=Gemini())
    assert (await g.ask("plan", "x")).tier == "gemini"


async def test_strict_tier_flag_works_for_any_kind(tmp_path):
    loc, cl = Local(), Claude()
    g, *_ = mk(tmp_path, local=loc, claude=cl)
    g.mode_fn = lambda: "local_only"
    with pytest.raises(ProviderDown):
        await g.ask("plan", "x", strict_tier=True)
    assert loc.calls == 0


@pytest.mark.parametrize("kind", KINDS)
def test_each_kind_has_its_own_system_prompt(kind):
    from kai import prompts
    from kai.claude_llm import HEAVY_KINDS, ClaudeLLM
    assert kind in HEAVY_KINDS
    assert "JSON" in prompts.load("claude." + kind)
    assert "JSON" in ClaudeLLM(cfg=None)._system(kind)
