from types import SimpleNamespace

import pytest

from kai.audit import Audit
from kai.chat_cards import CardCommands, TurnContext
from kai.google.calendar import CalendarProvider
from kai.google.fakeserver import FakeGoogle, message
from kai.google.gmail import GmailProvider
from kai.google.imap import ImapSmtpProvider, MailRouter
from kai.google.oauth import GoogleAuth
from kai.google.tools import register_google_tools
from kai.hands import build_hands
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


@pytest.fixture
def pmb05_env(tmp_path):
    st = Store(tmp_path / "test.db")
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "v.json")
    hands.vault.b = MemoryBackend()

    fake = FakeGoogle("work@gmail.com")
    auth = GoogleAuth(st, hands.vault, audit, hands.reviews, endpoints=fake.endpoints())
    auth.set_client("test-client.apps.googleusercontent.com")
    code, state = fake.authorize(auth.begin(["mail.read"]))
    auth.complete(code, state)
    gmail = GmailProvider(auth)
    fake.messages["wm1"] = message("wm1", "wt1", "Boss <boss@work.com>", "work@gmail.com", "Q4 Budget", "Review")

    imap_stub = _StubImap("pers@fastmail.com", [{
        "id": "pm1",
        "thread_id": "pt1",
        "from": "Friend <friend@example.com>",
        "to": "pers@fastmail.com",
        "subject": "Dinner",
        "date": "2026-12-02",
        "snippet": "Pizza?",
        "body": "Pizza?",
        "attachments": [],
    }])
    st.set_setting("mail.imap_accounts", [{"id": "imap:pers@fastmail.com", "user": "pers@fastmail.com"}])

    mail = MailRouter(st, gmail, lambda cfg=None: ImapSmtpProvider(cfg or {}, hands.vault), vault=hands.vault)
    orig = mail._imap_for
    mail._imap_for = lambda aid: imap_stub if aid == "imap:pers@fastmail.com" else orig
    mail.set_account_prefs("google:work@gmail.com", {"label": "Work"})
    mail.set_account_prefs("imap:pers@fastmail.com", {"label": "Personal"})

    register_google_tools(hands.registry, auth, mail, CalendarProvider(auth))
    cc = CardCommands(hands, mail=mail)
    yield SimpleNamespace(cc=cc)
    fake.stop()


async def test_chat_cards_mail_mailbox_hints_and_account_chips(pmb05_env):
    cc = pmb05_env.cc

    # 1. No hint -> fans out across both mailboxes and tags cards with account + account_label
    _, cards_all = await cc.run("mail", "in:inbox")
    assert {c["account"] for c in cards_all} == {"google:work@gmail.com", "imap:pers@fastmail.com"}
    assert {c["account_label"] for c in cards_all} == {"Work", "Personal"}

    # 2. Label prefix hint: "/mail work: budget"
    _, cards_work = await cc.run("mail", "work: budget")
    assert len(cards_work) == 1
    assert cards_work[0]["account"] == "google:work@gmail.com"
    assert cards_work[0]["account_label"] == "Work"

    # 3. @label hint: "/mail @personal dinner"
    _, cards_pers = await cc.run("mail", "@personal dinner")
    assert len(cards_pers) == 1
    assert cards_pers[0]["account"] == "imap:pers@fastmail.com"
    assert cards_pers[0]["account_label"] == "Personal"

    # 4. Ordinal preserves account_id
    ctx = TurnContext(last_cards=cards_all)
    _, cards_ord = await cc.run("mail", "the first one", ctx=ctx)
    assert len(cards_ord) == 1
