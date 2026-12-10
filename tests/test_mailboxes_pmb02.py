from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from kai.audit import Audit
from kai.automation.ideas import Ideas
from kai.automation.service import build_automation, poll_mail
from kai.events import EventBus
from kai.google.calendar import CalendarProvider
from kai.google.fakeserver import FakeGoogle, message
from kai.google.gmail import GmailProvider
from kai.google.imap import ImapSmtpProvider, MailRouter
from kai.google.oauth import GoogleAuth
from kai.google.service import build_google, make_google_api
from kai.google.tasks import TasksProvider
from kai.hands import build_hands
from kai.notify import Notifier
from kai.store import Store
from kai.vault import MemoryBackend, Vault


def _make_router(tmp_path):
    st = Store(tmp_path / "test.db")
    audit = Audit(st)
    vault = Vault(MemoryBackend(), audit)
    fake = FakeGoogle("work@gmail.com")
    auth = GoogleAuth(st, vault, audit, None, endpoints=fake.endpoints())
    auth.set_client("test-client.apps.googleusercontent.com")
    gmail = GmailProvider(auth)

    def imap(cfg=None):
        return ImapSmtpProvider(cfg or st.get_setting("mail.imap", {}) or {}, vault)

    mail = MailRouter(st, gmail, imap, vault=vault)
    return st, audit, vault, fake, auth, mail


def test_account_prefs_defaults_update_and_validation(tmp_path):
    st, audit, vault, fake, auth, mail = _make_router(tmp_path)
    try:
        # Connect a Google account and an IMAP account
        code, state = fake.authorize(auth.begin(["mail.read", "mail.send"]))
        auth.complete(code, state)
        st.set_setting("mail.imap_accounts", [{
            "id": "imap:pers@fastmail.com",
            "user": "pers@fastmail.com",
            "imap_host": "imap.fastmail.com",
            "smtp_host": "smtp.fastmail.com",
        }])

        # Defaults on list_accounts
        accts = {a["id"]: a for a in mail.list_accounts()}
        assert accts["google:work@gmail.com"]["agent_access"] == "send"
        assert accts["google:work@gmail.com"]["triage_enabled"] is True
        assert accts["google:work@gmail.com"]["label"] == ""
        assert accts["google:work@gmail.com"]["color"] == ""

        # Update prefs for both accounts
        p1 = mail.set_account_prefs("google:work@gmail.com", {
            "label": "Work",
            "color": "#2563EB",
            "agent_access": "draft",
            "triage_enabled": True,
            "is_default_sender": True,
        })
        assert p1["label"] == "Work"
        assert p1["color"] == "#2563EB"
        assert p1["agent_access"] == "draft"
        assert p1["is_default_sender"] is True

        # Setting is_default_sender=True on another account clears it on the first
        mail.set_account_prefs("imap:pers@fastmail.com", {
            "label": "Personal",
            "color": "#16A34A",
            "agent_access": "read",
            "triage_enabled": False,
            "is_default_sender": True,
        })
        assert mail.get_account_prefs("google:work@gmail.com")["is_default_sender"] is False
        assert mail.get_account_prefs("imap:pers@fastmail.com")["is_default_sender"] is True
        assert mail.default_sender_id() == "imap:pers@fastmail.com"

        # Access level helper
        assert mail.can_access("imap:pers@fastmail.com", "read") is True
        assert mail.can_access("imap:pers@fastmail.com", "draft") is False
        assert mail.can_access("google:work@gmail.com", "draft") is True
        assert mail.can_access("google:work@gmail.com", "send") is False

        # Invalid agent_access raises Validation
        from kai.errors import Validation
        with pytest.raises(Validation):
            mail.set_account_prefs("google:work@gmail.com", {"agent_access": "admin"})
    finally:
        fake.stop()


def test_migration_is_idempotent_and_preserves_existing_keys(tmp_path):
    st, audit, vault, fake, auth, mail = _make_router(tmp_path)
    try:
        code, state = fake.authorize(auth.begin(["mail.read"]))
        auth.complete(code, state)
        # Seed legacy un-namespaced keys + one already-namespaced key
        st.set_setting("automation.mail_seen", ["m1", "m2", "google:other@gmail.com:m9"])
        st.set_setting("mail.dismissed", ["d1", "t2", "imap:old@x.com:d8"])

        res1 = mail.migrate_keys()
        assert res1["migrated"] is True
        seen = st.get_setting("automation.mail_seen")
        dismissed = st.get_setting("mail.dismissed")
        assert set(seen) == {
            "google:work@gmail.com:m1",
            "google:work@gmail.com:m2",
            "google:other@gmail.com:m9",
        }
        assert set(dismissed) == {
            "google:work@gmail.com:d1",
            "google:work@gmail.com:t2",
            "imap:old@x.com:d8",
        }
        assert st.get_setting("mail.keys_migrated_v1") is True

        # Second call is a no-op and does not double-prefix
        res2 = mail.migrate_keys()
        assert res2["migrated"] is False
        assert set(st.get_setting("automation.mail_seen")) == set(seen)
        assert set(st.get_setting("mail.dismissed")) == set(dismissed)
    finally:
        fake.stop()


@pytest.fixture
def poll_env(tmp_path):
    fake = FakeGoogle("acct1@example.com")
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "v.json")
    hands.vault.b = MemoryBackend()
    svc = SimpleNamespace(
        cfg=SimpleNamespace(home=tmp_path), st=st, audit=audit, hands=hands,
        computer=None, bus=EventBus(), notifier=Notifier(audit),
        profile=SimpleNamespace(get=lambda: SimpleNamespace(timezone="Asia/Kolkata", country="India")),
        llm=None, goals=None, finance=None, documents=None, threads=None,
    )
    svc.google = build_google(svc, endpoints=fake.endpoints())
    svc.google.auth.set_client("1234-abc.apps.googleusercontent.com")
    code, state = fake.authorize(svc.google.auth.begin(["mail.read"]))
    svc.google.auth.complete(code, state)
    auto = build_automation(svc)
    yield st, svc, auto, fake
    fake.stop()


async def test_poll_mail_namespaces_seen_and_event_keys(poll_env):
    st, svc, auto, fake = poll_env
    # First poll records baseline under namespaced key
    fake.messages["m1"] = message("m1", "t1", "a@x.com", "acct1@example.com", "Old", "hi")
    await poll_mail(auto, svc.google)
    from kai.google.mailstore import MailStore
    ms = MailStore(st)
    assert ms.get("google:acct1@example.com", "m1")["notified_ts"]          # the baseline is recorded in the local store (MS-08)

    # New message publishes namespaced event dedupe key
    import email.utils
    new = message("m2", "t2", "b@x.com", "acct1@example.com", "New", "hello", date=email.utils.formatdate(localtime=False))
    new["labelIds"] = ["INBOX", "UNREAD"]
    fake.deliver(new)                                                        # a delivery advances Gmail's history, which sync reads
    await poll_mail(auto, svc.google)
    ev = auto.bus.pending()
    assert [e["key"] for e in ev] == ["mail:google:acct1@example.com:m2"]
    assert ms.get("google:acct1@example.com", "m2")["notified_ts"]


def test_ideas_mail_dedupe_includes_account():
    items = Ideas._mail([
        {
            "account": "google:work@gmail.com",
            "thread_id": "t42",
            "from": "Boss <boss@corp.example>",
            "subject": "Status",
            "snippet": "Update?",
            "date": "2026-12-02",
            "last_from_me": False,
        },
        {
            "account": "imap:pers@fastmail.com",
            "thread_id": "t42",
            "from": "Friend <f@example.com>",
            "subject": "Dinner",
            "snippet": "Tonight?",
            "date": "2026-12-02",
            "last_from_me": False,
        },
    ])
    assert len(items) == 2
    assert items[0]["dedupe"] == "mail:google:work@gmail.com:t42"
    assert items[1]["dedupe"] == "mail:imap:pers@fastmail.com:t42"


def test_mail_dismissed_is_namespaced_per_account(tmp_path):
    st, audit, vault, fake, auth, mail = _make_router(tmp_path)
    try:
        code, state = fake.authorize(auth.begin(["mail.read", "mail.send"]))
        auth.complete(code, state)
        g = SimpleNamespace(
            auth=auth, mail=mail, gmail=mail.gmail,
            calendar=CalendarProvider(auth), tasks=TasksProvider(auth),
            st=st, vault=vault, reviews=None,
        )
        app = FastAPI()
        app.include_router(make_google_api(g, audit))
        c = TestClient(app)

        # Dismiss m1 in google:work@gmail.com
        r = c.post("/api/mail/action", json={
            "account_id": "google:work@gmail.com",
            "message_id": "m1",
            "action": "dismiss",
        })
        assert r.status_code == 200
        dismissed = st.get_setting("mail.dismissed", [])
        assert "google:work@gmail.com:m1" in dismissed
        assert "m1" not in dismissed
    finally:
        fake.stop()
