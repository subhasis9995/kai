"""The global 'where models run' switch (runtime_mode.py): every call follows it, no feature picks its own engine."""
import pytest

from kai.errors import ProviderDown
from kai.runtime_mode import DEFAULT, MODES, effective_view_mode, get_mode, remap_tier, set_mode
from kai.store import Store

from test_gateway_llm import Claude, Gemini, Local, mk


def test_default_and_validation(tmp_path):
    st = Store(tmp_path / "d.db")
    assert get_mode(st) == DEFAULT == "hybrid"
    set_mode(st, "claude_only")
    assert get_mode(st) == "claude_only"
    with pytest.raises(ValueError):
        set_mode(st, "cloud")
    st.set_setting("runtime.mode", "garbage")
    assert get_mode(st) == "hybrid"            # a corrupt value never breaks a call


def test_remap_table():
    assert remap_tier("claude_only", "local") == "claude"
    assert remap_tier("claude_only", "gemini", gemini_ready=True) == "gemini"      # images/vision stay on their own modality
    assert remap_tier("claude_only", "gemini", gemini_ready=False) == "claude"
    assert remap_tier("local_only", "claude") == "local"
    assert remap_tier("hybrid", "local") == "local" and remap_tier("hybrid", "claude") == "claude"
    assert set(MODES) == {"hybrid", "claude_only", "local_only"}


async def test_claude_only_never_touches_local(tmp_path):
    loc, cl = Local(), Claude()
    g, *_ = mk(tmp_path, local=loc, claude=cl)
    g.mode_fn = lambda: "claude_only"
    r = await g.ask("chat", "hi")                      # a normal light call that would be local in hybrid
    assert r.tier == "claude" and r.text == "claude-answer" and loc.calls == 0
    r = await g.ask("route", "x", tier="local")        # an explicit local pin (study, loops) is honoured as Claude too
    assert r.tier == "claude" and loc.calls == 0


async def test_claude_only_stream_is_one_claude_piece(tmp_path):
    loc, cl = Local(), Claude()
    g, *_ = mk(tmp_path, local=loc, claude=cl)
    g.mode_fn = lambda: "claude_only"
    parts = [p async for p in g.stream("chat", "hi")]
    assert parts == ["claude-answer"] and loc.calls == 0


async def test_claude_only_refuses_native_tools_honestly(tmp_path):
    g, *_ = mk(tmp_path)
    g.mode_fn = lambda: "claude_only"
    with pytest.raises(ProviderDown):
        await g.ask_tools("agent_step", [], [])
    from kai.agent_native import native_supported
    assert await native_supported(g) is False


async def test_local_only_never_spends(tmp_path):
    loc, cl = Local(), Claude()
    g, *_ = mk(tmp_path, local=loc, claude=cl)
    g.mode_fn = lambda: "local_only"
    r = await g.ask("plan", "heavy")                   # heavy kinds are Claude in hybrid
    assert r.tier == "local" and cl.calls == 0


async def test_hybrid_unchanged_and_vision_stays_gemini(tmp_path):
    cl, gm = Claude(), Gemini()
    g, *_ = mk(tmp_path, claude=cl, gemini=gm)
    assert (await g.ask("chat", "x")).tier == "local"
    assert (await g.ask("plan", "x")).tier == "claude"
    g.mode_fn = lambda: "claude_only"
    assert (await g.ask("vision", "x")).tier == "gemini"


def test_answer_layout_is_automatic_and_free_when_claude_is_the_only_model(tmp_path):
    st = Store(tmp_path / "v.db")
    assert effective_view_mode(st, "smart") == "smart"            # default: local model may relayout in the background
    set_mode(st, "claude_only")
    assert effective_view_mode(st, "smart") == "rules"            # no hidden Claude spend
    assert effective_view_mode(st, "off") == "off"
    assert effective_view_mode(object(), "smart") == "smart"      # a store without settings never breaks a reply
