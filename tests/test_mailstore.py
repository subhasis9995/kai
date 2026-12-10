"""PMS-01 / MS-02: local mail store - tables, idempotent upsert, state kept across syncs, FTS, purge, per-account delete."""
from kai.google.mailstore import MailStore
from kai.store import Store


def make(tmp_path):
    st = Store(tmp_path / "m.db")
    return MailStore(st), st


def msg(i, **kw):
    base = {"id": f"m{i}", "thread_id": f"t{i}", "from": f"Alice <alice{i}@acme.com>", "to": "me@x.com", "subject": f"Invoice {i}",
            "snippet": "please pay the invoice", "date_ts": 1000 + i, "labels": ["INBOX", "UNREAD"],
            "list_unsubscribe": "", "auto_submitted": "", "precedence": ""}
    base.update(kw)
    return base


def fts(st, text):
    return [r[0] for r in st.conn.execute("select m.msg_id from mail_fts f join mail_msg m on m.rowid=f.rowid where mail_fts match ? order by m.msg_id", (text,))]


def test_upsert_splits_the_sender_and_reads_labels(tmp_path):
    ms, _ = make(tmp_path)
    new = ms.upsert_messages("google:a@x.com", [msg(1)])
    assert new == ["m1"]
    r = ms.get("google:a@x.com", "m1")
    assert (r["from_name"], r["from_addr"], r["from_domain"]) == ("Alice", "alice1@acme.com", "acme.com")
    assert r["in_inbox"] == 1 and r["unread"] == 1 and r["date_ts"] == 1001 and r["labels"] == ["INBOX", "UNREAD"]
    assert r["first_seen_ts"] and r["notified_ts"] == "" and r["dismissed"] == 0


def test_upserting_the_same_message_again_is_not_new_and_keeps_local_state(tmp_path):
    ms, _ = make(tmp_path)
    a = "google:a@x.com"
    ms.upsert_messages(a, [msg(1)])
    ms.set_fields(a, "m1", dismissed=1, notified_ts="2026-12-02T10:00:00+00:00")
    first = ms.get(a, "m1")["first_seen_ts"]
    new = ms.upsert_messages(a, [msg(1, labels=["UNREAD"], subject="Invoice 1 (edited)")])
    r = ms.get(a, "m1")
    assert new == []
    assert r["subject"] == "Invoice 1 (edited)" and r["in_inbox"] == 0       # provider data refreshed
    assert r["dismissed"] == 1 and r["notified_ts"] and r["first_seen_ts"] == first   # local state kept


def test_the_same_id_in_two_accounts_is_two_messages(tmp_path):
    ms, _ = make(tmp_path)
    ms.upsert_messages("google:a@x.com", [msg(1)])
    ms.upsert_messages("imap:b@y.com", [msg(1, subject="Other")])
    assert ms.get("google:a@x.com", "m1")["subject"] == "Invoice 1"
    assert ms.get("imap:b@y.com", "m1")["subject"] == "Other"


def test_set_fields_refuses_unknown_columns(tmp_path):
    ms, _ = make(tmp_path)
    ms.upsert_messages("a", [msg(1)])
    import pytest
    with pytest.raises(ValueError):
        ms.set_fields("a", "m1", subject="x; drop table mail_msg")


def test_delete_messages_removes_rows_and_their_triage(tmp_path):
    ms, _ = make(tmp_path)
    ms.upsert_messages("a", [msg(1), msg(2)])
    ms.triage_put("a", "m1", category="needs_reply", urgency="high", reason="r", summary="s", topics=["invoice"], source="rules", content_hash="h")
    assert ms.delete_messages("a", ["m1"]) == 1
    assert ms.get("a", "m1") is None and ms.get("a", "m2") is not None and ms.triage_get("a", "m1") is None


def test_triage_roundtrip_and_overwrite(tmp_path):
    ms, _ = make(tmp_path)
    ms.upsert_messages("a", [msg(1)])
    ms.triage_put("a", "m1", category="ignore", urgency="low", reason="r", summary="s", topics=[], source="rules", content_hash="h1")
    ms.triage_put("a", "m1", category="needs_reply", urgency="high", reason="r2", summary="s2", topics=["invoice", "payment"], source="llm", content_hash="h2")
    t = ms.triage_get("a", "m1")
    assert (t["category"], t["source"], t["topics"], t["content_hash"]) == ("needs_reply", "llm", ["invoice", "payment"], "h2")


def test_sync_state_roundtrip_and_partial_update(tmp_path):
    ms, _ = make(tmp_path)
    assert ms.sync_get("a") is None
    ms.sync_set("a", kind="gmail", phase="backfilling", page_token="p2")
    ms.sync_set("a", cursor="12345", phase="ready", page_token="", backfill_floor_ts=500)
    s = ms.sync_get("a")
    assert (s["kind"], s["cursor"], s["phase"], s["page_token"], s["backfill_floor_ts"]) == ("gmail", "12345", "ready", "", 500)


def test_fts_follows_insert_update_and_delete(tmp_path):
    ms, st = make(tmp_path)
    ms.upsert_messages("a", [msg(1, subject="Quarterly invoice"), msg(2, subject="Holiday plans", snippet="beach")])
    assert fts(st, "invoice") == ["m1"]       # m2's snippet was replaced, so only m1 mentions it
    assert fts(st, "beach") == ["m2"]
    ms.upsert_messages("a", [msg(2, subject="Holiday plans", snippet="mountain")])
    assert fts(st, "beach") == [] and fts(st, "mountain") == ["m2"]
    ms.delete_messages("a", ["m2"])
    assert fts(st, "mountain") == []


def test_purge_removes_old_rows_everywhere_and_reports_the_count(tmp_path):
    ms, st = make(tmp_path)
    ms.upsert_messages("a", [msg(1, date_ts=100, subject="ancient"), msg(2, date_ts=9000, subject="fresh")])
    ms.triage_put("a", "m1", category="ignore", urgency="low", reason="", summary="", topics=[], source="rules", content_hash="")
    assert ms.purge_before(5000) == 1
    assert ms.get("a", "m1") is None and ms.get("a", "m2") is not None
    assert ms.triage_get("a", "m1") is None and fts(st, "ancient") == []


def test_delete_account_clears_only_that_account(tmp_path):
    ms, _ = make(tmp_path)
    ms.upsert_messages("a", [msg(1)])
    ms.upsert_messages("b", [msg(1)])
    ms.triage_put("a", "m1", category="ignore", urgency="low", reason="", summary="", topics=[], source="rules", content_hash="")
    ms.sync_set("a", kind="gmail", phase="ready")
    ms.delete_account("a")
    assert ms.get("a", "m1") is None and ms.sync_get("a") is None and ms.triage_get("a", "m1") is None
    assert ms.get("b", "m1") is not None


def test_creating_the_store_twice_is_harmless(tmp_path):
    ms, st = make(tmp_path)
    ms.upsert_messages("a", [msg(1)])
    ms2 = MailStore(st)
    assert ms2.get("a", "m1") is not None


def test_ids_since_lists_only_recent_messages_of_that_account(tmp_path):
    ms, _ = make(tmp_path)
    ms.upsert_messages("a", [msg(1, date_ts=100), msg(2, date_ts=900)])
    ms.upsert_messages("b", [msg(3, date_ts=900)])
    assert ms.ids_since("a", 500) == ["m2"]
