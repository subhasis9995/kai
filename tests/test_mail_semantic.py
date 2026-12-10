"""PMS-12 / MS-09 stage 2: `about:` ranks stored mail by meaning (embeddings of subject + snippet + sender)."""
from kai.google.mailquery import MailFilter, parse
from kai.google.mailsem import MailSemantic
from kai.google.mailstore import MailStore
from kai.store import Store

A = "google:me@x.com"
WORDS = ["house", "invoice", "flight", "recipe"]


def embed(text):
    t = text.lower()
    return "test:4", [float(w in t) + 0.01 for w in WORDS]


def row(i, subject, snippet=""):
    return {"id": f"m{i}", "thread_id": f"t{i}", "from": "A <a@x.com>", "to": "me", "subject": subject, "snippet": snippet, "labels": ["INBOX"],
            "date_ts": 1_800_000_000 - i, "list_unsubscribe": "", "auto_submitted": "", "precedence": ""}


def test_about_is_parsed_and_not_a_sql_filter():
    f = parse('about:"moving house" from:alice')
    assert f.about == ["moving house"] and f.senders == ["alice"] and f.text == []


async def test_rank_orders_by_meaning_and_caches_vectors(tmp_path):
    ms = MailStore(Store(tmp_path / "s.db"))
    ms.upsert_messages(A, [row(1, "Lunch plans"), row(2, "Invoice 42 due"), row(3, "Keys for the new house", "closing on the house friday"), row(4, "Flight to Pune")])
    calls = []

    def counting(t):
        calls.append(t)
        return embed(t)
    sem = MailSemantic(ms, counting)
    from kai.google.mailquery import search
    cand = search(ms, MailFilter(accounts=[A]), limit=50)
    top = await sem.rank("house", cand, limit=2)
    assert top[0]["msg_id"] == "m3"
    n = len(calls)
    again = await sem.rank("house", cand, limit=2)
    assert [m["msg_id"] for m in again] == [m["msg_id"] for m in top] and len(calls) == n + 1      # only the query is embedded again
