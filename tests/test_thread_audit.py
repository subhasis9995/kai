"""PTR-13 (THR-7): user erase with tombstones, JSON/Markdown export with the chain, and the per-thread cost tag on usage rows."""
import json

import pytest

from kai import log as _log
from kai.audit import Audit
from kai.errors import NotFound, Validation
from kai.store import Store
from kai.threads import chain
from kai.threads.store import ThreadStore
from kai.usage import Ledger


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "a.db")


@pytest.fixture
def ledger(st):
    return Ledger(st)


@pytest.fixture
def ts(st, ledger):
    return ThreadStore(st, Audit(st), ledger=ledger)


def _audit_rows(st, action):
    return [dict(r) for r in st.conn.execute("select * from audit where action=?", (action,)).fetchall()]


# ---- erase ---------------------------------------------------------------------------------------------------------------------

def test_erase_one_entry_tombstones_its_text_and_keeps_the_chain_valid(st, ts):
    t = ts.create("Secrets", "my bank pin is 1234")
    e = ts.add_entry(t["id"], "read", "second thought about the pin")
    out = ts.erase(t["id"], entry_id=e["id"])
    texts = {x["id"]: x["text"] for x in ts.entries(t["id"])}
    assert texts[e["id"]] == chain.ERASED and "pin is 1234" in texts[ts.entries(t["id"])[0]["id"]]       # only that entry
    assert out["erased"] == 1 and ts.verify(t["id"])["ok"]
    marker = ts.entries(t["id"], kind="erased")
    assert len(marker) == 1 and marker[0]["refs"] == {"entry": e["id"]} and "pin" not in marker[0]["text"]
    assert marker[0]["author"] == "user"


def test_erase_the_whole_thread_blanks_every_text_and_its_note_facet(st, ts):
    t = ts.create("Private plan", "details about the plan", urls=["https://x.org/secret"], tags=["x"])
    ts.add_entry(t["id"], "read", "more details")
    out = ts.erase(t["id"])
    assert out["erased"] == 2 and ts.verify(t["id"])["ok"]
    assert {e["text"] for e in ts.entries(t["id"]) if e["kind"] != "erased"} == {chain.ERASED}
    n = ts.note(t["id"])
    assert n["body"] == "" and n["urls"] == [] and n["title"] == chain.ERASED and ts.get(t["id"])["title"] == chain.ERASED
    assert ts.list(query="plan") == []                                                                  # search no longer finds it
    assert len(ts.entries(t["id"], kind="erased")) == 1 and ts.entries(t["id"], kind="erased")[0]["refs"] == {"scope": "thread", "entries": 2}


def test_erasing_twice_does_nothing_more(st, ts):
    t = ts.create("x", "text")
    ts.erase(t["id"])
    n = len(ts.entries(t["id"]))
    assert ts.erase(t["id"])["erased"] == 0 and len(ts.entries(t["id"])) == n
    e = ts.entries(t["id"])[0]
    assert ts.erase(t["id"], entry_id=e["id"])["erased"] == 0 and len(ts.entries(t["id"])) == n


def test_erase_is_user_only_and_the_entry_must_belong_to_the_thread(st, ts):
    a, b = ts.create("A", "aaa"), ts.create("B", "bbb")
    with pytest.raises(Validation):
        ts.erase(a["id"], actor="routine")
    with pytest.raises(Validation):
        ts.erase(a["id"], actor="user", author="kai")
    with pytest.raises(NotFound):
        ts.erase(a["id"], entry_id=ts.entries(b["id"])[0]["id"])
    assert ts.entries(a["id"])[0]["text"] == "aaa"


def test_erase_is_audited_without_content(st, ts):
    t = ts.create("Hidden", "very private words")
    ts.erase(t["id"], origin="button")
    rows = _audit_rows(st, "thread.erase")
    assert len(rows) == 1 and rows[0]["target"] == t["ref_label"] and "private" not in json.dumps(rows[0])


def test_tampering_after_an_erase_is_still_detected(st, ts):
    t = ts.create("x", "one")
    ts.add_entry(t["id"], "read", "two")
    ts.erase(t["id"])
    with st.conn:
        st.conn.execute("drop trigger thread_entry_frozen")
        st.conn.execute("update thread_entry set actor='someone' where thread_id=? and kind='capture'", (t["id"],))
    assert not ts.verify(t["id"])["ok"]


# ---- export --------------------------------------------------------------------------------------------------------------------

def test_json_export_has_the_whole_timeline_the_facets_and_the_chain(st, ts):
    t = ts.create("Learn Rust", "async and tokio", tags=["rust"], session="chat-1")
    ts.transition(t["id"], "pursue", outcome="Ship a service")
    out = ts.export(t["id"], "json", origin="button")
    assert out["format"] == "json" and out["filename"].startswith("T-1") and out["filename"].endswith(".json")
    doc = json.loads(out["content"])
    assert doc["thread"]["ref_label"] == "T-1" and doc["thread"]["stage"] == "pursued"
    assert doc["note"]["tags"] == ["rust"] and doc["chain"]["ok"] is True and doc["chain"]["entries"] == len(doc["entries"])
    assert [e["kind"] for e in doc["entries"]][0] == "capture" and all("hash" in e and "prev_hash" in e for e in doc["entries"])
    assert doc["conversations"][0]["session"] == "chat-1"


def test_markdown_export_reads_as_a_document_and_shows_the_chain_status(st, ts):
    t = ts.create("Read KIP-429", "cooperative rebalancing")
    ts.add_entry(t["id"], "read", "it lands in Kafka 2.4")
    md = ts.export(t["id"], "markdown")
    assert md["filename"].endswith(".md")
    body = md["content"]
    assert body.startswith("# T-1 Read KIP-429") and "cooperative rebalancing" in body and "it lands in Kafka 2.4" in body
    assert "capture" in body and "Chain: verified" in body


def test_an_export_after_an_erase_shows_tombstones_not_the_text(st, ts):
    t = ts.create("x", "classified words")
    ts.erase(t["id"])
    for fmt in ("json", "markdown"):
        assert "classified words" not in ts.export(t["id"], fmt)["content"]


def test_export_is_audited_with_format_and_count_only(st, ts):
    t = ts.create("x", "words")
    ts.export(t["id"], "json")
    ts.export(t["id"], "markdown")
    rows = _audit_rows(st, "thread.export")
    assert len(rows) == 2 and all("words" not in json.dumps(r) for r in rows)
    with pytest.raises(Validation):
        ts.export(t["id"], "pdf")


# ---- cost tag ------------------------------------------------------------------------------------------------------------------

def test_usage_rows_can_carry_a_thread_ref(st, ledger):
    ledger.record("claude", "m", "plan", 100, 50, external=True, cost_usd=0.02, thread="T-3")
    ledger.record("ollama", "m", "triage", 10, 5, thread="T-3")
    ledger.record("claude", "m", "plan", 7, 7, external=True, cost_usd=0.5)
    r = ledger.by_thread("T-3")
    assert (r["ext_tokens"], r["local_tokens"], r["calls"]) == (150, 15, 2) and r["cost_usd"] == pytest.approx(0.02)
    assert ledger.by_thread("T-9")["calls"] == 0


def test_the_current_thread_is_read_from_the_context_when_not_given(st, ledger):
    tok = _log.set_thread("T-5")
    try:
        ledger.record("claude", "m", "plan", 1, 1, external=True)
    finally:
        _log.reset_thread(tok)
    ledger.record("claude", "m", "plan", 1, 1, external=True)
    assert ledger.by_thread("T-5")["calls"] == 1


def test_thread_cost_through_the_store_with_a_window(st, ts, ledger):
    t = ts.create("x")
    ledger.record("claude", "m", "plan", 10, 10, external=True, cost_usd=0.1, thread=t["ref_label"])
    c = ts.cost(t["id"], days=7)
    assert c["ext_tokens"] == 20 and c["cost_usd"] == pytest.approx(0.1) and c["ref"] == "T-1"


def test_cost_without_a_ledger_is_zero(st):
    plain = ThreadStore(st, Audit(st))
    t = plain.create("x")
    assert plain.cost(t["id"])["calls"] == 0
