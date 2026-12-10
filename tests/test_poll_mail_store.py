"""PMS-07 / MS-08: poll_mail syncs into the store and announces only mail that really arrived; the ideas source reads the store."""
import email.utils
from types import SimpleNamespace

import pytest

from kai.audit import Audit
from kai.automation.service import poll_mail
from kai.events import EventBus
from kai.google.fakeserver import FakeGoogle, message
from kai.google.gmail import GmailProvider
from kai.google.imap import ImapSmtpProvider, MailRouter
from kai.google.mailstore import MailStore
from kai.google.mailsyncsvc import MailSyncService
from kai.google.mailtriage import MailTriage
from kai.google.oauth import GoogleAuth
from kai.hands import build_hands
from kai.store import Store
from kai.vault import MemoryBackend

ACCT = "google:me@example.com"


def mail(mid, subject="Hello"):
    m = message(mid, f"t-{mid}", "Bob <bob@acme.com>", "me@example.com", subject, "Can you look at this?", date=email.utils.formatdate(usegmt=True))
    m["labelIds"] = ["INBOX", "UNREAD"]
    return m


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "p.db")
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
    sync = MailSyncService(router, ms, MailTriage(ms, lambda: None), settings=st.get_setting)
    google = SimpleNamespace(mail=router, mailsync=sync, auth=auth)
    bus = EventBus(st) if False else None
    published = []
    auto = SimpleNamespace(bus=SimpleNamespace(st=st, publish=lambda kind, payload, dedupe=None: published.append((kind, payload, dedupe))),
                           observer=None)
    yield SimpleNamespace(google=google, auto=auto, published=published, fake=fake, ms=ms, sync=sync, st=st, bus=bus)
    fake.stop()


async def test_mail_that_existed_before_the_first_sync_is_not_announced(env):
    env.fake.deliver(mail("old1"))
    env.fake.deliver(mail("old2"))
    await poll_mail(env.auto, env.google)
    assert env.published == [] and env.ms.message_count(ACCT) == 2
    assert env.ms.unnotified(ACCT) == []


async def test_only_mail_that_arrives_later_is_announced_once(env):
    env.fake.deliver(mail("old1"))
    await poll_mail(env.auto, env.google)
    env.fake.deliver(mail("new1", "Fresh question"))
    start = len(env.fake.log)
    await poll_mail(env.auto, env.google)
    assert [p[0] for p in env.published] == ["mail.arrived"]
    kind, payload, dedupe = env.published[0]
    assert payload["id"] == "new1" and payload["account"] == ACCT and payload["subject"] == "Fresh question" and "bob@acme.com" in payload["from"]
    assert dedupe == f"mail:{ACCT}:new1"
    assert ("GET", "/gmail/v1/users/me/messages") not in env.fake.log[start:]          # history only, no inbox listing
    await poll_mail(env.auto, env.google)
    assert len(env.published) == 1                                                      # not announced twice


async def test_dismissed_or_already_read_mail_is_not_announced(env):
    await poll_mail(env.auto, env.google)
    env.fake.deliver(mail("n1"))
    env.fake.deliver(mail("n2"))
    await env.sync.sync(ACCT)                                       # the page synced first
    env.ms.set_fields(ACCT, "n1", dismissed=1)
    env.ms.set_fields(ACCT, "n2", labels=["INBOX"])                 # read
    await poll_mail(env.auto, env.google)
    assert env.published == []


async def test_a_long_gap_announces_only_the_last_two_days_and_at_most_25(env):
    await poll_mail(env.auto, env.google)
    for i in range(30):
        env.fake.deliver(mail(f"n{i}"))
    await poll_mail(env.auto, env.google)
    assert len(env.published) == 25 and env.ms.unnotified(ACCT, 0) == []
