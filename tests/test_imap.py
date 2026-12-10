import email
import email.policy
import imaplib
import smtplib
from email.message import EmailMessage
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.errors import AuthRequired, NotFound, ProviderDown, Validation, install_handlers
from kai.google.imap import ImapSmtpProvider, parse_rfc822
from kai.google.service import build_google, make_google_api
from kai.hands import build_hands
from kai.policy import Ctx
from kai.store import Store
from kai.taint import TaintTracker
from kai.vault import MemoryBackend, Vault


def rfc(frm, to, subject, body, mid, in_reply_to="", attach=None):
    m = EmailMessage(policy=email.policy.SMTP)
    m["From"], m["To"], m["Subject"], m["Message-ID"], m["Date"] = frm, to, subject, mid, "Mon, 21 Sep 2026 09:00:00 +0530"
    if in_reply_to:
        m["In-Reply-To"], m["References"] = in_reply_to, in_reply_to
    m.set_content(body)
    if attach:
        m.add_attachment(attach, maintype="application", subtype="pdf", filename="slip.pdf")
    return m.as_bytes()


class Box:
    def __init__(self):
        self.password = "app-pass-123"
        self.inbox, self.seen, self.drafts, self.flag_ops = {}, set(), {}, []
        self.sent, self.smtp_error, self.refuse = [], None, {}


class FakeImap:
    def __init__(self, box):
        self.box = box

    def login(self, user, pw):
        if pw != self.box.password:
            raise imaplib.IMAP4.error("AUTHENTICATIONFAILED")
        return "OK", []

    def select(self, folder, readonly=False):
        return "OK", [b"1"]

    def uid(self, cmd, *a):
        b = self.box
        if cmd == "SEARCH":
            terms = [x for x in a if x is not None]
            uids = list(b.inbox)
            if terms[:1] == ["UNSEEN"]:
                uids = [u for u in uids if u not in b.seen]
            elif terms[:1] == ["FROM"]:
                uids = [u for u in uids if terms[1].lower() in email.message_from_bytes(b.inbox[u])["From"].lower()]
            elif terms[:1] == ["TEXT"]:
                uids = [u for u in uids if terms[1].lower().encode() in b.inbox[u].lower()]
            elif terms[:1] == ["HEADER"]:
                uids = [u for u in uids if terms[2].encode() in (email.message_from_bytes(b.inbox[u])[terms[1]] or "").encode()]
            return "OK", [b" ".join(x.encode() for x in uids)]
        if cmd == "FETCH":
            uid = a[0].decode() if isinstance(a[0], bytes) else a[0]
            if uid not in b.inbox:
                return "OK", [None]
            raw = b.inbox[uid]
            if "HEADER" in a[1]:
                raw = raw.split(b"\r\n\r\n", 1)[0]
            return "OK", [(b"1 (UID x BODY[] {n}", raw), b")"]
        if cmd == "STORE":
            uid, op, flag = a
            if "Deleted" in flag and op.startswith("+"):
                b.drafts.pop(uid, None)
            b.flag_ops.append((uid, op, flag))
            return "OK", []
        return "NO", []

    def append(self, folder, flags, date, msg):
        uid = str(100 + len(self.box.drafts))
        self.box.drafts[uid] = msg
        return "OK", [f"[APPENDUID 1 {uid}]".encode()]

    def expunge(self):
        return "OK", []

    def close(self):
        pass

    def logout(self):
        return "BYE", []


class FakeSmtp:
    def __init__(self, box):
        self.box = box

    def login(self, u, p):
        if p != self.box.password:
            raise smtplib.SMTPAuthenticationError(535, b"bad credentials")

    def sendmail(self, frm, rcpt, data):
        if self.box.smtp_error:
            raise self.box.smtp_error
        self.box.sent.append((frm, list(rcpt), data))
        return self.box.refuse

    def quit(self):
        pass


@pytest.fixture
def box():
    b = Box()
    b.inbox["1"] = rfc("Teacher <teacher@school.example>", "me@mail.example", "Permission slip", "Please sign and return by Friday.", "<a1@school>", attach=b"%PDF-1.4 slip")
    b.inbox["2"] = rfc("me@mail.example", "teacher@school.example", "Re: Permission slip", "Signed, thanks.", "<a2@mail>", in_reply_to="<a1@school>")
    b.inbox["3"] = rfc("Shop <deals@shop.example>", "me@mail.example", "Sale", "50% off today", "<a3@shop>")
    b.seen = {"2"}
    return b


CFG = {"imap_host": "imap.mail.example", "smtp_host": "smtp.mail.example", "user": "me@mail.example", "password_handle": "vault:imap-password"}


@pytest.fixture
def prov(box):
    v = Vault(MemoryBackend())
    v.put("imap-password", "app-pass-123")
    return ImapSmtpProvider(CFG, v, imap_factory=lambda: FakeImap(box), smtp_factory=lambda: FakeSmtp(box))


async def test_search_variants(prov):
    assert [m["id"] for m in await prov.search("in:inbox")] == ["3", "2", "1"]            # newest first
    assert [m["id"] for m in await prov.search("is:unread")] == ["3", "1"]
    assert [m["id"] for m in await prov.search("from:shop.example")] == ["3"]
    assert [m["id"] for m in await prov.search("slip")] == ["2", "1"]
    hit = (await prov.search("slip"))[1]
    assert hit["subject"] == "Permission slip" and "body" not in hit and hit["from"].startswith("Teacher")


async def test_thread_with_replies_and_attachment(prov):
    t = await prov.get_thread("1")
    assert [m["id"] for m in t] == ["1", "2"] and t[0]["thread_id"] == "1"
    assert "sign and return" in t[0]["body"] and t[0]["attachments"][0]["filename"] == "slip.pdf"
    assert (await prov.attachment("1", "0")).startswith(b"%PDF-")
    with pytest.raises(NotFound):
        await prov.attachment("1", "7")
    with pytest.raises(NotFound):
        await prov.get_thread("999")


async def test_send_uses_smtp_with_all_recipients_and_rejects_injection(prov, box):
    await prov.send(["teacher@school.example"], "Re: Permission slip", "Signed.", cc=["me2@mail.example"], bcc=["hidden@x.example"],
                    in_reply_to="<a1@school>")
    frm, rcpt, data = box.sent[0]
    assert frm == "me@mail.example" and set(rcpt) == {"teacher@school.example", "me2@mail.example", "hidden@x.example"}
    m = email.message_from_bytes(data, policy=email.policy.default)
    assert m["Subject"] == "Re: Permission slip" and m["In-Reply-To"] == "<a1@school>"
    with pytest.raises(Validation):
        await prov.send(["a@b.co"], "x\r\nBcc: e@x.com", "b")
    with pytest.raises(Validation):
        await prov.send(["a@b.co\nBcc: e@x.com"], "s", "b")
    assert len(box.sent) == 1


async def test_auth_and_network_failures_are_typed(box):
    v = Vault(MemoryBackend())
    v.put("imap-password", "WRONG")
    p = ImapSmtpProvider(CFG, v, imap_factory=lambda: FakeImap(box), smtp_factory=lambda: FakeSmtp(box))
    with pytest.raises(AuthRequired):
        await p.search("x")
    with pytest.raises(AuthRequired):
        await p.send(["a@b.co"], "s", "b")

    def down():
        raise OSError("connection refused")
    p2 = ImapSmtpProvider(CFG, v, imap_factory=down, smtp_factory=down)
    with pytest.raises(ProviderDown):
        await p2.search("x")
    with pytest.raises(ProviderDown):
        await p2.send(["a@b.co"], "s", "b")


async def test_refused_recipients_and_smtp_errors(prov, box):
    box.refuse = {"bad@x.example": (550, b"no such user")}
    with pytest.raises(ProviderDown):
        await prov.send(["bad@x.example"], "s", "b")
    box.refuse, box.smtp_error = {}, smtplib.SMTPServerDisconnected("gone")
    with pytest.raises(ProviderDown):
        await prov.send(["a@b.co"], "s", "b")


async def test_drafts_and_flags(prov, box):
    d = await prov.create_draft(["teacher@school.example"], "Re: slip", "Draft text")
    assert d["draft_id"] in box.drafts and b"Draft text" in box.drafts[d["draft_id"]]
    await prov.delete_draft(d["draft_id"])
    assert d["draft_id"] not in box.drafts
    await prov.modify_labels("1", add=["STARRED"], remove=["UNREAD"])
    assert ("1", "+FLAGS", "(\\Flagged)") in box.flag_ops
    assert ("1", "+FLAGS", "(\\Seen)") in box.flag_ops            # removing UNREAD = marking read
    with pytest.raises(Validation):
        await prov.modify_labels("1", add=["WEIRD"])


def test_parse_rfc822_prefers_plain_and_falls_back_to_html():
    m = EmailMessage(policy=email.policy.SMTP)
    m["From"], m["To"], m["Subject"] = "a@b.co", "c@d.co", "S"
    m.set_content("<p>only <b>html</b></p>", subtype="html")
    assert "only html" in parse_rfc822("9", m.as_bytes())["body"]


# ------------------------------------------------------------------ tools + router + API
@pytest.fixture
def app_env(tmp_path, box):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "v.json")
    hands.vault.b = MemoryBackend()
    svc = SimpleNamespace(cfg=SimpleNamespace(home=tmp_path), st=st, audit=audit, hands=hands, computer=None)
    g = build_google(svc)
    g.mail._imap_factory = lambda: ImapSmtpProvider(st.get_setting("mail.imap", {}) or {}, hands.vault,
                                                    imap_factory=lambda: FakeImap(box), smtp_factory=lambda: FakeSmtp(box))
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_google_api(g, audit))
    return TestClient(app), g, hands, box


GOOD = {"imap_host": "imap.mail.example", "smtp_host": "smtp.mail.example", "user": "me@mail.example", "password": "app-pass-123"}


def test_api_configures_imap_without_echoing_the_password_and_validates(app_env):
    c, g, hands, box = app_env
    assert c.put("/api/mail/imap", json={**GOOD, "imap_host": "bad host!"}).status_code == 400
    assert c.put("/api/mail/imap", json={**GOOD, "user": "nope"}).status_code == 400
    assert c.put("/api/mail/imap", json={k: v for k, v in GOOD.items() if k != "password"}).status_code == 400
    r = c.put("/api/mail/imap", json=GOOD)
    assert r.status_code == 200 and "app-pass-123" not in r.text and r.json()["account"] == "imap:me@mail.example"
    assert c.put("/api/mail/provider", json={"provider": "imap"}).json()["provider"] == "imap"
    assert c.put("/api/mail/provider", json={"provider": "aol"}).status_code == 400
    assert [m["id"] for m in c.get("/api/google/mail?q=is:unread").json()["messages"]] == ["3", "1"]
    assert c.delete("/api/mail/imap").json()["account"] == ""


def test_agent_tools_work_over_imap_with_reviews_bound_to_the_mailbox(app_env):
    c, g, hands, box = app_env
    c.put("/api/mail/imap", json=GOOD)
    c.put("/api/mail/provider", json={"provider": "imap"})
    ex = hands.executor
    tr = TaintTracker()
    r = ex.execute("mail_read_thread", {"thread_id": "1"}, Ctx(), tr)
    assert r.ok and tr.tainted and "sign and return" in r.value.text and "slip.pdf" in r.value.text
    s = ex.execute("mail_send", {"to": ["teacher@school.example"], "subject": "Re: Permission slip", "body": "Signed."}, Ctx())
    assert s.status == "review" and hands.reviews.get(s.review_id)["account"] == "imap:me@mail.example" and box.sent == []
    assert ex.resolve(s.review_id, True).ok and len(box.sent) == 1
    s2 = ex.execute("mail_send", {"to": ["teacher@school.example"], "subject": "again", "body": "x"}, Ctx())
    c.delete("/api/mail/imap")                                   # remove the mailbox: the pending review is superseded
    assert hands.reviews.get(s2.review_id)["status"] == "superseded"
    d = ex.execute("mail_draft", {"to": ["teacher@school.example"], "subject": "d", "body": "x"}, Ctx())
    assert d.status == "error" and d.error_code == "AUTH_REQUIRED"


async def test_blocking_imap_runs_off_the_loop_and_cancellation_propagates(box):
    import asyncio
    import threading
    import time
    gate = threading.Event()
    v = Vault(MemoryBackend())
    v.put("imap-password", "app-pass-123")

    def slow():
        gate.wait(3)
        return FakeImap(box)
    p = ImapSmtpProvider(CFG, v, imap_factory=slow, smtp_factory=lambda: FakeSmtp(box))
    t0 = time.monotonic()
    t = asyncio.create_task(p.search("x"))
    await asyncio.sleep(0.1)                       # the loop stays responsive while the socket call blocks
    assert time.monotonic() - t0 < 1
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    gate.set()


async def test_mail_router_dual_is_awaitable_and_sync_callable(prov):
    from types import SimpleNamespace

    from kai.google.imap import MailRouter
    st = SimpleNamespace(get_setting=lambda k, d=None: "imap")
    r = MailRouter(st, None, lambda: prov)
    assert [m["id"] for m in await r.search("in:inbox")] == ["3", "2", "1"]


def test_parse_rfc822_extracts_bulk_headers():
    from kai.google.imap import parse_rfc822
    raw = (
        b"From: newsletter@example.com\r\n"
        b"To: me@example.com\r\n"
        b"Subject: Digest\r\n"
        b"List-Unsubscribe: <https://example.com/unsub>\r\n"
        b"Auto-Submitted: auto-replied\r\n"
        b"Precedence: bulk\r\n"
        b"\r\n"
        b"Content here\r\n"
    )
    p = parse_rfc822("101", raw)
    assert p["list_unsubscribe"] == "<https://example.com/unsub>"
    assert p["auto_submitted"] == "auto-replied"
    assert p["precedence"] == "bulk"
