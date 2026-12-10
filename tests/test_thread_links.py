"""PTR-22 (THR-4): the store pieces the `thread_*` tools stand on - an offered action waiting for a yes, links, merge, and job lookup."""
import pytest

from kai.audit import Audit
from kai.errors import NotFound, Validation
from kai.store import Store
from kai.threads.store import ThreadStore


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "l.db")


@pytest.fixture
def ts(st):
    return ThreadStore(st, Audit(st))


def test_an_offered_action_waits_in_the_thread_and_clears_on_start(st, ts):
    t = ts.create("Kafka KIP-429", "cooperative rebalancing")
    ts.set_pending(t["id"], "study", "Want me to build a study course on it?")
    assert ts.get(t["id"])["pending"] == "study"
    e = ts.entries(t["id"], kind="offer")[0]
    assert e["refs"]["action"] == "study" and e["author"] == "kai"
    ts.set_job_link(t["id"], "course_1", "study")
    assert ts.get(t["id"])["pending"] == ""
    ts.set_pending(t["id"], "")                                                         # clearing writes nothing
    assert len(ts.entries(t["id"], kind="offer")) == 1


def test_pending_rejects_unknown_actions(ts):
    t = ts.create("x")
    with pytest.raises(Validation):
        ts.set_pending(t["id"], "format the disk")


def test_a_link_is_a_timeline_entry_and_reaches_the_goal_facet_when_there_is_one(st, ts):
    a, b = ts.create("Learn Rust"), ts.create("Rust CLI idea")
    out = ts.link(b["id"], "thread", a["id"])
    assert out["kind"] == "thread" and out["ref"] == "T-1"
    assert ts.entries(b["id"], kind="link")[0]["refs"] == {"kind": "thread", "ref": "T-1", "rel": "about"}
    ts.transition(a["id"], "pursue")
    ts.link(a["id"], "routine", "7")
    assert [(x["kind"], x["ref"]) for x in ts.goals.get(ts.get(a["id"])["facets"]["goal"])["links"]] == [("routine", "7")]
    assert st.conn.execute("select count(*) n from goal_link").fetchone()["n"] == 1


def test_linking_twice_changes_nothing_and_bad_links_are_refused(ts):
    a, b = ts.create("A"), ts.create("B")
    ts.link(a["id"], "thread", b["id"])
    n = len(ts.entries(a["id"]))
    ts.link(a["id"], "thread", "T-2")
    assert len(ts.entries(a["id"])) == n
    for kind, ref in (("galaxy", "1"), ("thread", "T-99"), ("thread", "T-1"), ("task", "")):
        with pytest.raises((Validation, NotFound)):
            ts.link(a["id"], kind, ref)


def test_merge_moves_the_users_text_and_closes_the_source(st, ts):
    a = ts.create("Rust lifetimes", "borrowing is confusing", urls=["https://a.org"], tags=["rust"])
    b = ts.create("Lifetimes again", "elision rules", urls=["https://b.org"], tags=["learning"])
    out = ts.merge(b["id"], a["id"])
    note = ts.note(a["id"])
    assert "borrowing is confusing" in note["body"] and "elision rules" in note["body"] and "T-2" in note["body"]
    assert note["urls"] == ["https://a.org", "https://b.org"] and sorted(note["tags"]) == ["learning", "rust"]
    assert out["into"] == "T-1" and out["source"] == "T-2"
    src = ts.get(b["id"])
    assert (src["state"], src["resolution"]) == ("resolved", "dropped")
    assert ts.entries(b["id"], kind="link")[0]["refs"] == {"merged_into": "T-1"}
    assert {"merged_from": "T-2"} in [e["refs"] for e in ts.entries(a["id"], kind="link")]
    assert ts.verify(a["id"])["ok"] and ts.verify(b["id"])["ok"]


def test_merge_refuses_nonsense(ts):
    a, b = ts.create("A", "a"), ts.create("B", "b")
    with pytest.raises(Validation):
        ts.merge(a["id"], a["id"])
    ts.merge(b["id"], a["id"])
    with pytest.raises(Validation):
        ts.merge(b["id"], a["id"])                                                     # the source is already closed
    with pytest.raises(Validation):
        ts.merge(a["id"], b["id"])                                                     # and so cannot receive


def test_find_a_thread_by_its_job_or_its_note(st, ts):
    t = ts.create("Write the blog")
    ts.set_job_link(t["id"], "blog_5", "blog")
    assert ts.find_by_job("blog_5")["id"] == t["id"] and ts.find_by_job("nope") is None and ts.find_by_job("") is None
    nid = ts.get(t["id"])["facets"]["note"]
    assert ts.thread_for_note(nid) == t["id"] and ts.thread_for_note("note_unknown") == ""
