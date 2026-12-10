"""PF-31: replay of chat 4de725d0b882 through the real chat path - "todays hdfc stck share price" answered from memory by a
small local model, then a critic that wrote its own notes as the answer. Now: fetch first, answer from the fetch, cite it."""
from pydantic import BaseModel
from tests.test_chat_runs import _final_messages, make_engine, make_env

from kai.agent_loop import Act, Final, ScriptedModel
from kai.cognition import Cognition
from kai.metacognition import CriticVerdict
from kai.tools_registry import Risk, Tool


class QuoteArgs(BaseModel):
    query: str = ""


class OkCritic:
    def evaluate(self, query, draft_text="", evidence=None, draft=None):
        return CriticVerdict(approved=True, uncertainty=0.1, critique="ok", hallucination_detected=False)


async def test_live_price_question_is_fetched_cited_and_flagged_fresh_in_chat(tmp_path):
    st, reg, ex, _ = make_env(tmp_path)
    reg.register(Tool("market_quote", "price", QuoteArgs, Risk.READ,
                      lambda query: "HDFC Bank Limited (HDFCBANK.NS) last price INR 1,000.50 on NSE. Source: https://finance.yahoo.com/quote/HDFCBANK.NS"))
    model = ScriptedModel([Final("The share price on NSE is approximately 700-710 (2024)."),   # the original bad draft
                           Act("market_quote", {"query": "hdfc bank"}),
                           Final("HDFC Bank is trading at INR 1,000.50 on NSE (Source: finance.yahoo.com).")])
    eng = make_engine(st, Cognition(reg, ex, llm=None, critic=OkCritic(), model_factory=lambda: model))
    events = [ev async for ev in eng._stream_cognition("what is todays hdfc stck share price?", "s1", runner="loop")]
    msg = (await _final_messages(events))[-1]
    assert "1,000.50" in msg["content"] and "700" not in msg["content"] and "2024" not in msg["content"]
    fr = msg["meta"]["freshness"]
    assert fr["status"] == "fresh" and fr["need"] == "live" and fr["source"].startswith("https://finance.yahoo.com") and fr["as_of"].endswith("IST")


async def test_a_stable_chat_message_has_no_freshness_meta(tmp_path):
    st, reg, ex, _ = make_env(tmp_path)
    eng = make_engine(st, Cognition(reg, ex, llm=None, critic=OkCritic(), model_factory=lambda: ScriptedModel([Final("Hi!")])))
    events = [ev async for ev in eng._stream_cognition("hi", "s2", runner="loop")]
    msg = (await _final_messages(events))[-1]
    assert msg["content"] == "Hi!" and "freshness" not in msg["meta"]
