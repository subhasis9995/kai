from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from kai.audit import Audit
from kai.automation.service import build_automation, poll_mail
from kai.events import EventBus
from kai.google.calendar import CalendarProvider
from kai.google.fakeserver import FakeGoogle, message
from kai.google.gmail import GmailProvider
from kai.google.imap import ImapSmtpProvider, MailRouter
from kai.google.oauth import GoogleAuth
from kai.google.service import make_google_api
from kai.google.tasks import TasksProvider
from kai.hands import build_hands
from kai.notify import Notifier
from kai.store import Store
from kai.vault import MemoryBackend


class _StubImap:
    def __init__(self, user: str, messages: list[dict]):
        self.user = user
        self.messages = messages

    def account_id(self) -> str:
        return f"imap:{self.user}"

    async def search(self, query: str, limit: int = 10) -> list[dict]:
        return list(self.messages[:limit])

    async def get_thread(self, thread_id: str) -> list[dict]:
        return [m for m in self.messages if m.get("thread_id") == thread_id]


@pytest.fixture
def multi_env(tmp_path):
    st = Store(tmp_path / "test.db")
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "v.json")
    hands.vault.b = MemoryBackend()

    fake = FakeGoogle("work@gmail.com")
    auth = GoogleAuth(st, hands.vault, audit, hands.reviews, endpoints=fake.endpoints())
    auth.set_client("test-client.apps.googleusercontent.com")
    code, state = fake.authorize(auth.begin(["mail.read", "mail.send"]))
    auth.complete(code, state)
    gmail = GmailProvider(auth)

    imap_msgs = [
        {
            "id": "m1",   # intentionally same message id as in FakeGoogle!
            "thread_id": "pt1",
            "from": "Friend <friend@example.com>",
            "to": "pers@fastmail.com",
            "subject": "Dinner Friday",
            "date": "2026-12-02T10:00:00Z",
            "snippet": "Pizza?",
            "body": "Pizza?",
            "labels": ["UNREAD", "INBOX"],
            "attachments": [],
        },
    ]
    imap_stub = _StubImap("pers@fastmail.com", imap_msgs)
    st.set_setting("mail.imap_accounts", [{
        "id": "imap:pers@fastmail.com",
        "user": "pers@fastmail.com",
        "imap_host": "imap.fastmail.com",
        "smtp_host": "smtp.fastmail.com",
    }])

    mail = MailRouter(st, gmail, lambda cfg=None: ImapSmtpProvider(cfg or {}, hands.vault), vault=hands.vault)
    orig_imap_for = mail._imap_for
    mail._imap_for = lambda aid: imap_stub if aid == "imap:pers@fastmail.com" else orig_imap_for(aid)
    mail.set_account_prefs("google:work@gmail.com", {"label": "Work", "color": "#2563EB"})
    mail.set_account_prefs("imap:pers@fastmail.com", {"label": "Personal", "color": "#16A34A"})

    cal = CalendarProvider(auth)
    tasks = TasksProvider(auth)
    g = SimpleNamespace(auth=auth, mail=mail, gmail=gmail, calendar=cal, tasks=tasks, st=st, vault=hands.vault, reviews=hands.reviews)

    svc = SimpleNamespace(
        cfg=SimpleNamespace(home=tmp_path), st=st, audit=audit, hands=hands,
        computer=None, bus=EventBus(), notifier=Notifier(audit),
        profile=SimpleNamespace(get=lambda: SimpleNamespace(timezone="Asia/Kolkata", country="India")),
        llm=None, goals=None, finance=None, documents=None, threads=None, google=g,
    )
    auto = build_automation(svc)

    app = FastAPI()
    app.include_router(make_google_api(g, audit))
    client = TestClient(app)

    yield SimpleNamespace(st=st, g=g, auto=auto, fake=fake, imap=imap_stub, client=client)
    fake.stop()


async def test_multi_account_poller_does_not_dedupe_same_id_across_mailboxes(multi_env):
    env = multi_env
    # Baseline poll with 0 messages in Work, 1 in Personal
    await poll_mail(env.auto, env.g)
    assert env.auto.bus.pending() == []

    # Now Work receives m1 (same message id "m1" as Personal's baseline message!)
    env.fake.messages["m1"] = message("m1", "wt1", "Boss <boss@work.com>", "work@gmail.com", "Work m1", "Review ASAP")
    await poll_mail(env.auto, env.g)

    ev = env.auto.bus.pending()
    assert [e["key"] for e in ev] == ["mail:google:work@gmail.com:m1"]
    assert ev[0]["payload"]["account"] == "google:work@gmail.com"
    assert ev[0]["payload"]["account_label"] == "Work"

    # Disable triage on Work -> new Work messages are not polled
    env.g.mail.set_account_prefs("google:work@gmail.com", {"triage_enabled": False})
    env.fake.messages["m2"] = message("m2", "wt2", "Boss <boss@work.com>", "work@gmail.com", "Ignored", "Skip")
    await poll_mail(env.auto, env.g)
    assert [e["key"] for e in env.auto.bus.pending()] == ["mail:google:work@gmail.com:m1"]


async def test_multi_account_ideas_collects_from_all_triage_enabled_mailboxes(multi_env):
    env = multi_env
    env.fake.messages["wm1"] = message("wm1", "wt1", "Boss <boss@work.com>", "work@gmail.com", "Budget", "Can you send the budget by EOD?")
    new = await env.auto.ideas.refresh()
    dedupes = {i["dedupe"] for i in new if i["kind"] == "mail"}
    assert "mail:google:work@gmail.com:wt1" in dedupes
    assert "mail:imap:pers@fastmail.com:pt1" in dedupes


def test_unified_endpoint_and_routes_honour_account_id_and_prefs_patch(multi_env):
    env = multi_env
    env.fake.messages["wm1"] = message("wm1", "wt1", "Boss <boss@work.com>", "work@gmail.com", "Work Mail", "Hi")

    # /api/mail/unified?scope=all merges both mailboxes with account tags + unread counts
    u = env.client.get("/api/mail/unified?scope=all").json()
    assert {m["account"] for m in u["messages"]} == {"google:work@gmail.com", "imap:pers@fastmail.com"}
    assert "google:work@gmail.com" in u["unread_counts"]
    assert "imap:pers@fastmail.com" in u["unread_counts"]

    # Scoped to Personal only
    u_pers = env.client.get("/api/mail/unified?scope=imap:pers@fastmail.com").json()
    assert {m["account"] for m in u_pers["messages"]} == {"imap:pers@fastmail.com"}

    # /api/google/mail honours account_id
    gm = env.client.get("/api/google/mail?account_id=imap:pers@fastmail.com").json()
    assert [m["id"] for m in gm["messages"]] == ["m1"]
    assert gm["messages"][0]["subject"] == "Dinner Friday"

    # /api/google/mail/threads/{tid} honours account_id
    th = env.client.get("/api/google/mail/threads/pt1?account_id=imap:pers@fastmail.com").json()
    assert len(th["messages"]) == 1 and th["messages"][0]["subject"] == "Dinner Friday"

    # PATCH /api/mail/accounts/{id}/prefs updates prefs
    p = env.client.patch("/api/mail/accounts/imap:pers@fastmail.com/prefs", json={
        "label": "Home",
        "agent_access": "read",
        "triage_enabled": False,
    })
    assert p.status_code == 200
    assert p.json()["prefs"]["label"] == "Home"
    assert env.g.mail.get_account_prefs("imap:pers@fastmail.com")["triage_enabled"] is False
