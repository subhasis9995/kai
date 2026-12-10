from types import SimpleNamespace

import pytest

from kai.audit import Audit
from kai.google.calendar import CalendarProvider
from kai.google.fakeserver import FakeGoogle, message
from kai.google.gmail import GmailProvider
from kai.google.imap import ImapSmtpProvider, MailRouter
from kai.google.oauth import GoogleAuth
from kai.google.tools import register_google_tools
from kai.hands import build_hands
from kai.policy import Ctx
from kai.store import Store
from kai.vault import MemoryBackend


class _FakeImapProvider:
    """In-memory IMAP/SMTP provider stub for multi-mailbox tool tests."""

    def __init__(self, user: str, messages: list[dict] | None = None):
        self.user = user
        self.messages = messages or []
        self.sent: list[dict] = []
        self.drafts: list[dict] = []

    def account_id(self) -> str:
        return f"imap:{self.user}"

    async def search(self, query: str, limit: int = 10) -> list[dict]:
        return list(self.messages[:limit])

    async def get_thread(self, thread_id: str) -> list[dict]:
        return [m for m in self.messages if m.get("thread_id") == thread_id]

    async def attachment(self, message_id: str, attachment_id: str) -> bytes:
        return b"imap-attachment-bytes"

    async def create_draft(self, to, subject, body, **kw) -> dict:
        did = f"imap-draft-{len(self.drafts) + 1}"
        self.drafts.append({"draft_id": did, "to": to, "subject": subject, "body": body, **kw})
        return {"draft_id": did}

    async def delete_draft(self, draft_id: str):
        self.drafts = [d for d in self.drafts if d["draft_id"] != draft_id]

    async def send(self, to, subject, body, **kw) -> dict:
        mid = f"imap-sent-{len(self.sent) + 1}"
        self.sent.append({"message_id": mid, "to": to, "subject": subject, "body": body, **kw})
        return {"message_id": mid, "thread_id": kw.get("thread_id") or mid}

    async def modify_labels(self, message_id: str, add=(), remove=()) -> dict:
        return {"ok": True}


@pytest.fixture
def two_box_env(tmp_path):
    st = Store(tmp_path / "test.db")
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "v.json")
    hands.vault.b = MemoryBackend()

    fake_google = FakeGoogle("work@gmail.com")
    auth = GoogleAuth(st, hands.vault, audit, hands.reviews, endpoints=fake_google.endpoints())
    auth.set_client("test-client.apps.googleusercontent.com")
    code, state = fake_google.authorize(auth.begin(["mail.read", "mail.compose", "mail.send"]))
    auth.complete(code, state)
    gmail = GmailProvider(auth)

    imap_msgs = [
        {
            "id": "im1",
            "thread_id": "it1",
            "from": "Friend <friend@example.com>",
            "to": "pers@fastmail.com",
            "subject": "Weekend hike",
            "date": "2026-12-02",
            "snippet": "Are you free Saturday?",
            "body": "Are you free Saturday?",
            "attachments": [{"id": "att0", "filename": "map.pdf", "mime": "application/pdf", "size": 21}],
        },
    ]
    imap_stub = _FakeImapProvider("pers@fastmail.com", imap_msgs)
    st.set_setting("mail.imap_accounts", [{
        "id": "imap:pers@fastmail.com",
        "user": "pers@fastmail.com",
        "imap_host": "imap.fastmail.com",
        "smtp_host": "smtp.fastmail.com",
    }])

    def imap_factory(cfg=None):
        return ImapSmtpProvider(cfg or {}, hands.vault)

    mail = MailRouter(st, gmail, imap_factory, vault=hands.vault)
    orig_imap_for = mail._imap_for

    def patched_imap_for(account_id: str):
        if account_id == "imap:pers@fastmail.com":
            return imap_stub
        return orig_imap_for(account_id)

    mail._imap_for = patched_imap_for
    mail.set_account_prefs("google:work@gmail.com", {"label": "Work", "is_default_sender": True})
    mail.set_account_prefs("imap:pers@fastmail.com", {"label": "Personal"})

    cal = CalendarProvider(auth)
    register_google_tools(hands.registry, auth, mail, cal, computer=None, documents=lambda: None)

    yield SimpleNamespace(st=st, hands=hands, mail=mail, auth=auth, fake_google=fake_google, imap=imap_stub)
    fake_google.stop()


def test_mail_search_fans_out_and_respects_agent_access(two_box_env):
    env = two_box_env
    env.fake_google.messages["gm1"] = message("gm1", "gt1", "Boss <boss@work.com>", "work@gmail.com", "Q4 OKRs", "Please review")

    res = env.hands.executor.execute("mail_search", {"query": "in:inbox", "limit": 10}, Ctx())
    assert res.ok
    rows = res.value.data
    accounts = {r["account"] for r in rows}
    assert accounts == {"google:work@gmail.com", "imap:pers@fastmail.com"}
    assert "[Work]" in res.value.text and "[Personal]" in res.value.text

    # Setting agent_access=off excludes Personal from fan-out and blocks direct search
    env.mail.set_account_prefs("imap:pers@fastmail.com", {"agent_access": "off"})
    res2 = env.hands.executor.execute("mail_search", {"query": "in:inbox", "limit": 10}, Ctx())
    assert {r["account"] for r in res2.value.data} == {"google:work@gmail.com"}

    blocked = env.hands.executor.execute("mail_search", {"query": "in:inbox", "account_id": "imap:pers@fastmail.com"}, Ctx())
    assert blocked.status == "error" and blocked.error_code == "VALIDATION"


def test_mail_read_thread_and_send_use_account_id_and_review_binding(two_box_env):
    env = two_box_env
    # Read thread from Personal (IMAP)
    t_res = env.hands.executor.execute("mail_read_thread", {"thread_id": "it1", "account_id": "imap:pers@fastmail.com"}, Ctx())
    assert t_res.ok and "Weekend hike" in t_res.value.text

    # Send reply from Personal (non-default sender!) -> creates review bound to imap:pers@fastmail.com
    s_res = env.hands.executor.execute("mail_send", {
        "account_id": "imap:pers@fastmail.com",
        "to": ["friend@example.com"],
        "subject": "Re: Weekend hike",
        "body": "Count me in!",
        "thread_id": "it1",
    }, Ctx())
    assert s_res.status == "review"
    rv = env.hands.reviews.get(s_res.review_id)
    assert rv["account"] == "imap:pers@fastmail.com"

    # Approve -> Executor.resolve passes rv["args"] to account_fn, so it succeeds and sends via IMAP
    approved = env.hands.executor.resolve(s_res.review_id, True)
    assert approved.ok
    assert "Personal" in str(approved.value)
    assert len(env.imap.sent) == 1


def test_cross_mailbox_reply_refused_unless_explicit_and_removal_invalidates_review(two_box_env):
    env = two_box_env
    # Learn that it1 belongs to imap:pers@fastmail.com
    env.hands.executor.execute("mail_read_thread", {"thread_id": "it1", "account_id": "imap:pers@fastmail.com"}, Ctx())

    # Trying to reply to it1 from google:work@gmail.com without allow_cross_mailbox is refused
    bad = env.hands.executor.execute("mail_send", {
        "account_id": "google:work@gmail.com",
        "to": ["friend@example.com"],
        "subject": "Re: Weekend hike",
        "body": "Wrong box",
        "thread_id": "it1",
    }, Ctx())
    assert bad.status == "error" and bad.error_code == "VALIDATION"

    # Explicit allow_cross_mailbox=True is allowed (goes to review)
    ok_rv = env.hands.executor.execute("mail_send", {
        "account_id": "google:work@gmail.com",
        "to": ["friend@example.com"],
        "subject": "Re: Weekend hike",
        "body": "Sending from work",
        "thread_id": "it1",
        "allow_cross_mailbox": True,
    }, Ctx())
    assert ok_rv.status == "review"

    # Removing the IMAP mailbox invalidates a pending review for that mailbox
    s_res = env.hands.executor.execute("mail_send", {
        "account_id": "imap:pers@fastmail.com",
        "to": ["friend@example.com"],
        "subject": "Re: Weekend hike",
        "body": "Pending",
        "thread_id": "it1",
    }, Ctx())
    assert s_res.status == "review"
    env.st.set_setting("mail.imap_accounts", [])
    from kai.errors import Conflict
    with pytest.raises(Conflict):
        env.hands.executor.resolve(s_res.review_id, True)


def test_own_address_check_covers_all_mailboxes_and_draft_names_mailbox(two_box_env):
    env = two_box_env
    # Replying to our secondary address (pers@fastmail.com) from Work is still replying to ourselves
    bad = env.hands.executor.execute("mail_draft", {
        "account_id": "google:work@gmail.com",
        "to": ["pers@fastmail.com"],
        "subject": "Re: Test",
        "body": "Oops",
        "thread_id": "gt1",
    }, Ctx())
    assert bad.status == "error" and bad.error_code == "VALIDATION"

    # Valid draft names the mailbox label
    good = env.hands.executor.execute("mail_draft", {
        "account_id": "google:work@gmail.com",
        "to": ["boss@work.com"],
        "subject": "Re: Q4 OKRs",
        "body": "Looks good",
        "thread_id": "gt1",
    }, Ctx())
    assert good.ok
    assert "Drafts of Work" in str(good.value)
