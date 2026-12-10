import datetime

import pytest

from kai.audit import Audit
from kai.brief import FALLBACK_THOUGHTS, Briefer, greeting_line
from kai.cards import CardStore
from kai.errors import BudgetStop, ProviderDown, Result
from kai.gateway_llm import Reply
from kai.notify import Notifier
from kai.profile import ProfileStore
from kai.store import Store

DAY = datetime.date(2026, 9, 25)


def item(title, src="The Hindu", n=0):
    return {"title": title, "url": f"https://x/{title.replace(' ', '-')}{n}", "published": "2026-09-25T02:00:00+00:00",
            "summary": f"{title} details.", "source": src}


ITEMS = {
    "local": [item("Metro line extended", "GN", 1), item("Rain floods low areas", "GN", 2)],
    "politics": [item("Parliament passes bill"), item("Cabinet approves scheme", "IE")],
    "business": [item("Sensex ends higher"), item("RBI holds rate", "Mint")],
    "tech": [item("New chip announced", "TC")],
}


class LLM:
    def __init__(self, thoughts=None, brief="- Point one [1]", fail_kinds=(), top5="1. A"):
        self.thoughts, self.brief, self.fail, self.top5, self.calls, self.prompts = list(thoughts or []), brief, set(fail_kinds), top5, [], {}

    def ask(self, kind, prompt, tier=None, ref="", feature="", **kw):
        self.calls.append((kind, tier))
        self.prompts.setdefault(kind, []).append(prompt)
        if kind in self.fail:
            e = self.fail_exc if hasattr(self, "fail_exc") else ProviderDown("down")
            raise e
        text = {"thought": self.thoughts.pop(0) if self.thoughts else "Small steps done daily beat rare giant leaps.",
                "brief": self.brief, "top5": self.top5}[kind]
        return Reply(text, tier or "local", "claude" if tier == "claude" else "local", "m", 40, 20, 5)


def mk(tmp_path, llm=None, items=None, weather=None, topics=None):
    st = Store(tmp_path / "d.db")
    ps = ProfileStore(st)
    ps.update({"name": "Sub", "city": "Kolkata", **({"topics": topics} if topics else {})})
    au = Audit(st)
    got = []
    notifier = Notifier(au)
    notifier.add("t", lambda m: got.append(m))
    table = ITEMS if items is None else items

    def gather(cat, city, lang):
        v = table.get(cat, [])
        if isinstance(v, Exception):
            return [], [{"source": "all", "code": v.code}]
        return v, []

    b = Briefer(CardStore(st), ps, llm or LLM(), gather, weather or (lambda city: Result.success({"summary": "Kolkata: rain, 30C"})),
                au, notifier, st)
    b.notified = got
    return b


def test_greeting_line_english_and_bengali():
    assert greeting_line("Sub", DAY, "en") == "Good morning, Sub!"
    assert "শুভ সকাল" in greeting_line("Sub", DAY, "bn")
    assert greeting_line("", DAY, "en") == "Good morning!"


async def test_morning_brief_creates_greeting_and_category_cards(tmp_path):
    b = mk(tmp_path)
    await b.morning_brief(DAY)
    cards = b.cards.list(day="2026-09-25")
    kinds = {(c["kind"], c["category"]) for c in cards}
    assert ("greeting", "greeting") in kinds
    for cat in ("local", "politics", "business", "tech"):
        assert ("news", cat) in kinds
    g = [c for c in cards if c["kind"] == "greeting"][0]
    assert "Good morning, Sub" in g["title"] + g["body"] and "Friday" in g["body"] and "rain" in g["body"]
    assert "Small steps" in g["body"]
    pol = [c for c in cards if c["category"] == "politics"][0]
    assert "Point one" in pol["body"] and "Parliament passes bill" in pol["body"] and pol["sources"][0]["url"].startswith("https://x/")
    assert pol["tier"] == "local"


async def test_brief_is_idempotent_and_refresh_updates_in_place(tmp_path):
    b = mk(tmp_path)
    await b.morning_brief(DAY)
    n = len(b.cards.list(day="2026-09-25"))
    b.cards.mark_read(b.cards.list(day="2026-09-25", category="tech")[0]["id"])
    b.llm.brief = "- Updated point [1]"
    await b.morning_brief(DAY)
    cards = b.cards.list(day="2026-09-25")
    assert len(cards) == n
    tech = [c for c in cards if c["category"] == "tech"][0]
    assert "Updated point" in tech["body"] and tech["read"] == 1  # content refreshed, read-state kept


async def test_llm_failure_degrades_to_plain_headlines(tmp_path):
    b = mk(tmp_path, llm=LLM(fail_kinds={"brief"}))
    await b.morning_brief(DAY)
    pol = [c for c in b.cards.list(day="2026-09-25") if c["category"] == "politics"][0]
    assert "Parliament passes bill" in pol["body"] and "Cabinet approves scheme" in pol["body"]
    assert pol["tier"] == "none" and "summary unavailable" in pol["body"].lower()


async def test_no_invented_items_prompt_contains_only_fetched_titles(tmp_path):
    llm = LLM()
    b = mk(tmp_path, llm=llm)
    await b.morning_brief(DAY)
    p = llm.prompts["brief"][[i for i, x in enumerate(llm.prompts["brief"]) if "Parliament passes bill" in x][0]]
    assert "[1] Parliament passes bill" in p and "[2] Cabinet approves scheme" in p


async def test_source_failure_shows_visible_card_not_silence(tmp_path):
    b = mk(tmp_path, items={**ITEMS, "business": ProviderDown("x")})
    await b.morning_brief(DAY)
    biz = [c for c in b.cards.list(day="2026-09-25") if c["category"] == "business"][0]
    assert biz["kind"] == "info" and "could not" in biz["body"].lower()


async def test_all_categories_failing_raises_for_retry(tmp_path):
    down = ProviderDown("x")
    b = mk(tmp_path, items={c: down for c in ("local", "politics", "business", "tech")})
    with pytest.raises(ProviderDown):
        await b.morning_brief(DAY)


async def test_empty_category_skipped_quietly_and_missing_city_no_local(tmp_path):
    b = mk(tmp_path, items={**ITEMS, "tech": []})
    await b.morning_brief(DAY)
    cats = {c["category"] for c in b.cards.list(day="2026-09-25")}
    assert "tech" not in cats


async def test_thought_not_repeated_within_60_days_and_fallback(tmp_path):
    llm = LLM(thoughts=["Same thought here today.", "Same thought here today.", "Same thought here today.", "Fresh idea about focus."])
    b = mk(tmp_path, llm=llm)
    t1 = await b.thought_of_the_day(DAY)
    assert t1 == "Same thought here today."
    t2 = await b.thought_of_the_day(DAY + datetime.timedelta(days=1))
    assert t2 == "Fresh idea about focus."  # 2 repeats rejected, then a fresh one
    llm2 = LLM(fail_kinds={"thought"})
    b2 = mk(tmp_path / "x" if False else tmp_path, llm=llm2)
    t3 = await b2.thought_of_the_day(DAY + datetime.timedelta(days=2))
    assert t3 in FALLBACK_THOUGHTS
    t4 = await b2.thought_of_the_day(DAY + datetime.timedelta(days=3))
    assert t4 in FALLBACK_THOUGHTS and t4 != t3


async def test_thought_can_repeat_after_60_days(tmp_path):
    llm = LLM(thoughts=["Same thought here today.", "Same thought here today."])
    b = mk(tmp_path, llm=llm)
    await b.thought_of_the_day(DAY)
    assert (await b.thought_of_the_day(DAY + datetime.timedelta(days=61))) == "Same thought here today."


async def test_weather_failure_omits_line_but_greeting_still_created(tmp_path):
    b = mk(tmp_path, weather=lambda city: Result.failure(ProviderDown("no wx")))
    await b.morning_brief(DAY)
    g = [c for c in b.cards.list(day="2026-09-25") if c["kind"] == "greeting"][0]
    assert "rain" not in g["body"] and "Good morning" in g["title"]


async def test_no_city_skips_local_and_weather(tmp_path):
    b = mk(tmp_path)
    b.profile.update({"city": ""})
    called = []
    b.weather = lambda c: called.append(c) or Result.success({"summary": "x"})
    await b.morning_brief(DAY)
    assert not called and "local" not in {c["category"] for c in b.cards.list(day="2026-09-25")}


async def test_bengali_brief_language_in_prompts(tmp_path):
    llm = LLM()
    b = mk(tmp_path, llm=llm)
    b.profile.update({"brief_language": "bn"})
    await b.morning_brief(DAY)
    assert "Bengali" in llm.prompts["brief"][0] and "শুভ সকাল" in b.cards.list(day="2026-09-25", kind="greeting")[0]["title"]


async def test_top5_opt_in_uses_claude_and_respects_budget(tmp_path):
    llm = LLM(top5="1. Big thing")
    b = mk(tmp_path, llm=llm)
    await b.morning_brief(DAY)
    assert ("top5", "claude") not in llm.calls  # off by default
    b.st.set_setting("brief.claude_top5", True)
    await b.morning_brief(DAY)
    top = [c for c in b.cards.list(day="2026-09-25") if c["category"] == "top5"]
    assert top and top[0]["tier"] == "claude" and "Big thing" in top[0]["body"]
    _b2 = mk(tmp_path / "b" if False else tmp_path)
    llm.fail.add("top5")
    llm.fail_exc = BudgetStop("cap")
    await b.morning_brief(DAY)  # budget stop must not fail the brief
    assert any(c["category"] == "greeting" for c in b.cards.list(day="2026-09-25"))


async def test_notifies_and_audits(tmp_path):
    b = mk(tmp_path)
    await b.morning_brief(DAY)
    assert b.notified and "Good morning" in b.notified[0]["title"]
    assert Audit(b.st).query(action="brief.run")[0]["outcome"] == "ok"


# ---------------------------------------------------------------- PD-41: Top 3 today + weekly review
async def test_brief_contains_top3_from_rank(tmp_path):
    from kai.executive import Executive
    b = mk(tmp_path)
    for m in ("pay the electricity bill", "book dentist", "write report", "renew passport"):
        b.st.create_task("web", "me", m)
    b.executive = Executive(b.st)
    await b.morning_brief(DAY)
    card = next(c for c in b.cards.list(day="2026-09-25") if c["category"] == "top3")
    assert card["title"] == "Top 3 for today"
    top = b.executive.rank(limit=3)
    assert len(top) == 3
    for i, it in enumerate(top, 1):
        assert f"{i}. {it.title}" in card["body"] and it.reason in card["body"]


async def test_no_top3_card_when_nothing_to_rank_or_no_executive(tmp_path):
    from kai.executive import Executive
    b = mk(tmp_path)
    await b.morning_brief(DAY)
    assert not [c for c in b.cards.list(day="2026-09-25") if c["category"] == "top3"]
    b.executive = Executive(b.st)
    await b.morning_brief(DAY)
    assert not [c for c in b.cards.list(day="2026-09-25") if c["category"] == "top3"]


async def test_weekly_review_card_on_sunday_only(tmp_path):
    from kai.executive import Executive
    b = mk(tmp_path)
    b.executive = Executive(b.st)
    tid = b.st.create_task("web", "me", "ship the invoice")
    with b.st.conn:
        b.st.conn.execute("update task set status='Done', done_at=? where id=?", (datetime.datetime.now(datetime.UTC).isoformat(), tid))
    sunday = datetime.date(2026, 9, 27)
    await b.morning_brief(sunday)
    wk = next(c for c in b.cards.list(day="2026-09-27") if c["category"] == "weekly")
    assert "ship the invoice" in wk["body"] and "Done" in wk["body"] and "Slipped" in wk["body"] and "Learned" in wk["body"]
    await b.morning_brief(DAY)   # a Friday
    assert not [c for c in b.cards.list(day="2026-09-25") if c["category"] == "weekly"]
