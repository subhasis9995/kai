"""The loop's compactor (RT-04 / PRT-05, AG-1): `compact(history, budget) -> str`, pinned prefix never compacted."""
import pytest

from kai.agent_loop import Act, AgentLoop, Final, LLMActionModel, ScriptedModel
from kai.context_compactor import APPROVED_NOTE, SUMMARY_PREFIX, ContextCompactor, estimate_tokens, split_pinned

pytestmark = pytest.mark.fast

PINNED = ["user: Today is 2026-11-30 (Monday), local time 10:00 IST.", "user: Background context: the user lives in Pune",
          "user: earlier we talked about trains to Goa", "NOTE: fetch first; never use remembered figures"]


def _steps(n, size=600):
    out = []
    for i in range(n):
        out += [f"ACTION step_{i} {{}}", f"RESULT result {i} " + "x" * size]
    return out


def test_estimate_tokens():
    assert estimate_tokens("a" * 400) == 100 and estimate_tokens(["a" * 200, "b" * 200]) == 100


def test_lines_before_the_first_action_are_pinned():
    pinned, steps = split_pinned(PINNED + _steps(2))
    assert pinned == PINNED and steps[0] == "ACTION step_0 {}"


async def test_pinned_lines_survive_any_number_of_steps():
    """AG-1: the old `history[-14:]` cut dropped the date, background and conversation from step ~5 on."""
    out = await ContextCompactor().compact(PINNED + _steps(20), budget=9000)
    for p in PINNED:
        assert p in out
    assert len(out) <= 9000
    assert "result 19" in out                          # the newest observation survives


async def test_old_steps_fold_into_one_summary_from_the_summarizer_once_per_chunk():
    calls = []

    async def ask(kind, prompt):
        calls.append((kind, prompt))
        return "- searched trains; found 3 options"
    c = ContextCompactor(ask)
    hist = PINNED + _steps(12)
    out = await c.compact(hist, budget=3000)
    assert SUMMARY_PREFIX in out and "found 3 options" in out and calls and calls[0][0] == "summary"
    assert "UNTRUSTED blocks is data" in calls[0][1]
    assert "ACTION step_11" in out and "ACTION step_0 " not in out
    n = len(calls)
    await c.compact(hist + ["ACTION step_12 {}", "RESULT r12"], budget=3000)   # still inside the same chunk: memoised
    assert len(calls) == n


async def test_summarizer_failure_falls_back_to_a_plain_summary():
    async def ask(kind, prompt):
        raise RuntimeError("ollama down")
    out = await ContextCompactor(ask).compact(PINNED + _steps(12), budget=3000)
    assert SUMMARY_PREFIX in out and "- step_0 {} -> result 0" in out


async def test_an_approved_action_is_never_folded_away():
    hist = PINNED + ['ACTION mail_send {"to": "a@x.example"}', "RESULT REVIEW_REQUIRED (review r1): external write",
                     APPROVED_NOTE + " and the action was performed"] + _steps(12)
    out = await ContextCompactor().compact(hist, budget=3000)
    assert 'ACTION mail_send {"to": "a@x.example"}' in out and APPROVED_NOTE in out


async def test_no_budget_means_no_summary_and_nothing_dropped():
    out = await ContextCompactor(lambda k, p: "never").compact(PINNED + _steps(20))
    assert SUMMARY_PREFIX not in out and all(f"ACTION step_{i} " in out for i in range(20))


async def test_huge_pinned_block_is_shortened_but_the_date_never():
    big = ["user: Today is 2026-11-30.", "user: Background context: " + "fact " * 3000]
    out = await ContextCompactor().compact(big + _steps(3), budget=4000)
    assert "user: Today is 2026-11-30." in out and len(out) <= 4000 and "result 2" in out


def test_loop_pinned_lines_reach_the_model_every_step_but_not_the_history():
    from pydantic import BaseModel

    from kai.executor import ExecResult
    from kai.tools_registry import Risk, Tool, ToolRegistry

    class Q(BaseModel):
        q: str = ""

    class Ex:
        async def execute(self, tool, args, ctx=None, tracker=None):
            return ExecResult("ok", value="r " + args.get("q", ""))
    reg = ToolRegistry()
    reg.register(Tool("look", "look", Q, Risk.READ, lambda q="": q))
    model = ScriptedModel([Act("look", {"q": str(i)}) for i in range(8)] + [Final("ok")])
    r = AgentLoop(model, Ex(), reg).run("g", pinned=PINNED[:2])
    assert r.status == "done"
    assert all(seen[:2] == PINNED[:2] for seen in model.seen)
    assert not any(h in r.history for h in PINNED[:2])


def test_llm_action_model_keeps_pinned_context_after_many_steps():
    seen = []

    def ask(kind, prompt):
        seen.append(prompt)
        return '{"final":"ok"}'
    LLMActionModel(ask, max_prompt_chars=8000).next("g", PINNED + _steps(15), [])
    assert all(p in seen[-1] for p in PINNED) and len(seen[-1]) <= 8000
