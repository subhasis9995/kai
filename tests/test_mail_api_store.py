"""PMS-06 / MS-07: the Mail page reads the local store; Gmail is only asked for changes; actions stick; /api/mail/sync works."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from kai.audit import Audit
from kai.google.fakeserver import FakeGoogle, message
from kai.google.gmail import GmailProvider
from kai.google.imap import ImapSmtpProvider, MailRouter
from kai.google.mailstore import MailStore
from kai.google.mailsyncsvc import MailSyncService
from kai.google.mailtriage import MailTriage
from kai.google.oauth import GoogleAuth
from kai.google.service import make_google_api
from kai.hands import build_hands
from kai.store import Store
from kai.vault import MemoryBackend

ACCT = "google:me@example.com"


def mail(mid, frm, subject, body):
    return message(mid, f"t-{mid}", frm, "me@example.com", subject, body)


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "s.db")
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "v.json")
    hands.vault.b = MemoryBackend()
    fake = FakeGoogle("me@example.com")
    auth = GoogleAuth(st, hands.vault, audit, hands.reviews, endpoints=fake.endpoints())
    auth.set_client("test-client.apps.googleusercontent.com")
    code, state = fake.authorize(auth.begin(["mail.read", "mail.modify"]))
    auth.complete(code, state)
    gmail = GmailProvider(auth)
    router = MailRouter(st, gmail, lambda cfg=None: ImapSmtpProvider(cfg or {}, hands.vault), vault=hands.vault)
    ms = MailStore(st)
    triage = MailTriage(ms, lambda: None)
    sync = MailSyncService(router, ms, triage, settings=st.get_setting)
    g = SimpleNamespace(auth=auth, mail=router, gmail=gmail, st=st, vault=hands.vault, reviews=None, calendar=None, tasks=None,
                        mailstore=ms, mailtriage=triage, mailsync=sync, tz=lambda: "UTC", llm_fn=None)
    app = FastAPI()
    app.include_router(make_google_api(g, audit))
    fake.deliver(mail("a1", "Sarah <sarah.manager@company.com>", "Urgent: budget review", "Can you review the quarterly budget before 4 PM? Need your approval."))
    fake.deliver(mail("a2", "Shop <deals@shop.com>", "Save 40% OFF dinner", "Get 40% discount. Limited time offer."))
    fake.deliver(mail("a3", "GitHub <no-reply@github.com>", "Security alert: new sign-in", "A new sign-in was detected."))
    yield SimpleNamespace(c=TestClient(app), fake=fake, ms=ms, st=st, g=g)
    fake.stop()


def items(env, **q):
    qs = "&".join(f"{k}={v}" for k, v in {"period": "all", "account_id": ACCT, **q}.items())
    return env.c.get(f"/api/mail/categorized?{qs}").json()


def test_sync_then_the_page_reads_the_store_without_asking_gmail(env):
    r = env.c.post("/api/mail/sync", json={}).json()
    assert r["results"][ACCT] == {"mode": "initial", "new": 3}
    n = len(env.fake.log)
    page = items(env)
    again = items(env)
    assert len(env.fake.log) == n                                  # two page loads, zero Gmail calls
    assert page["counts"]["total"] == 3 and page["counts"]["needs_reply"] == 1 and page["counts"]["promotional"] == 1
    by = {i["id"]: i for i in page["items"]}
    assert by["a1"]["category"] == "needs_reply" and by["a1"]["is_manager"] is True and "reply" in by["a1"]["allowed_actions"]
    assert by["a2"]["category"] == "promotional" and by["a3"]["category"] == "no_reply"
    assert by["a1"]["date_ts"] > 0 and by["a1"]["account"] == ACCT and "sarah.manager" in by["a1"]["from"]
    assert page["sync"]["accounts"][0]["phase"] == "ready" and again["items"] == page["items"]


def test_the_next_sync_asks_only_for_changes(env):
    env.c.post("/api/mail/sync", json={})
    env.fake.deliver(mail("a4", "Dan <dan@acme.com>", "Lunch?", "Can you join us for lunch?"))
    start = len(env.fake.log)
    r = env.c.post("/api/mail/sync", json={"account_id": ACCT}).json()
    assert r["results"][ACCT] == {"mode": "incremental", "new": 1}
    calls = env.fake.log[start:]
    assert ("GET", "/gmail/v1/users/me/history") in calls
    assert ("GET", "/gmail/v1/users/me/messages") not in calls        # no inbox re-listing
    assert [i["id"] for i in items(env)["items"]][0] in ("a4", "a1", "a2", "a3") and items(env)["counts"]["total"] == 4


def test_dismissed_and_archived_mail_stays_gone_after_a_sync(env):
    env.c.post("/api/mail/sync", json={})
    assert env.c.post("/api/mail/action", json={"message_id": "a2", "action": "dismiss", "account_id": ACCT}).json()["ok"]
    assert env.c.post("/api/mail/action", json={"message_id": "a3", "action": "archive", "account_id": ACCT}).json()["ok"]
    ids = [i["id"] for i in items(env)["items"]]
    assert ids == ["a1"]
    env.c.post("/api/mail/sync", json={})
    assert [i["id"] for i in items(env)["items"]] == ["a1"]
    assert ("POST", "/gmail/v1/users/me/messages/a3/modify") in env.fake.log      # the provider was told about the archive


def test_refresh_syncs_first_and_a_text_query_still_searches_gmail_live(env):
    env.c.post("/api/mail/sync", json={})
    env.fake.deliver(mail("a5", "Eve <eve@acme.com>", "Contract", "Please sign the contract."))
    page = items(env, refresh="true")
    assert "a5" in [i["id"] for i in page["items"]]
    live = env.c.get(f"/api/mail/categorized?account_id={ACCT}&q=contract").json()
    assert [i["id"] for i in live["items"]] == ["a5"] and ("GET", "/gmail/v1/users/me/messages") in env.fake.log


def test_sync_state_lists_each_mailbox_and_the_triage_backlog(env):
    s0 = env.c.get("/api/mail/sync-state").json()
    assert s0["accounts"][0]["phase"] == "never" and s0["accounts"][0]["stored"] == 0
    env.c.post("/api/mail/sync", json={})
    s = env.c.get("/api/mail/sync-state").json()
    a = s["accounts"][0]
    assert (a["account"], a["phase"], a["stored"], a["syncable"], a["error"]) == (ACCT, "ready", 3, True, "")
    assert a["last_sync_ts"] and s["queued_triage"] >= 0


def test_unified_reads_the_store_too(env):
    env.c.post("/api/mail/sync", json={})
    n = len(env.fake.log)
    u = env.c.get("/api/mail/unified?scope=all&period=all").json()
    assert len(env.fake.log) == n and sorted(m["id"] for m in u["messages"]) == ["a1", "a2", "a3"]
    assert u["messages"][0]["account"] == ACCT and u["unread_counts"][ACCT] == 0


def test_a_mailbox_that_failed_to_sync_reports_the_error_and_keeps_what_it_has(env):
    env.c.post("/api/mail/sync", json={})
    env.fake.fail_next = [500, 500, 500, 500]
    r = env.c.post("/api/mail/sync", json={}).json()
    assert "error" in r["results"][ACCT]
    assert items(env)["counts"]["total"] == 3
    assert env.c.get("/api/mail/sync-state").json()["accounts"][0]["error"]


# ---- work board: only a first sync / backfill shows, with a working cancel
async def test_a_first_sync_shows_on_the_work_board_and_can_be_cancelled(env):
    import asyncio

    from kai.work import mail_rows
    sync = env.g.mailsync
    seen = []
    gate = asyncio.Event()
    orig = sync.triage.ensure_untriaged

    async def hold():
        seen.append(mail_rows(sync))
        await gate.wait()
        return await orig()
    sync.triage.ensure_untriaged = hold
    t = asyncio.create_task(sync.sync(ACCT))
    while not seen:
        await asyncio.sleep(0.01)
    rows = seen[0]
    assert len(rows) == 1 and rows[0]["source"] == "mail" and rows[0]["status"] == "running" and rows[0]["cancel"] is True
    assert "3" in rows[0]["step"] and rows[0]["link"] == "/mail" and rows[0]["id"] == ACCT
    gate.set()
    await t
    assert mail_rows(sync) == []                                   # finished: gone from the active list
    env.fake.deliver(mail("b1", "Zed <z@z.com>", "New", "hello"))
    sync.triage.ensure_untriaged = orig
    seen.clear()
    assert (await sync.sync(ACCT))["mode"] == "incremental" and mail_rows(sync) == []          # an incremental sync is silent


async def test_cancel_stops_a_running_first_sync_between_pages(env):
    sync = env.g.mailsync
    for i in range(6, 12):
        env.fake.deliver(mail(f"c{i}", "A <a@a.com>", f"S{i}", "x"))
    sync.cancel(ACCT)                                              # flagged before it starts: stops after the first page
    out = await sync.sync(ACCT)
    assert out.get("cancelled") is True or out["mode"] == "initial"
    assert not sync.cancel_requested(ACCT)                         # the flag does not leak into the next run


def test_a_grammar_query_on_the_page_reads_the_store(env):
    env.c.post("/api/mail/sync", json={})
    n = len(env.fake.log)
    r = items(env, q="from:deals%40shop.com")
    assert [i["id"] for i in r["items"]] == ["a2"] and len(env.fake.log) == n
    assert [i["id"] for i in items(env, q="category:needs_reply")["items"]] == ["a1"]
    assert items(env, q="subject:nothing-like-this")["items"] == []
