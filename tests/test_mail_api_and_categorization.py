from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from kai.audit import Audit
from kai.google.calendar import CalendarProvider
from kai.google.fakeserver import FakeGoogle
from kai.google.gmail import GmailProvider
from kai.google.imap import ImapSmtpProvider, MailRouter
from kai.google.oauth import GoogleAuth
from kai.google.service import make_google_api
from kai.google.tasks import TasksProvider
from kai.store import Store
from kai.vault import MemoryBackend, Vault


@pytest.fixture
def api_env(tmp_path):
    st = Store(tmp_path / "test.db")
    audit = Audit(st)
    vault = Vault(MemoryBackend(), audit)
    fake_google = FakeGoogle("user1@gmail.com")
    fake_google.email = "user1@gmail.com"
    auth = GoogleAuth(st, vault, audit, None, endpoints=fake_google.endpoints())
    auth.set_client("test-client.apps.googleusercontent.com")
    gmail = GmailProvider(auth)
    cal = CalendarProvider(auth)
    tasks = TasksProvider(auth)

    def imap(cfg=None):
        return ImapSmtpProvider(cfg or st.get_setting("mail.imap", {}) or {}, vault)

    mail = MailRouter(st, gmail, imap, vault=vault)
    g = SimpleNamespace(auth=auth, mail=mail, gmail=gmail, calendar=cal, tasks=tasks, st=st, vault=vault, reviews=None)

    app = FastAPI()
    app.include_router(make_google_api(g, audit))
    client = TestClient(app)
    return client, g, fake_google, st, vault


def test_mail_accounts_list_and_imap_management(api_env):
    c, g, fake, st, vault = api_env
    # Initially no accounts
    r = c.get("/api/mail/accounts").json()
    assert r["accounts"] == []

    # Add IMAP account 1 (Work Outlook)
    im1 = {
        "imap_host": "outlook.office365.com",
        "smtp_host": "smtp.office365.com",
        "user": "work@company.com",
        "password": "pass-work-123",
        "from_name": "Work Account",
    }
    r1 = c.post("/api/mail/accounts/imap", json=im1).json()
    assert len(r1["accounts"]) == 1
    assert r1["accounts"][0]["email"] == "work@company.com"
    assert r1["accounts"][0]["type"] == "imap"

    # Add IMAP account 2 (Personal Fastmail)
    im2 = {
        "imap_host": "imap.fastmail.com",
        "smtp_host": "smtp.fastmail.com",
        "user": "personal@fastmail.com",
        "password": "pass-pers-456",
        "from_name": "Fastmail",
    }
    r2 = c.post("/api/mail/accounts/imap", json=im2).json()
    assert len(r2["accounts"]) == 2

    # Switch active account
    act = c.post("/api/mail/accounts/active", json={"account_id": "imap:personal@fastmail.com"}).json()
    assert act["active_account_id"] == "imap:personal@fastmail.com"

    # Delete one IMAP account
    del_r = c.delete("/api/mail/accounts/imap:work@company.com").json()
    emails = [a["email"] for a in del_r["accounts"]]
    assert "work@company.com" not in emails
    assert "personal@fastmail.com" in emails


def test_categorized_mail_flow_and_actions(api_env):
    c, g, fake, st, vault = api_env
    # Setup simulated messages returned by g.mail.search
    fake_messages = [
        {
            "id": "m1",
            "thread_id": "t1",
            "from": "Sarah Connor <sarah.manager@company.com>",
            "to": "me@company.com",
            "subject": "Urgent: Can you review the quarterly budget before 4 PM?",
            "date": "Today 10:30 AM",
            "snippet": "Hey, could you review the attached budget draft? Need your approval today.",
            "body": "Need your approval today.",
        },
        {
            "id": "m2",
            "thread_id": "t2",
            "from": "Uber Eats <deals@ubereats.com>",
            "to": "me@example.com",
            "subject": "Save 40% OFF your dinner with code FEAST40",
            "date": "Today 09:15 AM",
            "snippet": "Get 40% discount on top local restaurants. Limited time offer.",
            "body": "Use code FEAST40.",
        },
        {
            "id": "m3",
            "thread_id": "t3",
            "from": "GitHub Notifications <no-reply@github.com>",
            "to": "me@example.com",
            "subject": "Security alert: 1 vulnerability detected in repository",
            "date": "Today 08:00 AM",
            "snippet": "Dependabot found 1 high vulnerability in your package dependencies.",
            "body": "No action needed if already patched.",
        },
    ]

    async def mock_search(query, limit=10, account_id=None):
        return fake_messages

    g.mail.search = mock_search

    # Fetch categorized mail
    r = c.get("/api/mail/categorized?period=today").json()
    assert r["counts"]["total"] == 3
    assert r["counts"]["needs_reply"] == 1
    assert r["counts"]["promotional"] == 1
    assert r["counts"]["no_reply"] == 1

    items_by_cat = {item["category"]: item for item in r["items"]}
    assert items_by_cat["needs_reply"]["is_manager"] is True
    assert "reply" in items_by_cat["needs_reply"]["allowed_actions"]
    assert "delete" in items_by_cat["promotional"]["allowed_actions"]
    assert "delete" in items_by_cat["no_reply"]["allowed_actions"]

    # Test Suggest Reply
    reply_req = {
        "from_addr": items_by_cat["needs_reply"]["from"],
        "subject": items_by_cat["needs_reply"]["subject"],
        "body": items_by_cat["needs_reply"]["body"],
        "tone": "confirming",
        "instruction": "I'll review and send my comments by 3:30 PM.",
    }
    sug = c.post("/api/mail/suggest-reply", json=reply_req).json()
    assert "Re:" in sug["draft_subject"]
    assert "3:30 PM" in sug["draft_body"]

    # Test Dismiss Action
    d_res = c.post("/api/mail/action", json={"message_id": "m3", "action": "dismiss"}).json()
    assert d_res["ok"] is True
    # Next fetch filters out dismissed
    r2 = c.get("/api/mail/categorized?period=today").json()
    remaining_ids = [i["id"] for i in r2["items"]]
    assert "m3" not in remaining_ids
    assert "m1" in remaining_ids

    # Test Batch Action (e.g. archive all promotional)
    b_res = c.post("/api/mail/batch-action", json={"message_ids": ["m2"], "action": "dismiss"}).json()
    assert b_res["count"] == 1
    r3 = c.get("/api/mail/categorized?period=today").json()
    remaining_ids3 = [i["id"] for i in r3["items"]]
    assert "m2" not in remaining_ids3
    assert "m1" in remaining_ids3


def _add_imap(c, user, host):
    return c.post("/api/mail/accounts/imap", json={
        "imap_host": host, "smtp_host": host.replace("imap", "smtp"), "user": user,
        "password": "pw-" + user, "from_name": user,
    }).json()


def test_active_imap_account_resolves_to_itself_not_last_added(api_env):
    """PMB-01: with two IMAP accounts, the provider for the active one must be that account (MB-1.3)."""
    c, g, fake, st, vault = api_env
    _add_imap(c, "work@company.com", "imap.company.com")
    _add_imap(c, "personal@fastmail.com", "imap.fastmail.com")  # last added becomes legacy `mail.imap`
    c.post("/api/mail/accounts/active", json={"account_id": "imap:work@company.com"})
    assert g.mail.provider().account_id() == "imap:work@company.com"
    assert g.mail.account_id() == "imap:work@company.com"
    assert g.mail.resolve_provider("imap:personal@fastmail.com").account_id() == "imap:personal@fastmail.com"
    assert g.mail.resolve_provider("imap:work@company.com").account_id() == "imap:work@company.com"


def test_google_active_route_accepts_prefixed_id(api_env):
    """PMB-01: /api/google/accounts/active takes an email or a `google:` account id."""
    c, g, fake, st, vault = api_env
    from kai.google.oauth import GoogleAuth  # noqa: F401
    st.conn.execute(
        "insert into google_account(email, scopes, connected_at, status) values (?,?,?,?)",
        ("user1@gmail.com", "[]", "2026-01-01T00:00:00", "connected"),
    )
    st.conn.commit()
    r = c.post("/api/google/accounts/active", json={"account_id": "google:user1@gmail.com"})
    assert r.status_code == 200
