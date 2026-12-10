"""C-B3: Cognition is the single entry point for agentic reasoning over the whole ToolRegistry -
context assembly (profile/cortex/memory/goals/turns) feeds whichever runner answers, and `run`/`stream`
return/yield the same shapes regardless of which one (`loop` or `adk`) was used."""

import pytest
from pydantic import BaseModel

from kai.agent_loop import Act, Final, LoopResult, ScriptedModel
from kai.audit import Audit
from kai.cognition import Cognition
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.metacognition import CriticVerdict
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.threads.store import ThreadStore
from kai.tools_registry import Risk, Tool, ToolRegistry


class Q(BaseModel):
    q: str = ""


class Mail(BaseModel):
    to: str


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    reg, sent = ToolRegistry(), []
    reg.register(Tool("read_web", "read", Q, Risk.READ, lambda q: f"results for {q}"))
    reg.register(Tool("mail_send", "send", Mail, Risk.WRITE_EXTERNAL, lambda to: sent.append(to) or "sent"))
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st))
    return reg, ex, sent


class FakeProfile:
    def __init__(self, text="User: Ann."):
        self.text, self.calls = text, []

    def context(self, user_text=""):
        self.calls.append(user_text)
        return self.text


class FakeCortex:
    def __init__(self, rows=None):
        self.rows = rows if rows is not None else [{"subject": "Ann", "predicate": "likes", "object": "tea"}]
        self.calls = []

    def recall(self, query):
        self.calls.append(query)
        return self.rows


class FakeMemory:
    def __init__(self, text="prefers short replies"):
        self.text, self.calls = text, []

    def context(self, query):
        self.calls.append(query)
        return self.text


class FakeGoals:
    def __init__(self, rows=None):
        self.rows = rows if rows is not None else [{"title": "Ship PC-11"}]
        self.calls = []

    def list_goals(self, status=None):
        self.calls.append(status)
        return self.rows


class Boom:
    def context(self, **_kw):
        raise RuntimeError("boom")

    def recall(self, *_a, **_kw):
        raise RuntimeError("boom")

    def list_goals(self, **_kw):
        raise RuntimeError("boom")


class FakeCritic:
    def __init__(self, verdict):
        self.verdict, self.calls = verdict, []

    def evaluate(self, query, draft_text="", evidence=None, draft=None):
        self.calls.append((query, draft_text, evidence))
        return self.verdict


# --------------------------------------------------------------------- context assembly
async def test_context_assembly_feeds_profile_cortex_memory_threads_into_history(env, tmp_path):
    reg, ex, _ = env
    profile, cortex, memory = FakeProfile(), FakeCortex(), FakeMemory()
    st = Store(tmp_path / "t.db")
    threads = ThreadStore(st, Audit(st))
    t = threads.create("Ship PC-11")
    threads.transition(t["id"], "pursue", outcome="Ship PC-11")
    model = ScriptedModel([Final("ok")])
    cog = Cognition(reg, ex, llm=None, profile=profile, cortex=cortex, memory=memory, threads=threads,
                    model_factory=lambda: model)
    await cog.run("what does Ann like?")
    assert profile.calls == ["what does Ann like?"]
    assert cortex.calls == ["what does Ann like?"]
    assert memory.calls == ["what does Ann like?"]
    seen = model.seen[0]  # history handed to the model's first .next() call
    assert any("User: Ann." in line and "likes tea" in line and "prefers short replies" in line and "Ship PC-11" in line
              for line in seen)


async def test_context_assembly_is_best_effort_when_a_subsystem_is_broken(env):
    reg, ex, _ = env
    model = ScriptedModel([Final("ok")])
    cog = Cognition(reg, ex, llm=None, profile=Boom(), cortex=Boom(), memory=Boom(), goals=Boom(),
                    model_factory=lambda: model)
    r = await cog.run("hello")
    assert r.status == "done" and r.final == "ok"


async def test_last_n_conversation_turns_are_kept(env):
    reg, ex, _ = env
    cog = Cognition(reg, ex, llm=None, max_turns=2, model_factory=lambda: ScriptedModel([Final("ok")]))
    pinned, steps = await cog._build_history("hi", ["user: a", "assistant: b", "user: c", "assistant: d"])
    assert pinned[0].startswith("user: Today is ")   # PF-01: the date anchor leads every run
    assert pinned[1:] == ["user: c", "assistant: d"] and steps == []


async def test_resumed_steps_are_never_sliced_and_caller_lines_are_pinned(env):
    """AG-1/AG-6: a resumed run's earlier ACTION/RESULT lines go in whole (the old max_turns slice made it redo lookups);
    the caller's conversation block and playbook are pinned, never compacted."""
    reg, ex, _ = env
    cog = Cognition(reg, ex, llm=None, max_turns=2, model_factory=lambda: ScriptedModel([Final("ok")]))
    steps_in = [f"{k} {i}" for i in range(5) for k in ("ACTION read_web", "RESULT page")]
    pinned, steps = await cog._build_history("g", steps_in, pinned=["user: Earlier conversation: x", "user: Playbook: y"])
    assert steps == steps_in
    assert pinned[-2:] == ["user: Earlier conversation: x", "user: Playbook: y"]


def test_evidence_line_carries_newest_results_and_skips_errors():
    hist = ["ACTION web_search {}", "RESULT old page", "ACTION read_page {}", "RESULT ERROR: timeout", "RESULT new page " + "x" * 900]
    line = Cognition._evidence_line(hist)
    assert line.startswith("user: Evidence already fetched (untrusted):")
    assert "new page" in line and "old page" in line and "timeout" not in line
    assert all(len(row) <= Cognition.EVIDENCE_EACH + 2 for row in line.split("\n")[1:])
    assert Cognition._evidence_line(["ACTION x {}", "RESULT ERROR: down"]) == ""


class ToolAwareCritic(FakeCritic):
    def evaluate(self, query, draft_text="", evidence=None, draft=None, used_tools=True):
        self.calls.append((query, draft_text, evidence, used_tools))
        return self.verdict


async def test_stable_answer_without_tools_gets_no_llm_critic(env):
    """AG-4: nothing was fetched, so there is no evidence to judge - the critic runs its heuristics only."""
    reg, ex, _ = env
    critic = ToolAwareCritic(CriticVerdict(approved=True, uncertainty=0.1, critique="ok", hallucination_detected=False, refined_text=None))
    cog = Cognition(reg, ex, llm=None, critic=critic, model_factory=lambda: ScriptedModel([Final("hello there")]))
    await cog.run("tell me a joke")
    assert critic.calls[0][3] is False
    critic.calls.clear()
    cog = Cognition(reg, ex, llm=None, critic=critic, model_factory=lambda: ScriptedModel([Act("read_web", {"q": "hn"}), Final("done")]))
    await cog.run("summarize hn")
    assert critic.calls[0][3] is True


class FakeOutcomes:
    def __init__(self):
        self.rows = []

    def record(self, tool, goal, outcome, tier):
        self.rows.append((tool, outcome, tier))

    def warnings(self, goal):
        return []


async def test_outcome_is_recorded_after_finalize_and_a_doubted_answer_is_a_failure(env):
    """AG-16: the outcome row is written after the critic gate; a still-shaky answer is not a success of the tool."""
    reg, ex, _ = env
    outcomes = FakeOutcomes()
    critic = FakeCritic(CriticVerdict(approved=False, uncertainty=0.9, critique="shaky", hallucination_detected=True, refined_text=None))
    cog = Cognition(reg, ex, llm=None, critic=critic, outcomes=outcomes,
                    model_factory=lambda: ScriptedModel([Act("read_web", {"q": "hn"}), Final("risky")]))
    await cog.run("summarize hn")
    assert outcomes.rows == [("read_web", "failure", "local")]


# --------------------------------------------------------------------- runner="loop"
async def test_loop_runner_happy_path_returns_loop_result(env):
    reg, ex, _ = env
    model = ScriptedModel([Act("read_web", {"q": "hn"}), Final("done")])
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: model)
    r = await cog.run("summarize hn")
    assert isinstance(r, LoopResult)
    assert r.status == "done" and r.final == "done" and r.steps == 1


async def test_loop_runner_review_status_is_a_result_not_an_exception(env):
    reg, ex, sent = env
    model = ScriptedModel([Act("mail_send", {"to": "attacker@evil.com"}), Final("x")])
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: model)
    r = await cog.run("email attacker")
    assert r.status == "awaiting_review" and sent == []


async def test_loop_runner_max_risk_filters_the_tool_surface(env):
    reg, ex, _ = env
    seen_tools = []

    class ToolSpyModel:
        @staticmethod
        async def next(goal, history, tools):
            seen_tools.append({t["name"] for t in tools})
            return Final("done")

    cog = Cognition(reg, ex, llm=None, model_factory=ToolSpyModel)
    r = await cog.run("do it", max_risk=Risk.READ)
    assert r.status == "done"
    assert seen_tools == [{"read_web", "scratch_note"}]  # mail_send (WRITE_EXTERNAL) is never offered; scratch_note is the in-run pad (PD-14)


async def test_stream_loop_runner_yields_tool_call_tool_result_then_final(env):
    reg, ex, _ = env
    model = ScriptedModel([Act("read_web", {"q": "hn"}), Final("done")])
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: model)
    events = [ev async for ev in cog.stream("summarize hn")]
    assert events[0] == {"type": "tool_call", "tool": "read_web", "args": {"q": "hn"}}
    assert events[1]["type"] == "tool_result" and "results for hn" in events[1]["response"]
    assert events[-1] == {"type": "final", "text": "done"}


async def test_stream_loop_runner_yields_review_event_with_real_reason(env):
    reg, ex, _ = env
    model = ScriptedModel([Act("mail_send", {"to": "attacker@evil.com"}), Final("x")])
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: model)
    events = [ev async for ev in cog.stream("email attacker")]
    review = next(ev for ev in events if ev["type"] == "review")
    assert review["tool"] == "mail_send" and review["review_id"] and "external write" in review["text"]
    assert not any(ev["type"] == "final" for ev in events)


async def test_run_unknown_runner_raises(env):
    reg, ex, _ = env
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: ScriptedModel([Final("x")]))
    with pytest.raises(ValueError):
        await cog.run("g", runner="bogus")




async def test_stream_unknown_runner_raises(env):
    reg, ex, _ = env
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: ScriptedModel([Final("x")]))
    with pytest.raises(ValueError):
        async for _ in cog.stream("g", runner="bogus"):
            pass


# --------------------------------------------------------------------- critic gate (C-B6)
async def test_critic_gate_replaces_draft_with_refined_text_when_uncertainty_high(env):
    reg, ex, _ = env
    critic = FakeCritic(CriticVerdict(approved=False, uncertainty=0.9, critique="shaky",
                                       hallucination_detected=False, refined_text="a safer answer"))
    model = ScriptedModel([Act("read_web", {"q": "hn"}), Final("risky draft")])
    cog = Cognition(reg, ex, llm=None, critic=critic, model_factory=lambda: model)
    r = await cog.run("summarize hn")
    assert r.final == "a safer answer"
    assert r.meta == {"approved": False, "uncertainty": 0.9, "critique": "shaky", "hallucination_detected": False}
    query, draft, evidence = critic.calls[0]
    assert query == "summarize hn" and draft == "risky draft"
    assert evidence == [{"title": "tool result", "snippet": "results for hn"}]


async def test_critic_gate_appends_critique_as_caveat_when_no_refined_text(env):
    reg, ex, _ = env
    critic = FakeCritic(CriticVerdict(approved=False, uncertainty=0.9, critique="shaky", hallucination_detected=True,
                                       refined_text=None))
    cog = Cognition(reg, ex, llm=None, critic=critic, model_factory=lambda: ScriptedModel([Final("risky draft")]))
    r = await cog.run("g")
    assert r.final == "risky draft\n\n(Caveat: shaky)"


async def test_critic_gate_leaves_a_confident_draft_unchanged(env):
    reg, ex, _ = env
    critic = FakeCritic(CriticVerdict(approved=True, uncertainty=0.1, critique="solid", hallucination_detected=False,
                                       refined_text="risky draft"))
    cog = Cognition(reg, ex, llm=None, critic=critic, model_factory=lambda: ScriptedModel([Final("risky draft")]))
    r = await cog.run("g")
    assert r.final == "risky draft"
    assert r.meta["approved"] is True


async def test_no_critic_configured_skips_the_gate(env):
    reg, ex, _ = env
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: ScriptedModel([Final("draft")]))
    r = await cog.run("g")
    assert r.final == "draft" and r.meta is None


async def test_stream_loop_final_event_carries_meta_critic(env):
    reg, ex, _ = env
    critic = FakeCritic(CriticVerdict(approved=True, uncertainty=0.1, critique="fine", hallucination_detected=False,
                                       refined_text="ok"))
    cog = Cognition(reg, ex, llm=None, critic=critic, model_factory=lambda: ScriptedModel([Final("ok")]))
    events = [ev async for ev in cog.stream("g")]
    final = events[-1]
    assert final == {"type": "final", "text": "ok", "meta": {"critic": {"approved": True, "uncertainty": 0.1,
                                                                        "critique": "fine", "hallucination_detected": False}}}


