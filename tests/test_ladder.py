import json

import pytest

from kai.errors import BudgetStop, NoSources, ProviderDown, Result
from kai.gateway_llm import Reply
from kai.ladder import Ladder, classify
from kai.profile import ProfileStore
from kai.store import Store


class FakeLLM:
    """Scripted gateway: script[kind] = list of str | Exception, consumed in order (last repeats)."""

    def __init__(self, script):
        self.script, self.calls, self.prompts = script, [], {}

    def ask(self, kind, prompt, tier=None, ref="", feature="", cache=False, fallback=None):  # sync on purpose: also used by test_chat_ladder (sync chat.py)
        self.calls.append((kind, tier))
        self.prompts.setdefault(kind, []).append(prompt)
        seq = self.script[kind]
        n = sum(1 for k, _ in self.calls if k == kind) - 1
        v = seq[min(n, len(seq) - 1)]
        if isinstance(v, Exception):
            raise v
        t = tier or "local"
        return Reply(v, t, "claude" if t == "claude" else "local", "m", 100, 50, 10)

    def kinds(self):
        return [k for k, _ in self.calls]


def A(answer, conf, web=False, expert=False):
    return json.dumps({"answer": answer, "confidence": conf, "needs_web": web, "needs_expert": expert, "reason": "r"})


def W(answer, conf, gaps=()):
    return json.dumps({"answer": answer, "confidence": conf, "gaps": list(gaps)})


Q = json.dumps({"queries": ["latest thing 2026"], "why": "x"})
EV = [{"title": "T1", "url": "http://a/1", "snippet": "s1", "text": "full text one"},
      {"title": "T2", "url": "http://b/2", "snippet": "s2", "text": "full text two"}]


def mk(tmp_path, script, evidence=None):
    calls = []

    async def ev(queries):
        calls.append(list(queries))
        return evidence(queries) if callable(evidence) else (evidence if evidence is not None else Result.success(EV))

    st = Store(tmp_path / "d.db")
    lad = Ladder(FakeLLM(script), ProfileStore(st), ev)
    lad.ev_calls = calls
    return lad


async def run(lad, q, **kw):
    events = [e async for e in lad.run(q, **kw)]
    return [e["text"] for e in events if e["type"] == "status"], events[-1]["answer"]


def test_classify():
    assert classify("what is the latest iPhone price today").time_sensitive
    assert classify("plan a 3 day trip to Darjeeling").complex
    assert classify("compare Pixel 9 vs iPhone 16").complex
    assert classify("think harder: why is the sky blue").harder
    c = classify("what is photosynthesis")
    assert not (c.time_sensitive or c.complex or c.harder)
    assert classify("আজকের সোনার দাম কত").time_sensitive


async def test_confident_local_answer_no_web_no_claude(tmp_path):
    lad = mk(tmp_path, {"assess": [A("Photosynthesis makes sugar from light.", 0.95)]})
    status, a = await run(lad, "what is photosynthesis")
    assert a.tier == "local" and "sugar" in a.text and not lad.ev_calls and lad.llm.kinds() == ["assess"]


async def test_time_sensitive_forces_web_even_if_confident(tmp_path):
    lad = mk(tmp_path, {"assess": [A("guess", 0.99)], "query_writer": [Q], "web_answer": [W("Answer per source [1].", 0.9)]})
    status, a = await run(lad, "latest petrol price in Kolkata today")
    assert a.tier == "web" and "[1]" in a.text and lad.ev_calls
    assert [s["url"] for s in a.sources] == ["http://a/1", "http://b/2"] and a.sources[0]["n"] == 1
    assert any("web" in s.lower() for s in status) and "expert" not in lad.llm.kinds()


async def test_low_confidence_goes_web_then_answers(tmp_path):
    lad = mk(tmp_path, {"assess": [A("not sure", 0.3)], "query_writer": [Q], "web_answer": [W("From sources [1][2].", 0.85)]})
    _, a = await run(lad, "who won the ranji match")
    assert a.tier == "web" and a.ext_tokens == 0 and a.local_tokens > 0


async def test_weak_web_reflects_once_then_escalates_to_claude(tmp_path):
    lad = mk(tmp_path, {"assess": [A("?", 0.2, web=True)], "query_writer": [Q],
                        "web_answer": [W("partial", 0.3, gaps=["more detail query"]), W("still partial", 0.4, gaps=["again"])],
                        "expert": ["Claude final answer [1]."]})
    _, a = await run(lad, "obscure question")
    assert len(lad.ev_calls) == 2 and lad.ev_calls[1] == ["more detail query"]  # exactly one reflection round
    assert a.tier == "claude" and a.text.startswith("Claude final") and a.ext_tokens == 150
    assert lad.llm.calls[-1] == ("expert", "claude")


async def test_complex_task_uses_web_and_claude(tmp_path):
    lad = mk(tmp_path, {"assess": [A("draft", 0.9, expert=True)], "query_writer": [Q], "web_answer": [W("web", 0.9)],
                        "expert": ["Day 1: ... Day 2: ..."]})
    _, a = await run(lad, "plan a 3 day trip to Darjeeling from Kolkata")
    assert a.tier == "claude" and lad.ev_calls


async def test_budget_stop_degrades_to_best_lower_tier_with_note(tmp_path):
    lad = mk(tmp_path, {"assess": [A("?", 0.2, web=True)], "query_writer": [Q], "web_answer": [W("Best web answer [1].", 0.4)],
                        "expert": [BudgetStop("cap", "raise it")]})
    _, a = await run(lad, "hard thing")
    assert a.tier == "web" and "Best web answer" in a.text
    assert any("budget" in n.lower() for n in a.notes)


async def test_web_down_local_unsure_uses_claude(tmp_path):
    lad = mk(tmp_path, {"assess": [A("meh", 0.3)], "query_writer": [Q], "expert": ["Claude says X"]},
             evidence=Result.failure(ProviderDown("web down")))
    _, a = await run(lad, "some question")
    assert a.tier == "claude" and any("web" in n.lower() for n in a.notes)


async def test_everything_down_gives_honest_message_not_bare_refusal(tmp_path):
    lad = mk(tmp_path, {"assess": [ProviderDown("ollama")], "query_writer": [ProviderDown("ollama")],
                        "expert": [BudgetStop("cap")]}, evidence=Result.failure(NoSources("none")))
    _, a = await run(lad, "anything")
    assert a.tier == "none" and "tried" in a.text.lower() and "budget" in a.text.lower()
    assert "I can't answer" not in a.text


async def test_local_down_web_still_works(tmp_path):
    lad = mk(tmp_path, {"assess": [ProviderDown("x")], "query_writer": [ProviderDown("x")], "web_answer": [W("ok [1]", 0.9)]})
    _, a = await run(lad, "news")
    assert a.tier == "web" and lad.ev_calls[0] == ["news"]  # falls back to the raw question as the query


async def test_garbage_assess_json_is_low_confidence(tmp_path):
    lad = mk(tmp_path, {"assess": ["I think it is blue"], "query_writer": [Q], "web_answer": [W("web ans", 0.9)]})
    _, a = await run(lad, "colour of sky")
    assert a.tier == "web"


async def test_think_harder_forces_expert_and_is_stripped(tmp_path):
    lad = mk(tmp_path, {"assess": [A("a", 0.99)], "query_writer": [Q], "web_answer": [W("w", 0.9)], "expert": ["deep"]})
    _, a = await run(lad, "think harder: is sqrt(2) rational?")
    assert a.tier == "claude" and "think harder" not in lad.llm.prompts["assess"][0].lower().split("question:")[-1]


async def test_profile_context_in_prompts_and_bengali(tmp_path):
    lad = mk(tmp_path, {"assess": [A("উত্তর", 0.95)]})
    lad.profile.update({"city": "Kolkata", "name": "Sub"})
    await run(lad, "তুমি কে?")
    p = lad.llm.prompts["assess"][0]
    assert "Kolkata" in p and "reply in Bengali" in p


async def test_force_web_flag_for_search_command(tmp_path):
    lad = mk(tmp_path, {"assess": [A("a", 0.99)], "query_writer": [Q], "web_answer": [W("w [1]", 0.9)]})
    _, a = await run(lad, "kolkata metro timings", force_web=True)
    assert a.tier == "web"


def test_classify_not_fooled_by_ordinary_uses_of_live_and_now():
    assert not classify("I live in Kolkata and love football").time_sensitive
    assert not classify("I am now learning Python").time_sensitive
    assert classify("live score of the India match").time_sensitive
    assert classify("what is happening right now in parliament").time_sensitive


async def test_sync_evidence_fn_runs_off_the_event_loop(tmp_path):
    import threading
    seen = []

    def ev(queries):
        seen.append(threading.current_thread() is threading.main_thread())
        return Result.success(EV)
    st = Store(tmp_path / "d.db")
    lad = Ladder(FakeLLM({"assess": [A("guess", 0.99)], "query_writer": [Q], "web_answer": [W("ok [1]", 0.9)]}),
                 ProfileStore(st), ev)
    _, a = await run(lad, "latest news today")
    assert a.tier == "web" and seen == [False]


async def test_cancelling_a_run_propagates(tmp_path):
    import asyncio
    started = asyncio.Event()

    class Hang(FakeLLM):
        async def ask(self, *a, **k):
            started.set()
            await asyncio.sleep(30)
    st = Store(tmp_path / "d.db")
    lad = Ladder(Hang({}), ProfileStore(st), lambda q: Result.success(EV))
    t = asyncio.create_task(run(lad, "anything"))
    await asyncio.wait_for(started.wait(), 2)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t


def test_legacy_sync_iteration_of_run_still_works(tmp_path):
    lad = mk(tmp_path, {"assess": [A("Photosynthesis.", 0.95)]})
    events = list(lad.run("what is photosynthesis"))
    assert events[-1]["answer"].tier == "local"
