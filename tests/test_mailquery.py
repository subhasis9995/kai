"""PMS-05 / MS-09: one Gmail-style query grammar over the local store - date, sender, subject, text, category, topic, paging."""
import datetime as dt

from kai.google.mailquery import count, parse, period_after, search
from kai.google.mailstore import MailStore
from kai.store import Store

A, B = "google:me@x.com", "imap:me@y.com"
UTC = dt.UTC


def ts(y, m, d, h=12):
    return int(dt.datetime(y, m, d, h, tzinfo=UTC).timestamp())


def make(tmp_path):
    st = Store(tmp_path / "q.db")
    ms = MailStore(st)
    rows = [
        ("m1", A, "Amazon <orders@amazon.com>", "Your invoice for order 12", "payment received thanks", ts(2026, 12, 1), ["INBOX", "UNREAD"]),
        ("m2", A, "Alice Smith <alice@acme.com>", "Quarterly planning", "can we meet about the roadmap", ts(2026, 11, 20), ["INBOX"]),
        ("m3", A, "Bob <bob@acme.com>", "Re: invoice dispute", "please check the attached invoice", ts(2026, 11, 28), ["INBOX", "UNREAD"]),
        ("m4", B, "Newsletter <news@shop.io>", "50% off sale", "huge discounts today", ts(2026, 12, 2, 8), ["INBOX", "UNREAD"]),
        ("m5", A, "Carol <carol@old.org>", "Old thread", "from long ago", ts(2026, 6, 1), ["INBOX"]),
        ("m6", A, "Dan <dan@acme.com>", "Archived note", "kept for reference", ts(2026, 11, 30), ["UNREAD"]),
    ]
    for mid, acct, frm, subj, snip, when, labels in rows:
        ms.upsert_messages(acct, [{"id": mid, "thread_id": mid, "from": frm, "to": "me@x.com", "subject": subj, "snippet": snip,
                                   "date_ts": when, "labels": labels}])
    cats = {"m1": ("no_reply", "low", ["invoice", "amazon"]), "m2": ("needs_reply", "high", ["planning", "roadmap"]),
            "m3": ("needs_reply", "medium", ["invoice", "dispute"]), "m4": ("promotional", "low", ["sale"]),
            "m5": ("ignore", "low", []), "m6": ("ignore", "low", ["notes"])}
    for mid, (c, u, t) in cats.items():
        ms.triage_put(A if mid != "m4" else B, mid, category=c, urgency=u, topics=t, source="llm")
    return ms


def ids(rows):
    return [r["msg_id"] for r in rows]


NOW = ts(2026, 12, 2, 18)


def test_sender_forms(tmp_path):
    ms = make(tmp_path)
    assert ids(search(ms, parse("from:alice@acme.com"))) == ["m2"]                    # exact address
    assert ids(search(ms, parse("from:@acme.com"))) == ["m6", "m3", "m2"]               # domain, newest first
    assert ids(search(ms, parse("from:amazon"))) == ["m1"]                            # any part of name or address
    assert ids(search(ms, parse('from:"Alice Smith"'))) == ["m2"]


def test_subject_and_free_text(tmp_path):
    ms = make(tmp_path)
    assert ids(search(ms, parse("subject:invoice"))) == ["m1", "m3"]
    assert ids(search(ms, parse("invoice"))) == ["m1", "m3"]                          # subject or snippet through the index
    assert ids(search(ms, parse("invoice dispute"))) == ["m3"]                        # every word must match
    assert ids(search(ms, parse('"quarterly planning"'))) == ["m2"]
    assert ids(search(ms, parse("roadm"))) == ["m2"]                                  # prefix
    assert ids(search(ms, parse('"; drop table mail_msg; --'))) == []                 # hostile text is just text


def test_dates(tmp_path):
    ms = make(tmp_path)
    assert ids(search(ms, parse("after:2026-11-29", now=NOW))) == ["m4", "m1", "m6"]
    assert ids(search(ms, parse("after:2026-11-20 before:2026-11-29", now=NOW))) == ["m3", "m2"]
    assert ids(search(ms, parse("newer_than:2d", now=NOW))) == ["m4", "m1"]
    assert ids(search(ms, parse("older_than:30d", now=NOW))) == ["m5"]


def test_periods_use_the_users_calendar_day(tmp_path):
    ms = make(tmp_path)
    ist = "Asia/Kolkata"
    start = period_after("today", NOW, ist)                                           # 2026-12-02 00:00 IST
    assert start == ts(2026, 12, 1, 18) + 30 * 60 and period_after("today", NOW, "UTC") == ts(2026, 12, 2, 0)
    flt = parse("", now=NOW)
    flt.after = period_after("today", NOW, "UTC")
    assert ids(search(ms, flt)) == ["m4"]
    assert period_after("all", NOW, "UTC") is None and period_after("7d", NOW, "UTC") == NOW - 7 * 86400


def test_flags_category_topic_urgency_account(tmp_path):
    ms = make(tmp_path)
    assert ids(search(ms, parse("is:unread"))) == ["m4", "m1", "m6", "m3"]
    assert ids(search(ms, parse("is:unread in:inbox"))) == ["m4", "m1", "m3"]          # m6 is archived
    assert ids(search(ms, parse("category:needs_reply"))) == ["m3", "m2"]
    assert ids(search(ms, parse("topic:invoice"))) == ["m1", "m3"]
    assert ids(search(ms, parse("urgency:high"))) == ["m2"]
    assert ids(search(ms, parse(f"account:{B}"))) == ["m4"]
    assert ids(search(ms, parse("topic:invoice from:@acme.com is:unread"))) == ["m3"]


def test_dismissed_mail_is_hidden_unless_asked_for(tmp_path):
    ms = make(tmp_path)
    ms.set_fields(A, "m1", dismissed=1)
    assert "m1" not in ids(search(ms, parse("")))
    assert "m1" in ids(search(ms, parse(""), include_dismissed=True))


def test_paging_by_date_cursor(tmp_path):
    ms = make(tmp_path)
    p1 = search(ms, parse(""), limit=2)
    p2 = search(ms, parse(""), limit=2, before_ts=p1[-1]["date_ts"])
    assert ids(p1) == ["m4", "m1"] and ids(p2) == ["m6", "m3"]


def test_rows_carry_their_triage_and_counts_group_by_category(tmp_path):
    ms = make(tmp_path)
    r = search(ms, parse("from:alice"))[0]
    assert r["triage"]["category"] == "needs_reply" and r["triage"]["topics"] == ["planning", "roadmap"] and r["labels"] == ["INBOX"]
    c = count(ms, parse("in:inbox"))
    assert c["total"] == 5 and c["needs_reply"] == 2 and c["promotional"] == 1 and c["no_reply"] == 1 and c["ignore"] == 1


def test_untriaged_mail_is_still_returned(tmp_path):
    ms = make(tmp_path)
    ms.upsert_messages(A, [{"id": "m9", "from": "Zed <z@z.com>", "subject": "fresh", "date_ts": ts(2026, 12, 2, 10), "labels": ["INBOX"]}])
    r = [x for x in search(ms, parse("fresh"))][0]
    assert r["msg_id"] == "m9" and r["triage"] is None


def test_parse_reads_every_operator_and_leaves_the_rest_as_text():
    f = parse('from:@acme.com subject:"q4 plan" after:2026-01-02 is:unread category:ignore topic:Travel hello "big deal"', now=NOW)
    assert f.senders == ["@acme.com"] and f.subjects == ["q4 plan"] and f.unread is True and f.categories == ["ignore"]
    assert f.topics == ["travel"] and f.after == ts(2026, 1, 2, 0) and f.text == ["hello", "big deal"]
    assert parse("", now=NOW).text == [] and parse("   ", now=NOW).senders == []
