"""PF-11/13/20/21/22/31: a live or recent question is never answered from model memory - fetch first, regenerate from
the evidence, never ship critic prose. Replays chat 4de725d0b882 ("todays hdfc stck share price")."""
import pytest
from tests.test_cognition import FakeCritic, Q, env  # noqa: F401

from kai.agent_loop import Act, Final, ScriptedModel
from kai.cognition import Cognition
from kai.metacognition import CriticVerdict
from kai.tools_registry import Risk, Tool

GOAL = "what is todays hdfc stck share price?"
BAD = ("The query asks for the current HDFC Bank share price. As of the current date (2024) ... "
       "The response must be revised to reflect only current, factual, and plausible information.")
PAGE = "[1] HDFC Bank (https://finance.example/hdfcbank) - HDFC Bank share price Rs 1,000.50 NSE"
OK = CriticVerdict(approved=True, uncertainty=0.1, critique="fine", hallucination_detected=False, refined_text=None)
SHAKY = CriticVerdict(approved=False, uncertainty=0.9, critique="live price not in evidence", hallucination_detected=True,
                      refined_text=BAD)


class SeqCritic:
    def __init__(self, *verdicts):
        self.verdicts, self.calls = list(verdicts), []

    def evaluate(self, query, draft_text="", evidence=None, draft=None):
        self.calls.append(draft_text)
        return self.verdicts.pop(0) if len(self.verdicts) > 1 else self.verdicts[0]


@pytest.fixture
def web(env):   # noqa: F811
    reg, ex, _ = env
    reg.register(Tool("web_search", "search", Q, Risk.READ, lambda q: PAGE))
    return reg, ex


async def test_memory_answer_to_a_live_question_is_overridden_by_a_fetch(web):
    reg, ex = web
    model = ScriptedModel([Final("about Rs 700"), Act("web_search", {"q": "hdfc bank share price"}),
                           Final("HDFC Bank trades at Rs 1,000.50 on NSE.")])
    cog = Cognition(reg, ex, llm=None, critic=SeqCritic(OK), model_factory=lambda: model)
    r = await cog.run(GOAL)
    assert "1,000.50" in r.final and "700" not in r.final
    assert "https://finance.example/hdfcbank" in r.final            # source line added (PF-22)
    assert r.meta["freshness"]["status"] == "fresh" and r.meta["freshness"]["need"] == "live"
    assert any("fetch" in h for h in model.seen[0] if "Today is" not in h)   # the first run was already told to fetch


async def test_no_fetch_ever_means_an_honest_failure_not_a_guess(web):
    reg, ex = web
    model = ScriptedModel([Final("about Rs 700"), Final("still 700"), Final("700 i swear")])
    cog = Cognition(reg, ex, llm=None, critic=SeqCritic(OK), model_factory=lambda: model)
    r = await cog.run(GOAL)
    assert "could not fetch" in r.final and "700" not in r.final
    assert r.meta["freshness"]["status"] == "unfetched"


async def test_critic_notes_never_replace_the_answer_and_a_shaky_draft_triggers_a_refetch(web):
    reg, ex = web
    model = ScriptedModel([Act("web_search", {"q": "x"}), Final("HDFC at Rs 700"),                  # fetched, but wrong
                           Act("web_search", {"q": "hdfc bank price today"}), Final("HDFC Bank is Rs 1,000.50 (Source: finance.example).")])
    critic = SeqCritic(SHAKY, OK)
    cog = Cognition(reg, ex, llm=None, critic=critic, model_factory=lambda: model)
    r = await cog.run(GOAL)
    assert r.final.startswith("HDFC Bank is Rs 1,000.50")
    assert "must be revised" not in r.final and "2024" not in r.final
    assert r.meta["freshness"]["refetched"] is True and len(critic.calls) == 2


async def test_reviewer_prose_as_refined_text_is_replaced_by_a_caveat_on_the_draft(web):
    reg, ex = web
    cog = Cognition(reg, ex, llm=None, critic=FakeCritic(SHAKY),
                    model_factory=lambda: ScriptedModel([Final("a plain answer")]))
    r = await cog.run("explain recursion")           # stable: no refetch machinery, but the gate still must not ship BAD
    assert r.final.startswith("a plain answer") and "must be revised" not in r.final and "Caveat" in r.final


async def test_stable_questions_are_untouched(web):
    reg, ex = web
    model = ScriptedModel([Final("recursion calls itself")])
    cog = Cognition(reg, ex, llm=None, critic=SeqCritic(OK), model_factory=lambda: model)
    r = await cog.run("explain recursion")
    assert r.final == "recursion calls itself" and "freshness" not in (r.meta or {})


async def test_stream_final_event_carries_freshness(web):
    reg, ex = web
    model = ScriptedModel([Act("web_search", {"q": "x"}), Final("HDFC Bank Rs 1,000.50 (Source: finance.example)")])
    cog = Cognition(reg, ex, llm=None, critic=SeqCritic(OK), model_factory=lambda: model)
    events = [e async for e in cog.stream(GOAL)]
    final = [e for e in events if e["type"] == "final"][0]
    assert "1,000.50" in final["text"] and final["meta"]["freshness"]["status"] == "fresh"
    assert final["meta"]["critic"]["approved"] is True


async def test_a_stale_year_in_a_live_answer_is_not_trusted(web):
    reg, ex = web
    model = ScriptedModel([Act("web_search", {"q": "x"}), Final("As of the current date (2024) it is 700")] + [Final("As of the current date (2024) it is 700")] * 2)   # the reruns keep answering from a stale year
    cog = Cognition(reg, ex, llm=None, critic=SeqCritic(OK), model_factory=lambda: model)
    r = await cog.run(GOAL)
    assert "2024" not in r.final and "could not fetch" in r.final and r.meta["freshness"]["status"] == "unfetched"


async def test_a_stale_year_answer_is_corrected_by_a_refetch(web):
    reg, ex = web
    model = ScriptedModel([Act("web_search", {"q": "x"}), Final("As of the current date (2024) it is 700"),
                           Act("web_search", {"q": "y"}), Final("HDFC Bank is Rs 1,000.50 today (Source: finance.example).")])
    cog = Cognition(reg, ex, llm=None, critic=SeqCritic(OK), model_factory=lambda: model)
    r = await cog.run(GOAL)
    assert r.final.startswith("HDFC Bank is Rs 1,000.50") and r.meta["freshness"]["refetched"] is True


async def test_a_fetched_but_still_uncertain_answer_keeps_its_caveat_instead_of_a_false_failure(web):
    reg, ex = web
    model = ScriptedModel([Act("web_search", {"q": "x"}), Final("HDFC Rs 1,000.50"), Final("HDFC Rs 1,000.50"), Final("HDFC Rs 1,000.50")])   # reruns restate the draft
    shaky = CriticVerdict(approved=False, uncertainty=0.9, critique="thin evidence", hallucination_detected=False, refined_text=None)
    cog = Cognition(reg, ex, llm=None, critic=SeqCritic(shaky), model_factory=lambda: model)
    r = await cog.run(GOAL)
    assert "1,000.50" in r.final and "Caveat: thin evidence" in r.final and "could not fetch" not in r.final


async def test_other_tools_count_as_fresh_so_latest_emails_does_not_force_a_web_search(env):   # noqa: F811
    reg, ex, _ = env
    model = ScriptedModel([Act("read_web", {"q": "inbox"}), Final("You have 2 new emails.")])
    cog = Cognition(reg, ex, llm=None, critic=SeqCritic(OK), model_factory=lambda: model)
    r = await cog.run("what are my latest emails")
    assert r.final.startswith("You have 2 new emails.") and r.meta["freshness"]["status"] == "fresh"
