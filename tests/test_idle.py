import datetime
import json
import random

import pytest

from kai.audit import Audit
from kai.cards import CardStore
from kai.errors import ProviderDown
from kai.gateway_llm import Reply
from kai.idle import IdleBrain
from kai.memory import MemoryStore
from kai.profile import ProfileStore
from kai.store import Store
from kai.usage import Budgets, Ledger

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def at(h, m=0, d=25):
    return datetime.datetime(2026, 9, d, h, m, tzinfo=IST).astimezone(datetime.UTC)


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class LLM:
    def __init__(self, out=None, fail=None):
        self.out = out or json.dumps({"title": "Try a small RAG demo", "body": "You follow AI agents; a tiny local RAG demo is a good next step.",
                                      "topic": "AI agents"})
        self.fail, self.prompts = fail, []

    async def ask(self, kind, prompt, **kw):
        self.prompts.append(prompt)
        if self.fail:
            raise self.fail
        return Reply(self.out, "local", "local", "m", 30, 30, 1)


def mk(tmp_path, t=None, llm=None, last_chat_minutes_ago=120):
    st = Store(tmp_path / "d.db")
    st.set_setting("idle.enabled", True)   # PO-65: idle ideas are opt-in now; these tests cover the feature itself
    clock = Clock(t or at(14))
    ps = ProfileStore(st)
    ps.update({"interests": ["AI agents", "cricket"]})
    mem = MemoryStore(st)
    mem.add("User wants to build a personal AI assistant", "goal")
    cards, au = CardStore(st), Audit(st)
    led = Ledger(st)
    brain = IdleBrain(st, cards, mem, ps, llm or LLM(), Budgets(st, led), au, clock=clock, rng=random.Random(1))
    if last_chat_minutes_ago is not None:
        sid = st.create_session()
        mid = st.add_chat(sid, "user", "text", "hello there this is my last message")
        ts = (clock() - datetime.timedelta(minutes=last_chat_minutes_ago)).isoformat()
        st.conn.execute("update chat_message set ts=? where id=?", (ts, mid))
        st.conn.commit()
    return brain, clock, st, cards


def test_creates_idea_card_when_idle_within_active_hours(tmp_path):
    b, clock, st, cards = mk(tmp_path)
    cid = b.tick()
    c = cards.get(cid)
    assert c["kind"] == "idea" and c["title"] == "Try a small RAG demo" and c["category"] == "AI agents" and c["tier"] == "local"
    assert "AI agents" in b.llm.prompts[0] and "personal AI assistant" in b.llm.prompts[0]


@pytest.mark.parametrize("label,kw,t", [
    ("recent chat", dict(last_chat_minutes_ago=10), None),
    ("night", {}, at(2)),
    ("late evening", {}, at(22)),
])
def test_no_idea_when_busy_or_outside_hours(tmp_path, label, kw, t):
    b, clock, st, cards = mk(tmp_path, t=t, **kw)
    assert b.tick() is None and cards.list() == []


def test_active_task_counts_as_activity(tmp_path):
    b, clock, st, cards = mk(tmp_path)
    st.create_task("web", "me", "do something")  # queued/in-progress task = busy
    assert b.tick() is None


def test_daily_cap_and_min_gap(tmp_path):
    b, clock, st, cards = mk(tmp_path)
    st.set_setting("idle.max_per_day", 2)
    assert b.tick() is not None
    clock.t += datetime.timedelta(minutes=30)
    assert b.tick() is None  # gap 60 min not reached
    clock.t += datetime.timedelta(minutes=40)
    assert b.tick() is not None
    clock.t += datetime.timedelta(minutes=90)
    assert b.tick() is None  # daily cap reached
    assert len(cards.list(kind="idea")) == 2


def test_disabled_and_budget_stop(tmp_path):
    b, clock, st, cards = mk(tmp_path)
    st.set_setting("idle.enabled", False)
    assert b.tick() is None
    st.set_setting("idle.enabled", True)
    b.budgets.set(daily=10, monthly=10)
    b.budgets.ledger.record("claude", "m", "r", 500, 0, external=True)
    assert b.tick() is None  # budget stop: stay quiet


def test_llm_failure_or_bad_json_is_quiet(tmp_path):
    b, clock, st, cards = mk(tmp_path, llm=LLM(fail=ProviderDown("down")))
    assert b.tick() is None
    b2, clock2, st2, cards2 = mk(tmp_path / "x" if False else tmp_path, llm=LLM(out="not json"))
    assert b2.tick() is None
    assert Audit(st).query(action="idle.idea", outcome="fail")


def test_feedback_moves_topic_weights(tmp_path):
    b, clock, st, cards = mk(tmp_path)
    cid = b.tick()
    w0 = b.weights().get("ai agents", 1.0)
    b.feedback(cards.get(cid), "dismiss")
    assert b.weights()["ai agents"] < w0
    b.feedback(cards.get(cid), "star")
    b.feedback(cards.get(cid), "star")
    assert b.weights()["ai agents"] > 0.6
    for _ in range(30):
        b.feedback(cards.get(cid), "dismiss")
    assert b.weights()["ai agents"] >= 0.1  # floor: a topic is never fully erased


def test_low_weight_topic_is_rarely_chosen(tmp_path):
    b, clock, st, cards = mk(tmp_path)
    for _ in range(12):
        b.feedback({"kind": "idea", "category": "cricket"}, "dismiss")
    picks = [b.pick_topic() for _ in range(200)]
    assert picks.count("cricket") < 40


async def test_idle_ideas_are_off_by_default(tmp_path):
    """PO-65 (ADR-015): ideas come from the explorer's fresh signals; the old idle ideas from recent chat topics are opt-in."""
    from kai.idle import DEFAULTS
    assert DEFAULTS["enabled"] is False
