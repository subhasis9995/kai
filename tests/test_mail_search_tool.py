"""PMS-08 / MS-09: the agent's mail_search answers from the local copy with the shared query grammar, and goes live only when needed."""
import email.utils
import time
from types import SimpleNamespace

import pytest

from kai.audit import Audit
from kai.google.fakeserver import FakeGoogle, message
from kai.google.service import build_google
from kai.hands import build_hands
from kai.policy import Ctx
from kai.store import Store
from kai.vault import MemoryBackend

ACCT = "google:me@example.com"


def mail(mid, frm, subject, body, age_days=0.0):
    d = email.utils.formatdate(time.time() - age_days * 86400, usegmt=True)
    m = message(mid, f"t-{mid}", frm, "me@example.com", subject, body, date=d)
    m["internalDate"] = str(int((time.time() - age_days * 86400) * 1000))
    return m


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "v.json")
    hands.vault.b = MemoryBackend()
    fake = FakeGoogle("me@example.com")
    svc = SimpleNamespace(cfg=SimpleNamespace(home=tmp_path), st=st, audit=audit, hands=hands, computer=None)
    g = build_google(svc, endpoints=fake.endpoints())
    g.auth.set_client("1234-abc.apps.googleusercontent.com")
    code, state = fake.authorize(g.auth.begin(["mail.read", "mail.modify"]))
    g.auth.complete(code, state)
    fake.deliver(mail("a1", "Alice <alice@acme.com>", "Invoice 7", "please pay invoice 7", 1))
    fake.deliver(mail("a2", "Bob <bob@other.org>", "Lunch", "want lunch?", 2))
    yield SimpleNamespace(g=g, fake=fake, ex=hands.executor)
    fake.stop()


def run(env, **a):
    r = env.ex.execute("mail_search", a, Ctx())
    assert r.ok, r
    return r.value


def listing_calls(env, since):
    return [c for c in env.fake.log[since:] if c == ("GET", "/gmail/v1/users/me/messages")]


def sync(env):
    import asyncio
    asyncio.run(env.g.mailsync.sync(ACCT))


def test_before_the_first_sync_the_tool_still_searches_live(env):
    v = run(env, query="invoice")
    assert [m["id"] for m in v.data] == ["a1"] and listing_calls(env, 0)


def test_dated_queries_inside_the_window_never_touch_gmail(env):
    sync(env)
    n = len(env.fake.log)
    v = run(env, query="from:alice newer_than:3d invoice")
    assert [m["id"] for m in v.data] == ["a1"] and v.data[0]["account"] == ACCT
    assert env.fake.log[n:] == []                                      # answered entirely from the local copy


def test_the_grammar_works_for_the_agent_too(env):
    sync(env)
    assert [m["id"] for m in run(env, query="from:@acme.com newer_than:7d").data] == ["a1"]
    assert [m["id"] for m in run(env, query="subject:lunch newer_than:7d").data] == ["a2"]
    assert [m["id"] for m in run(env, query="newer_than:7d", limit=1).data] == ["a1"]            # newest first, honours limit


def test_an_undated_query_that_the_store_cannot_fill_tops_up_from_gmail(env):
    sync(env)
    env.fake.messages["old1"] = mail("old1", "Alice <alice@acme.com>", "Invoice 1 from last year", "old invoice", 300)   # never synced: outside the window
    v = run(env, query="invoice")
    assert {m["id"] for m in v.data} == {"a1", "old1"}                  # one local hit, the older one found live


def test_a_range_older_than_the_stored_window_goes_straight_to_gmail(env):
    sync(env)
    env.fake.messages["old1"] = mail("old1", "Alice <alice@acme.com>", "Invoice 1 from last year", "old invoice", 300)
    n = len(env.fake.log)
    v = run(env, query="invoice before:2020-01-01")
    assert listing_calls(env, n)
    assert "old1" in {m["id"] for m in v.data}


def test_the_tool_text_lists_what_it_found(env):
    sync(env)
    v = run(env, query="from:bob newer_than:7d")
    assert "Lunch" in v.text and "[" in v.text and "thread=t-a2" in v.text


def test_mail_golden_rows_route_to_mail_search():
    from pathlib import Path

    from kai.onebrain import routing_eval as R
    from kai.onebrain.catalog import Catalog
    from kai.onebrain.request import Request
    from kai.onebrain.selector import Selector
    sel = Selector(Catalog.build())
    rows = R.load(Path("tests/golden/routing_mail.jsonl"))
    assert len(rows) >= 4
    for r in rows:
        req = Request.from_text(r["text"])
        res = sel.select(req.text, hints=req.hints)
        assert res.top == r["expect"][0] or r["expect"][0] in [c.name for c in res.picks[:3]], r["text"]
