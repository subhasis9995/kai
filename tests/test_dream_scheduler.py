import datetime
from unittest.mock import MagicMock

from kai.brief import Briefer
from kai.cards import CardStore
from kai.dream import DreamReport
from kai.profile import ProfileStore
from kai.scheduler import Scheduler
from kai.store import Store


async def test_scheduler_registers_dream_consolidation(tmp_path):
    st = Store(tmp_path / "sched_test.db")
    audit = MagicMock()
    profile = ProfileStore(st)
    sched = Scheduler(st, audit, profile)

    dream_mock = MagicMock(return_value=DreamReport(episodes_replayed=2, facts_extracted=3))

    sched.register("dream_consolidation", lambda day: dream_mock(str(day)), "02:00")

    jobs = sched.status()
    assert any(j["name"] == "dream_consolidation" for j in jobs)
    dream_job = next(j for j in jobs if j["name"] == "dream_consolidation")
    assert dream_job["at"] == "02:00"

    # Run the job manually
    await sched.run_now("dream_consolidation")
    dream_mock.assert_called_once()


async def test_morning_brief_includes_cognitive_insights(tmp_path):
    st = Store(tmp_path / "brief_test.db")
    cards = CardStore(st)
    profile = ProfileStore(st)
    today = datetime.date(2026, 9, 25)

    # Place a cognitive dream idea card generated overnight
    cards.upsert(
        uid=f"dream:{today}:1",
        day=today.isoformat(),
        kind="idea",
        category="cognitive",
        title="💭 Adopt Vitest for Unit Testing",
        body="Zero-config testing for Vite app.",
    )

    llm = MagicMock()
    llm.ask.return_value = MagicMock(text="Daily summary: Focus on testing architecture.", in_tokens=50, out_tokens=50)

    audit = MagicMock()
    notifier = MagicMock()
    weather_fn = MagicMock()
    weather_fn.return_value = MagicMock(ok=True, value={"summary": "Sunny 24C"})

    briefer = Briefer(
        cards=cards,
        profile=profile,
        llm=llm,
        gather=lambda cat, city, lang: ([], []),
        weather=weather_fn,
        audit=audit,
        notifier=notifier,
        store=st,
    )

    await briefer.morning_brief(today, hour=8)

    # Check that greeting or today's cards reference the cognitive dream card
    greeting_cards = cards.list(day=today.isoformat(), kind="greeting")
    assert len(greeting_cards) >= 1
    assert "💭 Adopt Vitest" in greeting_cards[0]["body"]
