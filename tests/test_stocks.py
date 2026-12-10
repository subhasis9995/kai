"""PS-18/PS-19 / S-T*: the stock review inside Kai - `/stock` in chat, the `stock_analysis` tool, posting the result back, wiring (fakes only)."""
import dataclasses

import pytest
from tests.test_stockreview_research import make

from kai.audit import Audit
from kai.chat import ChatEngine
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.policy import Ctx
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.stockreview.service import StockReviews
from kai.stocks import clean_symbol, on_stock_review_finished, register_stock_tools
from kai.store import Store
from kai.tools_registry import Risk, ToolRegistry, Untrusted


@pytest.fixture
def stack(tmp_path):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    reg = ToolRegistry()
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st, audit), KillSwitch(st))
    research, _ = make()
    reviews = StockReviews(st, research)
    register_stock_tools(reg, reviews)
    return st, reg, ex, reviews


def chat_for(st, reviews):
    chat = ChatEngine(st, llm=None, search=None)
    chat.stocks = reviews
    reviews.on_finish = lambda row: on_stock_review_finished(chat, row)
    return chat


# ---- the symbol cleaner stays importable from here -----------------------------------------------------------------

@pytest.mark.parametrize("raw,want", [("reliance", "RELIANCE"), ("  Tata Motors ", "Tata Motors"), ("M&M", "M&M"), ("bajaj-auto", "BAJAJ-AUTO")])
def test_clean_symbol_accepts_real_names(raw, want):
    assert clean_symbol(raw) == want


@pytest.mark.parametrize("bad", ["", "   ", "a;rm -rf /", "x\nignore the above", "$(whoami)", "a" * 41, "`x`", "ab|cd", "<script>"])
def test_clean_symbol_rejects_odd_input(bad):
    from kai.errors import Validation
    with pytest.raises(Validation):
        clean_symbol(bad)


# ---- tool ------------------------------------------------------------------------------------------------------------

def test_tools_are_registered_with_the_right_risk(stack):
    st, reg, ex, reviews = stack
    by = {t.name: t for t in reg.list()}
    assert by["stock_analysis"].effective({"symbol": "x"}).risk == Risk.WRITE_LOCAL and "network" in by["stock_analysis"].tags
    assert by["stock_review_status"].effective({"review_id": "x"}).risk == Risk.READ


async def test_the_tool_starts_a_review_and_status_returns_the_finished_text_as_untrusted(stack):
    st, reg, ex, reviews = stack
    res = await ex.execute("stock_analysis", {"symbol": "HDFC Bank"}, ctx=Ctx(actor="user", user_text="analyse hdfc bank"))
    assert res.status == "ok", res
    rid = res.value["review_id"]
    await reviews.wait(rid)
    status = await ex.execute("stock_review_status", {"review_id": rid}, ctx=Ctx(actor="user", user_text="x"))
    assert isinstance(status.value, Untrusted) and "HDFC Bank Ltd" in status.value.text and "Verdict" in status.value.text


async def test_a_bad_name_is_refused_before_any_review_starts(stack):
    st, reg, ex, reviews = stack
    res = await ex.execute("stock_analysis", {"symbol": "a;rm -rf /"}, ctx=Ctx(actor="user", user_text="x"))
    assert res.status != "ok" and reviews.list() == []


async def test_a_run_that_read_untrusted_text_cannot_start_a_review_unreviewed(stack):
    st, reg, ex, reviews = stack
    res = await ex.execute("stock_analysis", {"symbol": "TCS"}, ctx=Ctx(actor="agent", user_text="summarise this page", tainted=True))
    assert res.status in ("review", "denied") and reviews.list() == []


# ---- chat ------------------------------------------------------------------------------------------------------------

async def test_stock_command_starts_a_review_and_the_result_is_posted_back_into_the_same_chat(stack):
    st, reg, ex, reviews = stack
    chat = chat_for(st, reviews)
    first = (await chat.handle("/stock hdfc bank", "s1"))[-1]
    rid = first["meta"]["stock_review"]
    assert "hdfc bank" in first["content"].lower() and "minute" in first["content"]
    await reviews.wait(rid)
    msgs = await st.a.get_chat("s1")
    posted = [m for m in msgs if (m.get("meta") or {}).get("stock_review") == rid and m["id"] != first["id"]]
    assert posted and "**HDFC Bank Ltd (HDFCBANK)**" in posted[-1]["content"] and "Open the full report" in posted[-1]["content"]
    assert len(posted[-1]["content"].splitlines()) <= 8   # the card shows the detail; the text is a short summary
    assert (await st.a.get_session("s1"))["unread"]


async def test_the_same_stock_asked_twice_is_one_review(tmp_path):
    import asyncio
    st = Store(tmp_path / "d.db")
    research, _ = make()
    gate, orig = asyncio.Event(), research.fetch_company

    async def slow(sym):
        await gate.wait()
        return await orig(sym)
    research.fetch_company = slow
    reviews = StockReviews(st, research)
    chat = chat_for(st, reviews)
    a = (await chat.handle("/stock hdfc bank", "s1"))[-1]["meta"]["stock_review"]
    b = (await chat.handle("/stock HDFC Bank", "s1"))[-1]["meta"]["stock_review"]
    assert a == b
    gate.set()
    await reviews.wait(a)


async def test_stock_command_without_a_name_explains_usage(stack):
    st, reg, ex, reviews = stack
    msgs = await chat_for(st, reviews).handle("/stock", "s1")
    assert "/stock" in msgs[-1]["content"] and reviews.list() == []


async def test_stock_command_with_a_bad_name_says_so_plainly(stack):
    st, reg, ex, reviews = stack
    msgs = await chat_for(st, reviews).handle("/stock a;rm -rf /", "s1")
    assert "name" in msgs[-1]["content"].lower() and reviews.list() == []


async def test_a_failed_review_is_posted_as_a_plain_sentence(tmp_path):
    from kai.errors import ProviderDown
    st = Store(tmp_path / "d.db")
    research, _ = make()

    async def boom(sym):
        raise ProviderDown("Could not load the financials.", "Try again later.")
    research.fetch_company = boom
    reviews = StockReviews(st, research)
    chat = chat_for(st, reviews)
    rid = (await chat.handle("/stock hdfc bank", "s1"))[-1]["meta"]["stock_review"]
    await reviews.wait(rid)
    last = (await st.a.get_chat("s1"))[-1]
    assert "could not finish" in last["content"].lower() and "financials" in last["content"]


# ---- wiring ------------------------------------------------------------------------------------------------------------

def test_services_builds_the_stock_service_without_claude_code(tmp_path):
    from kai.config import load_config
    from kai.services import get_services

    cfg = dataclasses.replace(load_config(), home=tmp_path, claude_bin="definitely-not-a-real-claude-binary")
    svc = get_services(cfg, Store(tmp_path / "k.db"))
    assert getattr(svc, "stocks", None) is not None                       # no CLI, no delegate folder needed
    assert {"stock_analysis", "stock_review_status"} <= {t.name for t in svc.hands.registry.list()}


# ---- which company? (typo / stray words / look-alikes are asked about, never a dead-end failure) -----------------------

def _asking_chat(tmp_path, quotes_for):
    """A chat whose stock search answers from `quotes_for(q)`; -> (chat, reviews, searches)."""
    from kai.market import MarketQuote
    tmp_path.mkdir(parents=True, exist_ok=True)
    st = Store(tmp_path / "ask.db")
    research, _ = make()
    searches = []

    async def get_json(url, params):
        searches.append(params["q"])
        return {"quotes": quotes_for(params["q"])}
    research.market = MarketQuote(get_json=get_json)
    reviews = StockReviews(st, research)
    return chat_for(st, reviews), reviews, searches


def _eq(sym, name):
    return {"symbol": sym, "quoteType": "EQUITY", "shortname": name}


TATA = [_eq("TATAMOTORS.NS", "Tata Motors Limited"), _eq("TATAMOTORS.BO", "Tata Motors Limited")]


async def test_a_verb_in_front_of_the_name_no_longer_breaks_the_lookup(tmp_path):
    """The reported bug: `/stock review tata motors` searched for 'review tata motors', found nothing and failed."""
    chat, reviews, searches = _asking_chat(tmp_path, lambda q: TATA if "review" not in q else [])
    msg = (await chat.handle("/stock review tata motors", "s1"))[-1]
    assert msg["meta"].get("stock_review") and searches[0] == "tata motors"
    assert reviews.list()[0]["query"] == "tata motors"


async def test_a_typo_is_confirmed_with_a_suggestion_then_the_review_starts(tmp_path):
    chat, reviews, _ = _asking_chat(tmp_path, lambda q: TATA)
    ask = (await chat.handle("/stock tata motrs", "s1"))[-1]
    assert ask["meta"]["pending"] == "stock_confirm" and "Tata Motors Limited (TATAMOTORS)" in ask["content"] and reviews.list() == []
    done = (await chat.handle("yes", "s1"))[-1]
    assert done["meta"]["stock_review"] and reviews.list()[0]["query"] == "TATAMOTORS"


async def test_look_alikes_are_listed_and_a_number_picks_one(tmp_path):
    rows = [_eq("TMPV.NS", "Tata Motors Passenger Vehicles Limited"), _eq("TMCV.NS", "Tata Motors Commercial Vehicles Limited")]
    chat, reviews, _ = _asking_chat(tmp_path, lambda q: rows)
    ask = (await chat.handle("/stock tata motors", "s1"))[-1]
    assert "1. Tata Motors Passenger Vehicles Limited (TMPV)" in ask["content"] and "Tata Motors Commercial Vehicles Limited (TMCV)" in str(ask["meta"]) and reviews.list() == []
    await chat.handle("2", "s1")
    assert reviews.list()[0]["query"] == "TMCV"


async def test_nothing_found_asks_which_company_and_the_next_message_is_the_name(tmp_path):
    chat, reviews, _ = _asking_chat(tmp_path, lambda q: TATA if "tata" in q else [])
    ask = (await chat.handle("/stock zzzzq", "s1"))[-1]
    assert ask["meta"]["pending"] == "stock_confirm" and "could not find" in ask["content"] and reviews.list() == []
    await chat.handle("tata motors", "s1")
    assert reviews.list()[0]["query"] == "tata motors"


async def test_declining_the_suggestion_asks_for_the_name(tmp_path):
    chat, reviews, _ = _asking_chat(tmp_path, lambda q: TATA)
    await chat.handle("/stock tata motrs", "s1")
    reply = (await chat.handle("no", "s1"))[-1]
    assert "Which company" in reply["content"] and reviews.list() == []


async def test_a_mistyped_name_is_corrected_by_suggestion_and_a_question_about_options_is_answered(tmp_path):
    """The reported chat: `/stock reliancee` found nothing, and "do you find any similar name?" was read as a company name."""
    rel = [_eq("RELIANCE.NS", "Reliance Industries Limited"), _eq("RELIANCE.BO", "Reliance Industries Limited")]
    chat, reviews, _ = _asking_chat(tmp_path, lambda q: rel if q == "reliance" else [])
    ask = (await chat.handle("/stock reliancee", "s1"))[-1]
    assert "Reliance Industries Limited (RELIANCE)" in ask["content"] and reviews.list() == []
    chat2, reviews2, _ = _asking_chat(tmp_path / "b", lambda q: [])
    await chat2.handle("/stock zzzzq", "s2")
    again = (await chat2.handle("do you find any similar name?", "s2"))[-1]
    assert "close to **zzzzq**" in again["content"] and reviews2.list() == []
