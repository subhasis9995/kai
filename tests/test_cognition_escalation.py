"""PC-12 (spec C-B4): three-tier escalation inside Cognition. `TieredModel` generalises
`browser.agent.EscalatingModel`'s L->H1 dual-trigger ladder rule (bad JSON / consecutive
"RESULT ERROR" lines) to a third tier (H1->H2, ProviderDown/BudgetStop only) - pinned directly on a
GatewayLLM-shaped `llm.ask(kind, prompt, tier=...)` rather than wrapping two pre-built ActionModel
objects. `browser.agent.EscalatingModel` itself is untouched; see its own tests in
tests/test_browser_tools.py."""
import json

import pytest
from pydantic import BaseModel

from kai.agent_loop import Final
from kai.audit import Audit
from kai.cognition import Cognition, TieredModel
from kai.errors import BadOutput, BudgetStop, ProviderDown
from kai.executor import Executor
from kai.gateway_llm import GatewayLLM, Reply
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import Risk, Tool, ToolRegistry
from kai.usage import Budgets, Ledger


def _reply(text, tier):
    return Reply(text=text, tier=tier, provider=tier, model=tier, in_tokens=1, out_tokens=1, ms=1)


class FakeLLM:
    """Records every (kind, prompt, tier) it is asked for. `script[tier]` is a list of replies
    (str) / exceptions (instances), consumed in order; once exhausted the last item repeats
    indefinitely so an "always fails"/"always succeeds" tier only needs one entry."""

    def __init__(self, script):
        self.script = {t: list(v) for t, v in script.items()}
        self._idx = {t: 0 for t in self.script}
        self.calls: list[tuple[str, str, str]] = []

    async def ask(self, kind, prompt, *, tier=None, **_kw):
        self.calls.append((kind, prompt, tier))
        items = self.script[tier]
        i = min(self._idx[tier], len(items) - 1)
        self._idx[tier] += 1
        item = items[i]
        if isinstance(item, BaseException):
            raise item
        return _reply(item, tier)


FINAL_OK = json.dumps({"final": "ok"})


# --------------------------------------------------------------------- TieredModel unit tests
async def test_bad_output_from_local_escalates_to_claude_immediately():
    """A single caught BadOutput from tier L already represents two raw bad replies
    (LLMActionModel's own internal repair-retry) so TieredModel escalates on it unconditionally -
    exactly mirroring browser.agent.EscalatingModel's own except-branch."""
    llm = FakeLLM({"local": ["not json"], "claude": [json.dumps({"final": "claude answer"})]})
    escalations = []
    model = TieredModel(llm, on_escalate=escalations.append)
    out = await model.next("goal", [], [])
    assert isinstance(out, Final) and out.text == "claude answer"
    assert escalations == ["claude"]
    tiers = [t for _, _, t in llm.calls]
    assert tiers.count("local") == 2  # LLMActionModel's two internal attempts, both bad
    assert tiers[-1] == "claude"


async def test_two_consecutive_result_error_lines_escalate_local_to_claude():
    llm = FakeLLM({"claude": [FINAL_OK]})
    escalations = []
    model = TieredModel(llm, on_escalate=escalations.append)
    history = ["ACTION x {}", "RESULT ERROR: boom", "RESULT ERROR: boom again"]
    out = await model.next("goal", history, [])
    assert isinstance(out, Final) and out.text == "ok"
    assert escalations == ["claude"]
    assert llm.calls and llm.calls[0][2] == "claude"  # local was never even tried


async def test_single_result_error_does_not_escalate():
    llm = FakeLLM({"local": [FINAL_OK]})
    model = TieredModel(llm)
    history = ["ACTION x {}", "RESULT ERROR: boom"]
    out = await model.next("goal", history, [])
    assert isinstance(out, Final) and model._level == 0
    assert llm.calls[0][2] == "local"


async def test_h1_escalates_to_h2_on_provider_down():
    history = ["RESULT ERROR: a", "RESULT ERROR: b"]  # drives L->H1 first, per the spec's own trigger
    llm = FakeLLM({"claude": [ProviderDown("claude is down")], "gemini": [json.dumps({"final": "gemini answer"})]})
    escalations = []
    model = TieredModel(llm, on_escalate=escalations.append)
    out = await model.next("goal", history, [])
    assert isinstance(out, Final) and out.text == "gemini answer"
    assert escalations == ["claude", "gemini"]
    assert [t for _, _, t in llm.calls] == ["claude", "gemini"]


async def test_h1_escalates_to_h2_on_budget_stop():
    history = ["RESULT ERROR: a", "RESULT ERROR: b"]
    llm = FakeLLM({"claude": [BudgetStop("cap reached")], "gemini": [json.dumps({"final": "gemini answer"})]})
    escalations = []
    model = TieredModel(llm, on_escalate=escalations.append)
    out = await model.next("goal", history, [])
    assert isinstance(out, Final) and out.text == "gemini answer"
    assert escalations == ["claude", "gemini"]


async def test_h1_bad_output_does_not_escalate_to_h2():
    """Only ProviderDown/BudgetStop fall through from H1; a claude BadOutput just fails."""
    history = ["RESULT ERROR: a", "RESULT ERROR: b"]
    llm = FakeLLM({"claude": ["not json"]})
    escalations = []
    model = TieredModel(llm, on_escalate=escalations.append)
    with pytest.raises(BadOutput):
        await model.next("goal", history, [])
    assert escalations == ["claude"]  # reached H1, never H2
    assert all(t != "gemini" for _, _, t in llm.calls)


async def test_escalation_is_a_one_way_latch():
    llm = FakeLLM({"local": ["not json"], "claude": [FINAL_OK]})
    model = TieredModel(llm)
    await model.next("goal", [], [])
    assert model._level == 1
    # a later call succeeds at claude straight away; local is never retried after escalating
    calls_before = len(llm.calls)
    await model.next("goal", [], [])
    assert all(t == "claude" for _, _, t in llm.calls[calls_before:])


# --------------------------------------------------------------------- ledger recording "for free"
async def test_escalated_call_tier_is_recorded_in_the_usage_ledger(tmp_path):
    """Once TieredModel pins tier= on every call, GatewayLLM's own unconditional ledger.record(...)
    in _call/_done captures it - no ledger-side change needed for PC-12."""
    st = Store(tmp_path / "d.db")
    ledger, audit = Ledger(st), Audit(st)
    budgets = Budgets(st, ledger)

    class LocalBackend:
        async def __call__(self, kind, prompt):
            return "not json"

    class ClaudeBackend:
        last_tokens, last_usage = 0, {}

        async def __call__(self, kind, prompt):
            self.last_usage = {"in": 10, "out": 5, "cost": 0.001, "estimated": False}
            return FINAL_OK

    gw = GatewayLLM(LocalBackend(), ClaudeBackend(), audit, ledger, budgets)
    model = TieredModel(gw)
    out = await model.next("goal", [], [])
    assert isinstance(out, Final) and out.text == "ok"
    rows = st.conn.execute("select provider, model, external, cost_usd from usage order by id").fetchall()
    providers = [r["provider"] for r in rows]
    assert "local" in providers and "claude" in providers
    claude_row = next(r for r in rows if r["provider"] == "claude")
    assert claude_row["external"] == 1 and claude_row["cost_usd"] == pytest.approx(0.001)


# --------------------------------------------------------------------- wired into Cognition
class Q(BaseModel):
    q: str = ""


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    reg = ToolRegistry()
    reg.register(Tool("read_web", "read", Q, Risk.READ, lambda q: f"results for {q}"))
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st))
    return reg, ex


async def test_cognition_default_model_factory_uses_tiered_model_when_llm_has_ask(env):
    """Cognition's own default (no model_factory given): a GatewayLLM-shaped llm (has `.ask`) is
    wrapped in TieredModel, so a bad local reply escalates to claude instead of ending the run."""
    reg, ex = env
    llm = FakeLLM({"local": ["not json"], "claude": [json.dumps({"final": "claude saved it"})]})
    cog = Cognition(reg, ex, llm=llm, loop_kind="agent_step", loop_prompt="agent_chat_step")
    r = await cog.run("do something")
    assert r.status == "done" and r.final == "claude saved it"
    assert r.meta == {"escalated": ["claude"]}


async def test_cognition_default_model_factory_falls_back_to_plain_action_model_without_ask(env):
    """A plain callable llm (no `.ask`) - as used throughout the rest of the test suite - keeps the
    old single-tier behaviour: a bad reply ends the run as an error, it does not escalate."""
    reg, ex = env

    async def llm(kind, prompt):
        return "not json"

    cog = Cognition(reg, ex, llm=llm, loop_kind="agent_step", loop_prompt="agent_chat_step")
    r = await cog.run("do something")
    assert r.status == "error"


async def test_stream_loop_emits_escalated_event_with_the_target_tier(env):
    reg, ex = env
    llm = FakeLLM({"local": ["not json"], "claude": [json.dumps({"tool": "read_web", "args": {"q": "hn"}})],
                  })
    # after escalating, claude first makes a tool call, then finishes - both routed through "claude"
    llm.script["claude"].append(json.dumps({"final": "done via claude"}))
    cog = Cognition(reg, ex, llm=llm, loop_kind="agent_step", loop_prompt="agent_chat_step")
    events = [ev async for ev in cog.stream("summarize hn")]
    esc = next(ev for ev in events if ev["type"] == "escalated")
    assert esc == {"type": "escalated", "to": "claude"}
    assert events.index(esc) < next(i for i, ev in enumerate(events) if ev["type"] == "tool_call")
    assert events[-1]["type"] == "final" and events[-1]["text"] == "done via claude"


async def test_run_loop_non_streaming_surfaces_escalated_tiers_in_meta(env):
    reg, ex = env
    llm = FakeLLM({"local": ["not json"], "claude": [FINAL_OK]})
    cog = Cognition(reg, ex, llm=llm, loop_kind="agent_step", loop_prompt="agent_chat_step")
    r = await cog.run("goal")
    assert r.status == "done" and r.meta == {"escalated": ["claude"]}


async def test_run_loop_escalated_meta_is_merged_with_critic_meta(env):
    reg, ex = env

    class FakeCritic:
        def evaluate(self, query, draft_text="", evidence=None, draft=None):
            from kai.metacognition import CriticVerdict
            return CriticVerdict(approved=True, uncertainty=0.1, critique="fine", hallucination_detected=False,
                                 refined_text=draft_text)

    llm = FakeLLM({"local": ["not json"], "claude": [FINAL_OK]})
    cog = Cognition(reg, ex, llm=llm, critic=FakeCritic(), loop_kind="agent_step", loop_prompt="agent_chat_step")
    r = await cog.run("goal")
    assert r.meta["escalated"] == ["claude"]
    assert r.meta["approved"] is True


@pytest.mark.asyncio
async def test_local_tier_prompt_fits_the_small_window_claude_tier_does_not_need_to():
    """PT-11a: the local model has an 8192-token window; a fetched page plus history overflowed it (PROVIDER_DOWN)."""
    from kai.llm import LOCAL_PROMPT_CHARS
    llm = FakeLLM({"local": ['{"final": "ok"}']})
    m = TieredModel(llm, kind="chat_step", prompt="agent_chat_step")
    hist = ["user: " + "earlier " * 2000, "ACTION fetch_web_page {}", "RESULT 1 USD = 83.2 INR " + "page " * 6000]
    await m.next("usd to inr rate", hist, [])
    prompt = llm.calls[0][1]
    assert len(prompt) <= LOCAL_PROMPT_CHARS and "1 USD = 83.2 INR" in prompt
    assert m._models["claude"].max_prompt_chars is None


async def test_stream_loop_with_start_level_starts_at_claude_tier_directly(env):
    reg, ex = env
    llm = FakeLLM({"local": [], "claude": [FINAL_OK]})
    cog = Cognition(reg, ex, llm=llm, loop_kind="agent_step", loop_prompt="agent_chat_step")
    events = [ev async for ev in cog.stream("goal", start_level=1)]
    assert any(ev.get("type") == "escalated" and ev.get("to") == "claude" for ev in events)
    assert events[-1]["type"] == "final" and events[-1]["text"] == "ok"
    assert not any(c[2] == "local" for c in llm.calls)
    assert all(c[2] == "claude" for c in llm.calls)

