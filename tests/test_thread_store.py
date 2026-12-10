"""PTR-11 (THR-1..3, THR-7, THR-8): ThreadStore - create, read, list, the lifecycle state machine, rev conflicts, the timeline, conversations, audit."""
import threading

import pytest

from kai.audit import Audit
from kai.errors import Conflict, NotFound, Validation
from kai.store import Store
from kai.threads.store import ThreadStore


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "ts.db")


@pytest.fixture
def ts(st):
    return ThreadStore(st, Audit(st))


def _kinds(ts, key):
    return [e["kind"] for e in ts.entries(key)]


# ---- create and address ------------------------------------------------------------------------------------------------------

def test_create_makes_a_capture_entry_and_short_refs(ts):
    a = ts.create("Learn async Rust", "tokio and futures", origin="chat", session="chat-1", refs={"source": "chat"})
    b = ts.create("Kafka KIP-429")
    assert (a["ref"], b["ref"], a["ref_label"]) == (1, 2, "T-1")
    assert (a["stage"], a["state"], a["resolution"], a["rev"], a["private"]) == ("captured", "open", "", 1, False)
    e = ts.entries(a["id"])
    assert [(x["kind"], x["author"], x["text"], x["session"]) for x in e] == [("capture", "user", "tokio and futures", "chat-1")]
    assert ts.conversations(a["id"]) and ts.conversations(a["id"])[0]["role"] == "owner"
    assert ts.entries(b["id"])[0]["text"] == "Kafka KIP-429"            # no text -> the title is the capture


def test_a_thread_is_found_by_id_or_any_ref_form(ts):
    t = ts.create("x")
    for key in (t["id"], "T-1", "t1", "t-1", "1", 1):
        assert ts.get(key)["id"] == t["id"], key
    with pytest.raises(NotFound):
        ts.get("T-99")
    with pytest.raises(NotFound):
        ts.get("th_nope")


def test_create_validates(ts):
    for kw in ({"title": ""}, {"title": "   "}, {"title": "x" * 201}, {"title": "ok", "stage": "weird"}, {"title": "ok", "author": "bot"},
               {"title": "ok", "text": "y" * 20_001}):
        with pytest.raises(Validation):
            ts.create(**kw)
    with pytest.raises(NotFound):
        ts.create("child", parent_id="th_missing")


def test_refs_stay_unique_under_concurrent_creates(st):
    ts = ThreadStore(st)
    refs = []

    def work():
        refs.extend(ts.create(f"t{i}")["ref"] for i in range(10))
    workers = [threading.Thread(target=work) for _ in range(8)]
    [w.start() for w in workers]
    [w.join() for w in workers]
    assert sorted(refs) == list(range(1, 81))


# ---- the lifecycle ---------------------------------------------------------------------------------------------------------------

def _state(ts, key):
    t = ts.get(key)
    return (t["stage"], t["state"], t["resolution"])


def test_the_happy_path_and_every_transition_writes_one_state_entry(ts):
    t = ts.create("Learn Rust")
    steps = [("shape", {}, ("shaped", "open", "")), ("pursue", {}, ("pursued", "open", "")), ("park", {}, ("pursued", "parked", "")),
             ("unpark", {}, ("pursued", "open", "")), ("resolve", {"resolution": "done"}, ("pursued", "resolved", "done")),
             ("reopen", {}, ("pursued", "open", "")), ("stop", {}, ("shaped", "open", ""))]
    for n, (action, kw, want) in enumerate(steps, 1):
        ts.transition(t["id"], action, **kw)
        assert _state(ts, t["id"]) == want
        assert _kinds(ts, t["id"]).count("state") == n
    assert ts.get(t["id"])["rev"] == 1 + len(steps)
    assert ts.verify(t["id"])["ok"]


def test_pursue_works_straight_from_captured_and_resolved_at_is_set_and_cleared(ts):
    t = ts.create("Learn Rust")
    ts.transition(t["id"], "pursue")
    assert _state(ts, t["id"]) == ("pursued", "open", "")
    r = ts.transition(t["id"], "resolve", resolution="kept")
    assert r["resolved_at"] and r["resolution"] == "kept"
    assert ts.transition(t["id"], "reopen")["resolved_at"] == ""


@pytest.mark.parametrize("setup,action,kw", [
    ([], "stop", {}),                                             # captured thread is not pursued
    ([], "resolve", {}),                                          # resolve needs a resolution
    ([], "resolve", {"resolution": "finished"}),                  # and a known one
    ([("resolve", {"resolution": "done"})], "park", {}),
    ([("resolve", {"resolution": "done"})], "unpark", {}),
    ([("resolve", {"resolution": "done"})], "pursue", {}),
    ([("park", {})], "reopen", {}),
    ([], "explode", {}),
])
def test_invalid_transitions_are_refused_and_change_nothing(ts, setup, action, kw):
    t = ts.create("x")
    for a, k in setup:
        ts.transition(t["id"], a, **k)
    before, n = ts.get(t["id"]), len(ts.entries(t["id"]))
    with pytest.raises(Validation):
        ts.transition(t["id"], action, **kw)
    assert ts.get(t["id"]) == before and len(ts.entries(t["id"])) == n


def test_asking_for_the_state_a_thread_is_already_in_is_a_no_op(ts):
    t = ts.create("x")
    ts.transition(t["id"], "park")
    rev, n = ts.get(t["id"])["rev"], len(ts.entries(t["id"]))
    ts.transition(t["id"], "park")                                # a retried request
    ts.transition(t["id"], "shape")
    ts.transition(t["id"], "shape")
    assert len(ts.entries(t["id"])) == n + 1 and ts.get(t["id"])["rev"] == rev + 1
    assert _state(ts, ts.create("y")["id"]) == ("captured", "open", "")
    assert ts.transition(ts.create("z")["id"], "reopen")["state"] == "open"


def test_state_entry_records_who_what_and_how_to_undo(ts):
    t = ts.create("x")
    ts.transition(t["id"], "pursue", author="kai", actor="routine", origin="proactive", session="s9", note="you said so")
    e = ts.entries(t["id"], kind="state")[0]
    assert (e["author"], e["actor"], e["origin"], e["session"]) == ("kai", "routine", "proactive", "s9")
    assert e["refs"] == {"action": "pursue", "from": ["captured", "open", ""], "to": ["pursued", "open", ""]}
    assert e["undo"] == {"restore": {"stage": "captured", "state": "open", "resolution": ""}} and "you said so" in e["text"]


# ---- revisions -------------------------------------------------------------------------------------------------------------------

def test_a_stale_revision_conflicts_and_a_current_one_passes(ts):
    t = ts.create("x")
    ts.transition(t["id"], "park", expected_rev=1)                # rev 1 -> 2
    with pytest.raises(Conflict):
        ts.transition(t["id"], "unpark", expected_rev=1)
    with pytest.raises(Conflict):
        ts.update(t["id"], title="new", expected_rev=1)
    assert ts.update(t["id"], title="new", expected_rev=2)["rev"] == 3


def test_adding_an_entry_does_not_bump_the_revision(ts):
    t = ts.create("x")
    ts.add_entry(t["id"], "capture", "more thoughts")
    assert ts.get(t["id"])["rev"] == 1
    ts.transition(t["id"], "park", expected_rev=1)                # a chat capture in between never causes a conflict


# ---- update ---------------------------------------------------------------------------------------------------------------------------

def test_update_records_before_and_after_and_can_be_undone_by_entry(ts):
    t = ts.create("Old title")
    u = ts.update(t["id"], title="New title", private=True)
    assert (u["title"], u["private"], u["rev"]) == ("New title", True, 2)
    edits = ts.entries(t["id"], kind="edit")
    assert {e["refs"]["field"]: (e["refs"]["before"], e["refs"]["after"]) for e in edits} == {"title": ("Old title", "New title"), "private": (False, True)}
    assert all(e["undo"] and "set" in e["undo"] for e in edits)


def test_update_without_a_change_writes_nothing(ts):
    t = ts.create("same")
    ts.update(t["id"], title="same", private=False)
    assert ts.get(t["id"])["rev"] == 1 and _kinds(ts, t["id"]) == ["capture"]


def test_update_rejects_bad_titles_and_parent_cycles(ts):
    a, b = ts.create("a"), ts.create("b")
    with pytest.raises(Validation):
        ts.update(a["id"], title="  ")
    ts.update(b["id"], parent_id=a["id"])
    assert ts.get(b["id"])["parent_id"] == a["id"] and [t["id"] for t in ts.list(parent_id=a["id"])] == [b["id"]]
    for bad in (a["id"], b["id"]):                                 # itself, or a descendant
        with pytest.raises(Validation):
            ts.update(a["id"], parent_id=bad)
    assert ts.update(b["id"], parent_id="")["parent_id"] == ""
    assert ts.update(b["id"], parent_id="T-1")["parent_id"] == a["id"]   # a ref works as a parent key


# ---- list, search, counts -------------------------------------------------------------------------------------------------------

def test_list_hides_resolved_by_default_and_filters(ts):
    a, b, c = ts.create("Rust async"), ts.create("Kafka"), ts.create("Marathon")
    ts.transition(b["id"], "resolve", resolution="done")
    ts.transition(c["id"], "pursue")
    assert {t["title"] for t in ts.list()} == {"Rust async", "Marathon"}
    assert {t["title"] for t in ts.list(include_resolved=True)} == {"Rust async", "Kafka", "Marathon"}
    assert [t["title"] for t in ts.list(state="resolved")] == ["Kafka"]
    assert [t["title"] for t in ts.list(stage="pursued")] == ["Marathon"]
    assert len(ts.list(limit=1)) == 1 and a["ref"] == 1


def test_list_searches_titles_and_captured_text_and_orders_by_activity(ts):
    a = ts.create("First", "talks about tokio runtime")
    ts.create("Second")
    assert [t["title"] for t in ts.list(query="tokio")] == ["First"]
    assert [t["title"] for t in ts.list(query="second")] == ["Second"]
    assert [t["title"] for t in ts.list()][0] == "Second"
    ts.add_entry(a["id"], "move", "did something", author="kai")
    assert [t["title"] for t in ts.list()][0] == "First"


def test_counts(ts):
    ts.transition(ts.create("a")["id"], "pursue")
    ts.transition(ts.create("b")["id"], "park")
    ts.transition(ts.create("c")["id"], "resolve", resolution="kept")
    c = ts.counts()
    assert c["state"] == {"open": 1, "parked": 1, "resolved": 1} and c["stage"] == {"captured": 1, "shaped": 0, "pursued": 1}


# ---- the timeline ---------------------------------------------------------------------------------------------------------------

def test_add_entry_validates_and_keeps_the_chain_valid(ts):
    t = ts.create("x")
    for kw in ({"kind": "gossip"}, {"kind": "move", "author": "bot"}, {"kind": "move", "text": "y" * 20_001}):
        with pytest.raises(Validation):
            ts.add_entry(t["id"], **kw)
    e = ts.add_entry(t["id"], "move", "researched options", author="kai", run_id="run-7", cost=0.02, refs={"url": "https://x"}, undo={"x": 1})
    assert e["hash"] and ts.entries(t["id"], kind="move")[0]["refs"] == {"url": "https://x"}
    assert ts.entries(t["id"], kind="move")[0]["undo"] == {"x": 1}
    assert [x["kind"] for x in ts.entries(t["id"], after_id=e["id"] - 1)] == ["move"]
    assert ts.verify(t["id"])["ok"]


def test_every_kind_of_change_keeps_one_valid_chain(ts):
    t = ts.create("x", "hello")
    ts.transition(t["id"], "shape", author="kai")
    ts.update(t["id"], title="y")
    ts.add_entry(t["id"], "ask", "which?", author="kai")
    ts.add_entry(t["id"], "answer", "this one")
    ts.transition(t["id"], "resolve", resolution="done")
    assert ts.verify(t["id"]) == {"ok": True, "entries": 6, "broken_at": None, "reason": ""}


# ---- conversations (many chats per thread, many threads per chat) -----------------------------------------------------------

def test_many_chats_per_thread_and_many_threads_per_chat(ts):
    a, b = ts.create("A", session="chat-1"), ts.create("B")
    ts.bind(b["id"], "chat-1", "focus", primary=True)
    ts.bind(a["id"], "chat-2", "focus")
    ts.add_entry(a["id"], "capture", "also in chat 3", session="chat-3")          # a mention is bound automatically
    assert [(c["session"], c["role"]) for c in ts.conversations(a["id"])] == [("chat-1", "owner"), ("chat-2", "focus"), ("chat-3", "mention")]
    held = ts.threads_of_session("chat-1")
    assert [t["title"] for t in held] == ["B", "A"] and held[0]["conv_primary"] and held[0]["conv_role"] == "focus"
    ts.unbind(a["id"], "chat-1")
    assert [t["title"] for t in ts.threads_of_session("chat-1")] == ["B"]
    assert [t["title"] for t in ts.threads_of_session("chat-1", active_only=False)] == ["B", "A"]


def test_a_thread_has_one_owner_chat_and_binding_validates(ts):
    t = ts.create("A", session="chat-1")
    ts.bind(t["id"], "chat-1", "owner")                           # same owner again is fine
    with pytest.raises(Validation):
        ts.bind(t["id"], "chat-2", "owner")
    for args in (("", "focus"), ("chat-2", "boss")):
        with pytest.raises(Validation):
            ts.bind(t["id"], *args)


# ---- audit -------------------------------------------------------------------------------------------------------------------------

def test_every_mutation_writes_a_metadata_only_audit_row(st, ts):
    t = ts.create("secret plan: buy the island", "details I do not want in the audit log")
    ts.transition(t["id"], "pursue")
    ts.update(t["id"], title="a new secret title")
    rows = Audit(st).query()
    by = {r["action"]: r for r in rows}
    assert {"thread.create", "thread.state", "thread.edit"} <= set(by)
    assert all(r["target"] == "T-1" for r in rows if r["action"].startswith("thread."))
    dump = str(rows)
    assert "island" not in dump and "secret" not in dump and "details" not in dump           # A-X3: never content
    assert by["thread.state"]["meta"] == {"action": "pursue", "to": "pursued/open"}


def test_no_audit_object_is_fine(st):
    assert ThreadStore(st).create("x")["ref"] == 1
