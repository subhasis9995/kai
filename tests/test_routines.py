"""Tests for conversational routines and omnichannel dispatch (E-RT1, PE-08)."""
import datetime as dt

import pytest
from pydantic import BaseModel

from kai.audit import Audit
from kai.automation.bus import AutoBus
from kai.automation.goals import Goals
from kai.automation.ideas import Ideas
from kai.automation.inbox import Inbox
from kai.automation.routines import Routines, validate_spec
from kai.automation.service import register_automation_tools
from kai.automation.todo import Todo
from kai.automation.watches import Watches
from kai.cards import CardStore
from kai.errors import Conflict, NotFound, Validation
from kai.hands import build_hands
from kai.store import Store
from kai.tools_registry import Risk, Tool, ToolRegistry


class Clock:
    def __init__(self, t=dt.datetime(2026, 9, 28, 6, 0, tzinfo=dt.UTC)):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += dt.timedelta(**kw)


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "test_routines.db")


@pytest.fixture
def renv(st, tmp_path):
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "vault.json")
    reg = hands.registry
    cards = CardStore(st)
    goals = Goals(st, audit)
    watches = Watches(st, audit=audit)
    ideas = Ideas(st, [], {}, audit)
    bus = AutoBus(st, audit)
    inbox = Inbox(st, None, clock=Clock())
    routines = Routines(st, reg, hands.executor, bus, inbox, profile_tz=lambda: "Asia/Kolkata", audit=audit, clock=Clock())
    todo = Todo(st, audit)

    # Register automation tools including PE-08 get_joke, get_motivation, screen_card
    register_automation_tools(reg, goals, watches, ideas, routines, todo, lambda q: "", cards=cards)

    # Register mock mail_send tool to test mail dispatch
    class MailSendArgs(BaseModel):
        to: list[str]
        subject: str
        body: str

    sent = []
    reg.register(Tool("mail_send", "send email", MailSendArgs, Risk.WRITE_EXTERNAL,
                      lambda to, subject, body: sent.append({"to": to, "subject": subject, "body": body}) or "sent"))

    return {
        "st": st,
        "cards": cards,
        "goals": goals,
        "watches": watches,
        "ideas": ideas,
        "routines": routines,
        "reg": reg,
        "sent": sent,
        "hands": hands,
        "audit": audit,
    }


def test_tool_registry_resolves_aliases_and_prefixes(renv):
    reg: ToolRegistry = renv["reg"]

    # Both dot and underscore formats must resolve
    assert reg.has("screen_card")
    assert reg.has("screen.card")
    assert reg.has("tools.screen_card")
    assert reg.has("tools.screen.card")

    # Built-in humor tools
    assert reg.has("get_joke")
    assert reg.has("tools.get_joke")
    assert reg.has("get_motivation")
    assert reg.has("tools.get_motivation")

    # Mail tool alias
    assert reg.has("mail_send")
    assert reg.has("mail.send")
    assert reg.has("tools.mail_send")

    # Calling reg.get returns the tool instance
    tool = reg.get("screen.card")
    assert tool.name == "screen_card" or tool.name == "screen.card"
    assert reg.get("tools.get_joke").name in ("get_joke", "tools.get_joke")


def test_get_joke_and_get_motivation_execution(renv):
    reg: ToolRegistry = renv["reg"]

    joke = reg.call("get_joke", {"category": "programming"})
    assert isinstance(joke, str) and len(joke) > 5

    quote = reg.call("get_motivation", {"category": "focus"})
    assert isinstance(quote, str) and len(quote) > 5


def test_screen_card_adds_card_to_today(renv):
    reg: ToolRegistry = renv["reg"]
    cards: CardStore = renv["cards"]

    res = reg.call("screen.card", {
        "title": "Morning Dev Joke",
        "body": "Why do programmers prefer dark mode? Light attracts bugs.",
        "category": "humor",
        "kind": "info",
    })
    assert "created Today card" in str(res)

    today = dt.datetime.now(dt.UTC).date().isoformat()
    today_cards = cards.list(day=today)
    assert len(today_cards) >= 1
    c = today_cards[0]
    assert c["title"] == "Morning Dev Joke"
    assert "dark mode" in c["body"]
    assert c["category"] == "humor"


async def test_omnichannel_humor_routine_dispatch(renv):
    """Multi-channel routine: get_joke -> screen.card -> mail.send."""
    routines: Routines = renv["routines"]
    cards: CardStore = renv["cards"]
    assert isinstance(renv["sent"], list)

    spec = {
        "name": "Morning Laugh & Brief",
        "trigger": {"type": "daily", "at": "08:00", "weekdays": [0, 1, 2, 3, 4]},
        "steps": [
            {"tool": "get_joke", "args": {"category": "programming"}, "save_as": "joke"},
            {"tool": "screen.card", "args": {"title": "Morning Humor", "body": "{{joke}}", "kind": "info"}},
            {"tool": "mail.send", "args": {"to": ["user@example.com"], "subject": "Your Morning Laugh", "body": "{{joke}}"}},
        ],
        "summary": "Every weekday morning, display a joke on screen and email it",
    }

    # Validate spec accepts dot-notated tools
    validated = validate_spec(spec, renv["reg"])
    assert len(validated["steps"]) == 3

    # Create and run routine
    r = routines.create(spec)
    # Grant autonomous execution for routine or test run
    res = await routines.run(r["id"])
    assert res["status"] in ("done", "awaiting_review")

    # Card must have been added
    today = dt.datetime.now(dt.UTC).date().isoformat()
    c_list = cards.list(day=today)
    joke_card = [c for c in c_list if c["title"] == "Morning Humor"]
    assert len(joke_card) == 1
    assert len(joke_card[0]["body"]) > 5


# ---- PC-21: routine resume after approval (C-R3)
def _resume_spec():
    return {
        "name": "Joke, mail, then card",
        "trigger": {"type": "daily", "at": "08:00"},
        "steps": [
            {"tool": "get_joke", "args": {"category": "programming"}, "save_as": "joke"},
            {"tool": "mail.send", "args": {"to": ["a@b.co"], "subject": "hi", "body": "{{joke}}"}},
            {"tool": "screen.card", "args": {"title": "After Mail", "body": "the routine kept going", "kind": "info"}},
        ],
        "summary": "test resume",
    }


async def test_run_stops_at_awaiting_review_and_records_review_id(renv):
    routines: Routines = renv["routines"]
    r = routines.create(_resume_spec())
    res = await routines.run(r["id"])
    assert res["status"] == "awaiting_review"
    assert len(res["log"]) == 2   # get_joke ok, mail.send review - screen.card never reached
    review_id = res["log"][-1]["review_id"]
    assert review_id
    row = routines.get_run(res["run_id"])
    assert row["status"] == "awaiting_review" and row["review_id"] == review_id and row["step_index"] == 2


async def test_resume_refuses_while_review_still_pending(renv):
    routines: Routines = renv["routines"]
    r = routines.create(_resume_spec())
    res = await routines.run(r["id"])
    with pytest.raises(Conflict):
        await routines.resume(r["id"], res["run_id"])


async def test_resume_continues_remaining_steps_after_approval(renv):
    routines: Routines = renv["routines"]
    hands = renv["hands"]
    sent = renv["sent"]
    cards = renv["cards"]

    r = routines.create(_resume_spec())
    res = await routines.run(r["id"])
    review_id = res["log"][-1]["review_id"]

    approved = await hands.executor.resolve(review_id, True)
    assert approved.status == "ok"
    assert sent and sent[-1]["to"] == ["a@b.co"]

    out = await routines.resume(r["id"], res["run_id"])
    assert out["status"] == "done"
    assert len(out["log"]) == 3
    assert out["log"][-1]["tool"] == "screen_card" or out["log"][-1]["tool"] == "screen.card"

    row = routines.get_run(res["run_id"])
    assert row["status"] == "done"

    today = dt.datetime.now(dt.UTC).date().isoformat()
    after_card = [c for c in cards.list(day=today) if c["title"] == "After Mail"]
    assert len(after_card) == 1

    # run_count must be bumped exactly once (at the original run(), not again on resume)
    assert routines.get(r["id"])["run_count"] == 1


async def test_resume_via_resume_if_pending_matches_the_reviewed_run(renv):
    routines: Routines = renv["routines"]
    hands = renv["hands"]

    r = routines.create(_resume_spec())
    res = await routines.run(r["id"])
    review_id = res["log"][-1]["review_id"]

    await hands.executor.resolve(review_id, True)
    await routines.resume_if_pending(review_id)

    row = routines.get_run(res["run_id"])
    assert row["status"] == "done"


async def test_resume_if_pending_is_a_noop_for_an_unrelated_review(renv):
    routines: Routines = renv["routines"]
    # no routine run is awaiting this made-up review id: must not raise
    await routines.resume_if_pending("not-a-real-review-id")


async def test_resume_after_rejected_review_marks_run_failed_and_stops(renv):
    routines: Routines = renv["routines"]
    hands = renv["hands"]
    sent = renv["sent"]

    r = routines.create(_resume_spec())
    res = await routines.run(r["id"])
    review_id = res["log"][-1]["review_id"]

    rejected = await hands.executor.resolve(review_id, False)
    assert rejected.status == "denied"
    assert sent == []

    out = await routines.resume(r["id"], res["run_id"])
    assert out["status"] == "failed"
    assert len(out["log"]) == 2   # never reached screen.card
    assert sent == []

    row = routines.get_run(res["run_id"])
    assert row["status"] == "failed"


async def test_resume_rejects_wrong_run_id_for_routine(renv):
    routines: Routines = renv["routines"]
    r1 = routines.create(_resume_spec())
    r2 = routines.create(_resume_spec())
    res = await routines.run(r1["id"])
    with pytest.raises(NotFound):
        await routines.resume(r2["id"], res["run_id"])


async def test_resume_rejects_a_run_that_never_needed_review(renv):
    """A routine with no reviewable step finishes 'done' in one run(); resuming it makes no sense."""
    routines: Routines = renv["routines"]
    spec = {
        "name": "Just a joke",
        "trigger": {"type": "daily", "at": "08:00"},
        "steps": [{"tool": "get_joke", "args": {"category": "programming"}}],
        "summary": "no review here",
    }
    r = routines.create(spec)
    res = await routines.run(r["id"])
    assert res["status"] == "done"
    with pytest.raises(Conflict):
        await routines.resume(r["id"], res["run_id"])


# ---- PC-41 (C-U6): weekly / monthly / interval triggers
def _trig_spec(trigger):
    return {"name": "n", "trigger": trigger, "steps": [{"tool": "get_joke", "args": {"category": "x"}}], "summary": "s"}


def test_validate_spec_weekly_requires_non_empty_weekdays(renv):
    reg = renv["reg"]
    with pytest.raises(Validation):
        validate_spec(_trig_spec({"type": "weekly", "at": "08:00"}), reg)              # missing weekdays
    with pytest.raises(Validation):
        validate_spec(_trig_spec({"type": "weekly", "at": "08:00", "weekdays": []}), reg)   # empty weekdays
    with pytest.raises(Validation):
        validate_spec(_trig_spec({"type": "weekly", "at": "08:00", "weekdays": [7]}), reg)  # out of range
    ok = validate_spec(_trig_spec({"type": "weekly", "at": "08:00", "weekdays": [2, 0]}), reg)
    assert ok["trigger"] == {"type": "weekly", "at": "08:00", "weekdays": [0, 2]}


def test_validate_spec_monthly_day_capped_at_28(renv):
    reg = renv["reg"]
    for bad_day in (0, -1, 29, 30, 31):
        with pytest.raises(Validation):
            validate_spec(_trig_spec({"type": "monthly", "at": "09:00", "day": bad_day}), reg)
    ok = validate_spec(_trig_spec({"type": "monthly", "at": "09:00", "day": 15}), reg)
    assert ok["trigger"] == {"type": "monthly", "at": "09:00", "day": 15}


def test_validate_spec_interval_floors_at_15_minutes(renv):
    reg = renv["reg"]
    for bad in (0, 5, 10, 14):
        with pytest.raises(Validation):
            validate_spec(_trig_spec({"type": "interval", "minutes": bad}), reg)
    ok = validate_spec(_trig_spec({"type": "interval", "minutes": 15}), reg)
    assert ok["trigger"] == {"type": "interval", "minutes": 15}


def test_validate_spec_rejects_unknown_trigger_type(renv):
    with pytest.raises(Validation):
        validate_spec(_trig_spec({"type": "yearly"}), renv["reg"])


async def test_tick_fires_weekly_trigger_only_on_configured_weekdays(renv):
    routines: Routines = renv["routines"]
    spec = _trig_spec({"type": "weekly", "at": "08:00", "weekdays": [2]})   # Wednesday only (0=Monday)
    r = routines.create(spec)
    routines.set_status(r["id"], "active")

    # default clock: Monday 11:30 IST, already past 08:00 - weekday mismatch must still block it
    assert await routines.tick() == []

    # advance to Wednesday, same time-of-day -> fires
    routines.clock.t += dt.timedelta(days=2)
    assert await routines.tick() == [r["id"]]

    # later the same Wednesday: no re-fire (once per day)
    routines.clock.t += dt.timedelta(hours=2)
    assert await routines.tick() == []

    # Thursday: weekday mismatch again
    routines.clock.t += dt.timedelta(days=1)
    assert await routines.tick() == []


async def test_tick_catch_up_fires_weekly_trigger_late_the_same_day(renv):
    """Mirrors the daily catch-up guarantee: a tick that runs well after the trigger time still fires
    exactly once, on the first tick that notices, instead of being skipped for missing the exact minute."""
    routines: Routines = renv["routines"]
    spec = _trig_spec({"type": "weekly", "at": "08:00", "weekdays": [0]})   # Monday
    r = routines.create(spec)
    routines.set_status(r["id"], "active")

    routines.clock.t = dt.datetime(2026, 9, 28, 1, 0, tzinfo=dt.UTC)     # Mon 06:30 IST: before 08:00
    assert await routines.tick() == []
    routines.clock.t = dt.datetime(2026, 9, 28, 12, 0, tzinfo=dt.UTC)    # Mon 17:30 IST: late tick catches up
    assert await routines.tick() == [r["id"]]
    assert await routines.tick() == []                                   # not fired twice


async def test_tick_fires_monthly_trigger_once_then_again_next_month(renv):
    routines: Routines = renv["routines"]
    spec = _trig_spec({"type": "monthly", "at": "08:00", "day": 28})
    r = routines.create(spec)
    routines.set_status(r["id"], "active")

    routines.clock.t = dt.datetime(2026, 9, 28, 3, 0, tzinfo=dt.UTC)     # Mon day 28, 08:30 IST
    assert await routines.tick() == [r["id"]]
    routines.clock.t = dt.datetime(2026, 9, 28, 10, 0, tzinfo=dt.UTC)    # later the same day: no re-fire
    assert await routines.tick() == []
    routines.clock.t = dt.datetime(2026, 9, 30, 10, 0, tzinfo=dt.UTC)    # day 30, same month: still no re-fire
    assert await routines.tick() == []
    routines.clock.t = dt.datetime(2026, 10, 28, 3, 0, tzinfo=dt.UTC)    # day 28 of the NEXT month: fires again
    assert await routines.tick() == [r["id"]]


async def test_tick_fires_interval_trigger_on_cadence_not_early(renv):
    routines: Routines = renv["routines"]
    spec = _trig_spec({"type": "interval", "minutes": 15})
    r = routines.create(spec)
    routines.set_status(r["id"], "active")

    assert await routines.tick() == [r["id"]]              # first tick ever: last_fired_at is None -> fires
    routines.clock.t += dt.timedelta(minutes=10)
    assert await routines.tick() == []                     # too early
    routines.clock.t += dt.timedelta(minutes=5)             # 15 minutes since the last fire
    assert await routines.tick() == [r["id"]]
    assert await routines.tick() == []                      # immediately again: too early


def test_screen_card_same_title_same_day_updates_one_card(renv):
    """A routine that fires repeatedly (mail triage every poll) must not stack identical cards on Today."""
    reg: ToolRegistry = renv["reg"]
    cards: CardStore = renv["cards"]
    for body in ("one new mail", "one new mail", "two new mails"):
        reg.call("screen.card", {"title": "Mail triage", "body": body})
    today = dt.datetime.now(dt.UTC).date().isoformat()
    mine = [c for c in cards.list(day=today) if c["title"] == "Mail triage"]
    assert len(mine) == 1 and mine[0]["body"] == "two new mails"
