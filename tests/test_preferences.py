"""PD-72 / DB-L4: preference proposals from feedback - cards, never silently applied."""
import pytest

from kai.cards import CardStore
from kai.errors import NotFound
from kai.feedback import FeedbackStore
from kai.preferences import PreferenceModel
from kai.profile import ProfileStore
from kai.store import Store


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    prof, cards, fb = ProfileStore(st), CardStore(st), FeedbackStore(st)
    prof.update({"topics": ["local", "politics"], "tone": "warm"})
    return st, prof, cards, fb, PreferenceModel(st, prof, cards, fb)


def card(cards, cat, i):
    return cards.upsert(uid=f"u{cat}{i}", day="2026-10-07", kind="news", category=cat, title=f"{cat} {i}", body="b")


def test_liked_topic_becomes_a_proposal_profile_unchanged(env):
    st, prof, cards, fb, pm = env
    for i in range(3):
        fb.add("card", str(card(cards, "tech", i)), "up")
    made = pm.propose()
    assert [(p["field"], p["change"]) for p in made] == [("topics", {"add": "tech"})]
    assert prof.get().topics == ["local", "politics"]                     # untouched until accepted
    cs = cards.list(category="preference")
    assert len(cs) == 1 and "tech" in cs[0]["title"].lower()


def test_disliked_topic_proposes_removal(env):
    st, prof, cards, fb, pm = env
    for i in range(3):
        fb.add("card", str(card(cards, "politics", i)), "down")
    assert [(p["field"], p["change"]) for p in pm.propose()] == [("topics", {"remove": "politics"})]


def test_too_long_notes_propose_concise_tone(env):
    st, prof, cards, fb, pm = env
    for i in range(3):
        fb.add("answer", str(i), "down", note="way too long, shorten it")
    ps = pm.propose()
    assert any(p["field"] == "tone" for p in ps)


def test_not_enough_signal_no_proposal_and_rerun_dedupes(env):
    st, prof, cards, fb, pm = env
    fb.add("card", str(card(cards, "tech", 0)), "up")
    assert pm.propose() == []
    for i in range(1, 3):
        fb.add("card", str(card(cards, "tech", i)), "up")
    assert len(pm.propose()) == 1 and pm.propose() == []                  # same pending proposal is not repeated


def test_accept_applies_decline_does_not(env):
    st, prof, cards, fb, pm = env
    for i in range(3):
        fb.add("card", str(card(cards, "tech", i)), "up")
    pid = pm.propose()[0]["id"]
    pm.accept(pid)
    assert "tech" in prof.get().topics and pm.get(pid)["status"] == "accepted"
    for i in range(3):
        fb.add("card", str(card(cards, "politics", i)), "down")
    pid2 = pm.propose()[0]["id"]
    pm.decline(pid2)
    assert pm.get(pid2)["status"] == "declined"
    assert pm.propose() == []                                              # a declined suggestion is not nagged again
    with pytest.raises(NotFound):
        pm.get(999)
