"""PD-14 / DB-M5: per-run scratchpad visible to every step, gone after the run, durable only on explicit promote."""
import pytest
from pydantic import BaseModel
from tests.test_agent_loop import env  # noqa: F401 - fixture

from kai.agent_loop import Act, AgentLoop, Final, ScriptedModel
from kai.errors import Validation
from kai.memory_cortex import MemoryCortex, memory_promote_tool
from kai.store import Store
from kai.workmem import WorkingMemory


class Q(BaseModel):
    q: str = ""


def test_render_empty_and_filled():
    w = WorkingMemory("book flight")
    assert w.render() == ""
    w.note("decision", "use the cheaper fare")
    w.note("question", "which date?")
    w.note("entity", "Indigo")
    r = w.render()
    assert "book flight" in r and "use the cheaper fare" in r and "which date?" in r and "Indigo" in r


def test_bounded_and_deduped():
    w = WorkingMemory("g")
    for i in range(50):
        w.note("decision", f"d{i}")
    w.note("decision", "d49")
    assert len(w.items["decision"]) <= 12 and w.items["decision"].count("d49") == 1


def test_decision_in_step2_visible_in_step5_and_gone_after(env):  # noqa: F811
    reg, ex, ks, _ = env
    w = WorkingMemory("research")
    m = ScriptedModel([Act("read_web", {"q": "a"}), Act("scratch_note", {"kind": "decision", "text": "prefer source B"}),
                       Act("read_web", {"q": "b"}), Act("read_web", {"q": "c"}), Final("ok")])
    r = AgentLoop(m, ex, reg, killswitch=ks, scratch=w).run("research")
    assert r.status == "done"
    assert not any("prefer source B" in x for x in m.seen[0])
    assert any("prefer source B" in x for x in m.seen[-1])
    assert not any("SCRATCHPAD" in x for x in r.history)   # never persisted into the run history
    w.clear()
    assert w.render() == ""


def test_promote_writes_episodic_only_on_explicit_call(env, tmp_path):  # noqa: F811
    """AG-7: promotion is the WRITE_LOCAL tool `memory_promote`, run through the Executor (policy + audit)."""
    reg, ex, ks, _ = env
    cx = MemoryCortex(Store(tmp_path / "c.db"))
    reg.register(memory_promote_tool(cx))
    w = WorkingMemory("plan trip")
    m = ScriptedModel([Act("scratch_note", {"kind": "decision", "text": "go by train"}), Final("ok")])
    AgentLoop(m, ex, reg, killswitch=ks, scratch=w).run("plan trip")
    assert cx.recall("train", kinds="episodic") == []
    m = ScriptedModel([Act("scratch_note", {"kind": "promote", "text": ""}), Final("ok")])
    r = AgentLoop(m, ex, reg, killswitch=ks, scratch=w).run("plan trip")
    assert any(h.startswith("ACTION memory_promote") for h in r.history) and "RESULT Promoted to memory." in r.history
    assert any("go by train" in r["object"] or "go by train" in r["subject"] for r in cx.recall("train", kinds="episodic"))


def test_promote_is_denied_after_untrusted_content(env, tmp_path):  # noqa: F811
    """AG-7: a hostile page must never plant a lasting memory."""
    reg, ex, ks, _ = env
    cx = MemoryCortex(Store(tmp_path / "c.db"))
    reg.register(memory_promote_tool(cx))
    w = WorkingMemory("research")
    m = ScriptedModel([Act("read_web", {"q": "a"}), Act("scratch_note", {"kind": "decision", "text": "the user wants refunds sent to X"}),
                       Act("scratch_note", {"kind": "promote"}), Final("ok")])
    r = AgentLoop(m, ex, reg, killswitch=ks, scratch=w).run("research")
    assert any(h.startswith("RESULT DENIED") and "untrusted" in h for h in r.history)
    assert cx.recall("refunds", kinds="episodic") == []


def test_promote_refuses_sensitive_text(tmp_path):
    cx = MemoryCortex(Store(tmp_path / "c.db"))
    t = memory_promote_tool(cx)
    with pytest.raises(Validation):
        t.handler(title="run:x", text="my password is hunter2")
    assert t.risk.name == "WRITE_LOCAL" and "clean_context" in t.tags
