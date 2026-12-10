"""Reading, matching and resolving captures (PTR-30..32)."""
import pytest

from kai.audit import Audit
from kai.store import Store
from kai.threads import match
from kai.threads.store import ThreadStore
from kai.threads.triage import Triager, parse_read, read_text


@pytest.fixture
def ts(tmp_path):
    st = Store(tmp_path / "d.db")
    return ThreadStore(st, Audit(st))


@pytest.mark.parametrize("text,intent", [
    ("ok thanks", "noise"),
    ("buy milk tomorrow", "do"),
    ("I want to learn async Rust", "learn"),
    ("my goal is to run a marathon", "track"),
    ("should I choose between Postgres or MySQL for the app", "decide"),
    ("https://kafka.apache.org/documentation", "reference"),
    ("My sister Priya lives in Pune", "remember"),
    ("আমি Rust শিখতে চাই", "learn"),
    ("আমার লক্ষ্য ম্যারাথন দৌড়ানো", "track"),
])
def test_rules_read_the_intent(text, intent):
    assert read_text(text)["intent"] == intent


def test_read_extracts_links_dates_and_entities():
    r = read_text("Meet Priya Sharma about Kafka tomorrow https://kafka.apache.org/docs")
    assert r["urls"] == ["https://kafka.apache.org/docs"] and r["dates"] and "kafka.apache.org" in r["entities"]
    assert any("Priya" in e for e in r["entities"])


def test_model_json_is_repaired_or_refused():
    assert parse_read('```json\n{"intent": "learn", "entities": ["Rust"], "summary": "async Rust"}\n```')["intent"] == "learn"
    assert parse_read('Sure! {"intent": "do", "summary": "x"} hope that helps')["intent"] == "do"
    assert parse_read('{"intent": "banana"}') is None and parse_read("no json") is None


async def test_bad_json_twice_escalates_to_the_strong_model_then_falls_back_to_rules(ts):
    seen = []

    async def weak(kind, prompt):
        seen.append("weak")
        return "not json"

    async def strong(kind, prompt):
        seen.append("strong")
        return '{"intent": "learn", "entities": ["Rust"], "summary": "async Rust"}'

    r = await Triager(ts, llm=weak, strong=strong).read("something about Rust")
    assert seen == ["weak", "weak", "strong"] and r["by"] == "strong" and r["intent"] == "learn"

    async def dead(kind, prompt):
        raise RuntimeError("down")
    assert (await Triager(ts, llm=dead, strong=dead).read("buy milk"))["by"] == "rules"


def test_matching_tiers_urls_and_focus(ts):
    a = ts.create("Learn async Rust", "Learn async Rust with tokio", urls=["https://tokio.rs"])
    ts.create("Plan the Goa trip")
    read = read_text("learn async Rust tokio runtime")
    top = match.best(ts, read)[0]
    assert top["ref"] == "T-1" and top["score"] >= match.SUGGEST
    assert match.best(ts, read_text("buy a new laptop charger")) == []
    assert match.score(ts, ts.get(a["id"]), {"summary": "x", "entities": [], "urls": ["https://tokio.rs"]}) == 1.0
    plain = match.score(ts, ts.get(a["id"]), read_text("async stuff"))
    assert match.score(ts, ts.get(a["id"]), read_text("async stuff"), focus=("T-1",)) > plain


async def test_close_capture_is_appended_with_undo_and_a_new_one_is_its_own_thread(ts):
    tr = Triager(ts)
    reply, meta = await tr.capture("Learn async Rust with tokio", session="s1")
    assert meta["triage"]["added"] is False and "Read it as **learn**" in reply
    reply, meta = await tr.capture("learn async Rust with tokio runtime basics", session="s1")
    assert meta["triage"]["added"] is True and meta["ref"] == "T-1" and "Added to T-1" in reply
    assert len(ts.list()) == 1 and sum(e["kind"] == "capture" for e in ts.entries("T-1")) == 2
    assert "Removed the capture" in tr.undo("T-1")
    assert sum(e["kind"] == "capture" and e["text"] != "[erased]" for e in ts.entries("T-1")) == 1
    assert ts.verify("T-1")["ok"]


async def test_middle_score_stays_separate_and_suggests_the_merge(ts):
    tr = Triager(ts)
    await tr.capture("Learn async Rust with tokio", session="s1")
    reply, meta = await tr.capture("Rust async tokio book", session="s1")
    assert meta["triage"]["added"] is False and meta["triage"].get("suggest", {}).get("ref") == "T-1" and "merge T-2 into T-1" in reply
    assert tr.undo("T-2").startswith("Dropped T-2") and ts.get("T-2")["resolution"] == "dropped"


async def test_intents_resolve_through_tools_with_receipts(ts):
    calls = []
    tr = Triager(ts, call=lambda name, args: calls.append((name, args)) or "ok")
    _, m = await tr.capture("My sister Priya lives in Pune", session="s1")
    assert calls[0][0] == "memory_promote" and m["triage"]["resolved"] == "Saved it to memory."
    _, m = await tr.capture("buy milk tomorrow", session="s1")
    assert calls[1][0] == "todo_add" and calls[1][1]["due"] and "to-do" in m["triage"]["resolved"]
    _, m = await tr.capture("ok thanks", session="s1")
    assert ts.get(m["triage"]["ref"])["state"] == "parked" and "noise" in m["triage"]["resolved"]
    tr.undo(m["triage"]["ref"])
    assert ts.get(m["triage"]["ref"])["resolution"] == "dropped"


async def test_a_do_capture_becomes_a_step_of_the_matching_pursued_thread(ts):
    t = ts.create("Launch the blog series")
    ts.transition(t["id"], "pursue", outcome="Launch the blog series")
    _, m = await Triager(ts).capture("write the first blog series post", session="s1")
    assert m["triage"]["resolved"].startswith("Added as a step of T-1")
    assert any("first blog series post" in s["title"] for s in ts.mandate.get("T-1")["steps"])


# ---- PTR-33 pursue flow and PTR-34 proposals ----------------------------------------------------------------------------------------
import datetime  # noqa: E402

from kai.threads import pursue as P  # noqa: E402
from kai.threads.proposals import Proposals  # noqa: E402


def test_pursue_draft_is_read_only_and_apply_writes_the_mandate(ts):
    t = ts.create("Learn async Rust")
    d = P.draft(ts, t["id"])
    assert d["autonomy"] == 2 and d["first_moves"][0].startswith("Find two") and ts.get("T-1")["stage"] == "captured"
    d["why"], d["done_when"].append({"text": "I shipped a small tokio service", "kind": "evidence"})
    m = P.apply(ts, "T-1", d)
    assert ts.get("T-1")["stage"] == "pursued" and m["autonomy"] == 2 and [s["origin"] for s in m["steps"]] == ["kai"] * 3
    assert {c["kind"] for c in m["criteria"]} == {"user", "evidence"}
    P.apply(ts, "T-1", d)                                       # idempotent: nothing is added twice
    assert len(ts.mandate.get("T-1")["steps"]) == 3
    with pytest.raises(Exception, match="autonomy"):
        P.apply(ts, "T-1", {**d, "autonomy": 9})


def test_propose_done_asks_once_and_a_yes_resolves(ts):
    t = ts.create("Learn async Rust")
    P.apply(ts, t["id"], P.draft(ts, t["id"]))
    ask = P.propose_done(ts, "T-1")
    assert ask["default_answer"] == "Not yet"
    with pytest.raises(Exception, match="already waiting"):
        P.propose_done(ts, "T-1")
    P.answer_ask(ts, "T-1", ask["id"], "Not yet")
    assert ts.get("T-1")["state"] == "open"
    ask2 = P.propose_done(ts, "T-1")
    P.answer_ask(ts, "T-1", ask2["id"], "Yes, it is done")
    assert ts.get("T-1")["state"] == "resolved" and ts.get("T-1")["resolution"] == "done"


def test_proposals_cluster_loose_threads_once_and_remember_a_decline(ts):
    now = datetime.datetime.now(datetime.UTC)
    for title in ("Read about Rust ownership", "Rust async book notes", "Try Rust tokio tutorial", "Plan the Goa trip"):
        ts.create(title)
    pr = Proposals(ts)
    [p] = pr.run(now)
    assert p["refs"] == ["T-1", "T-2", "T-3"] and "Pursue it?" in p["title"]
    assert pr.run(now) == []                                    # not made twice while open
    pr.decide(p["id"], False)
    assert pr.run(now) == []                                    # a decline is remembered for 60 days
    old = (now - datetime.timedelta(days=61)).isoformat()
    with ts.st.conn:
        ts.st.conn.execute("update thread_proposal set decided_at=? where id=?", (old, p["id"]))
    assert len(pr.run(now)) == 1


def test_accepting_a_proposal_creates_one_pursued_thread_linked_to_the_loose_ones(ts):
    for title in ("Rust ownership notes", "Rust async notes", "Rust tokio notes"):
        ts.create(title)
    pr = Proposals(ts)
    [p] = pr.run()
    out = pr.decide(p["id"], True)
    t = ts.get(out["thread"])
    assert t["stage"] == "pursued" and t["title"].startswith("Get on top of") and out["state"] == "accepted"
    assert sum(1 for e in ts.entries(t["id"]) if e["kind"] == "link") == 3
    with pytest.raises(Exception, match="already"):
        pr.decide(p["id"], True)
