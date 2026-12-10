"""PTR-10 (THR-2): thread tables and the append-only hash chain. (No migration: the real database held no notes or goals on 2026-12-02, so Threads start fresh.)"""
import sqlite3

import pytest

from kai.automation.goals import Goals
from kai.notes.store import NotesStore
from kai.store import Store
from kai.threads import chain
from kai.threads.schema import ensure_schema


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "t.db")


def _cols(st, table):
    return {r["name"] for r in st.conn.execute(f"pragma table_info({table})").fetchall()}


def _thread(st, title="Rust", stage="shaped"):
    ensure_schema(st)
    now = chain.now()
    with st.conn:
        st.conn.execute("insert into thread(id,ref,title,stage,created_at,updated_at,last_activity_at) values('th_a',1,?,?,?,?,?)", (title, stage, now, now, now))
    return "th_a"


# ---- schema ---------------------------------------------------------------------------------------------------------------

def test_schema_is_idempotent_and_adds_the_facet_column(st):
    NotesStore(st)
    Goals(st)
    ensure_schema(st)
    ensure_schema(st)
    assert {"id", "ref", "title", "stage", "state", "resolution", "private", "parent_id", "pending", "rev", "created_at", "updated_at",
            "last_activity_at", "resolved_at"} <= _cols(st, "thread")
    assert {"thread_id", "ts", "kind", "author", "actor", "origin", "session", "message_id", "text", "text_hash", "refs", "cost", "undo",
            "compressed", "prev_hash", "hash"} <= _cols(st, "thread_entry")
    assert {"thread_id", "session", "role", "since", "until", "is_primary"} <= _cols(st, "thread_conversation")
    assert "thread_id" in _cols(st, "note") and "thread_id" in _cols(st, "goal")


def test_schema_works_when_notes_and_goals_do_not_exist_yet(st):
    ensure_schema(st)
    assert "thread" in {r["name"] for r in st.conn.execute("select name from sqlite_master where type='table'").fetchall()}


def test_refs_are_unique(st):
    _thread(st)
    with pytest.raises(sqlite3.IntegrityError), st.conn:
        st.conn.execute("insert into thread(id,ref,title,created_at,updated_at,last_activity_at) values('th_b',1,'x','n','n','n')")


# ---- append-only chain ---------------------------------------------------------------------------------------------------------

def test_entries_chain_and_verify(st):
    ensure_schema(st)
    tid = _thread(st)
    with st.conn:
        a = chain.append(st.conn, tid, "capture", "learn async Rust", refs={"source": "chat"})
        b = chain.append(st.conn, tid, "read", "intent: learn", author="kai", actor="user", origin="chat", cost=0.01)
    assert a["prev_hash"] == chain.GENESIS and b["prev_hash"] == a["hash"]
    assert chain.verify(st.conn, tid) == {"ok": True, "entries": 2, "broken_at": None, "reason": ""}


def test_entries_cannot_be_deleted_or_rewritten(st):
    ensure_schema(st)
    tid = _thread(st)
    with st.conn:
        e = chain.append(st.conn, tid, "capture", "keep me")
    for sql in ("delete from thread_entry", "update thread_entry set kind='state'", "update thread_entry set hash='x'",
                "update thread_entry set cost=5", "update thread_entry set ts='2000-01-01'", "update thread_entry set text_hash='x'"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"), st.conn:
            st.conn.execute(sql)
    assert chain.verify(st.conn, tid)["ok"] and e["id"] == st.conn.execute("select id from thread_entry").fetchone()["id"]


def test_erase_leaves_a_tombstone_and_the_chain_stays_valid(st):
    ensure_schema(st)
    tid = _thread(st)
    with st.conn:
        e = chain.append(st.conn, tid, "capture", "my secret idea")
        chain.append(st.conn, tid, "read", "summary")
        st.conn.execute("update thread_entry set text=? where id=?", (chain.ERASED, e["id"]))
    assert chain.verify(st.conn, tid)["ok"]


def test_tampering_is_detected(st):
    ensure_schema(st)
    tid = _thread(st)
    with st.conn:
        first = chain.append(st.conn, tid, "capture", "original")
        chain.append(st.conn, tid, "read", "second")
    with st.conn:
        st.conn.execute("update thread_entry set text='edited' where id=?", (first["id"],))      # text changes are allowed by the table (erase)...
    bad = chain.verify(st.conn, tid)                                                            # ...but caught by the chain unless it is the tombstone
    assert not bad["ok"] and bad["broken_at"] == first["id"] and "text" in bad["reason"]
    with st.conn:
        st.conn.execute("drop trigger thread_entry_frozen")                                      # someone bypasses the guard
        st.conn.execute("update thread_entry set kind='state' where id=?", (first["id"],))
    assert "fields" in chain.verify(st.conn, tid)["reason"]


def test_a_removed_entry_breaks_the_next_link(st):
    ensure_schema(st)
    tid = _thread(st)
    with st.conn:
        a = chain.append(st.conn, tid, "capture", "one")
        chain.append(st.conn, tid, "read", "two")
        chain.append(st.conn, tid, "move", "three")
        st.conn.execute("drop trigger thread_entry_no_delete")
        st.conn.execute("delete from thread_entry where id=?", (a["id"] + 1,))
    res = chain.verify(st.conn, tid)
    assert not res["ok"] and "removed" in res["reason"]


def test_two_threads_have_independent_chains(st):
    ensure_schema(st)
    _thread(st)
    now = chain.now()
    with st.conn:
        st.conn.execute("insert into thread(id,ref,title,created_at,updated_at,last_activity_at) values('th_b',2,'Other',?,?,?)", (now, now, now))
        a = chain.append(st.conn, "th_a", "capture", "x")
        b = chain.append(st.conn, "th_b", "capture", "y")
    assert a["prev_hash"] == chain.GENESIS and b["prev_hash"] == chain.GENESIS
