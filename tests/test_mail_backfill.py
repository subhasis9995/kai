"""PMS-09 / MS-10: older mail loads on request, a page at a time, below the stored window - Gmail and IMAP, with retention as the limit."""
import datetime as dt
import re
from types import SimpleNamespace

from kai.google.mailstore import MailStore
from kai.google.mailsync import GmailSync, ImapSync
from kai.google.mailsyncsvc import MailSyncService
from kai.google.mailtriage import MailTriage
from kai.store import Store

NOW = int(dt.datetime(2026, 12, 2, 12, 0, tzinfo=dt.UTC).timestamp())
DAY = 86400
G = "google:me@x.com"
I = "imap:me@y.com"  # noqa: E741
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def meta(i, age):
    return {"id": f"m{i}", "thread_id": f"t{i}", "from": f"A <a{i}@x.com>", "to": "me", "subject": f"S{i}", "snippet": "", "labels": ["INBOX"],
            "date_ts": NOW - int(age * DAY), "list_unsubscribe": "", "auto_submitted": "", "precedence": ""}


class FakeGmail:
    def __init__(self, ages):
        self.msgs = {f"m{i}": meta(i, a) for i, a in enumerate(ages, 1)}
        self.queries = []

    async def profile(self):
        return {"history_id": "1"}

    async def list_ids(self, q, page_token="", limit=500):
        self.queries.append(q)
        hi = int(m.group(1)) if (m := re.search(r"before:(\d+)", q)) else 10**12
        lo = NOW - int(m.group(1)) * DAY if (m := re.search(r"newer_than:(\d+)d", q)) else int(m.group(1)) if (m := re.search(r"after:(\d+)", q)) else 0
        ids = [x["id"] for x in sorted(self.msgs.values(), key=lambda x: -x["date_ts"]) if lo <= x["date_ts"] < hi]
        return ids[:limit], ""

    async def get_meta(self, ids):
        return [dict(self.msgs[i]) for i in ids]

    async def history(self, start, page_token=""):
        return {"added": [], "deleted": [], "changed": [], "next": "", "history_id": "1"}


def gmail_env(tmp_path, ages):
    st = Store(tmp_path / "b.db")
    ms = MailStore(st)
    prov = FakeGmail(ages)
    return ms, prov, GmailSync(ms, prov, G, clock=lambda: NOW, window_days=7)


async def test_gmail_backfill_pages_below_the_window_until_the_mailbox_ends(tmp_path):
    ms, prov, sync = gmail_env(tmp_path, [1, 2, 10, 11, 12, 40, 41])
    await sync.run()
    assert sorted(ms.ids_since(G, 0)) == ["m1", "m2"] and ms.sync_get(G)["backfill_floor_ts"] == NOW - 7 * DAY
    a = await sync.backfill(count=2, max_pages=1)
    assert (a["added"], a["complete"], a["pages"]) == (2, False, 1) and a["floor_ts"] == NOW - 11 * DAY
    assert ms.get(G, "m3") and ms.get(G, "m4") and ms.get(G, "m5") is None
    b = await sync.backfill(count=2, max_pages=1)
    assert b["added"] == 2 and b["floor_ts"] == NOW - 40 * DAY
    c = await sync.backfill(count=2, max_pages=1)
    assert c["added"] == 1 and c["complete"] is True and ms.sync_get(G)["backfill_floor_ts"] == 1
    assert (await sync.backfill(count=2))["pages"] == 0                    # nothing more to load


async def test_gmail_backfill_stops_at_the_requested_date(tmp_path):
    ms, prov, sync = gmail_env(tmp_path, [1, 10, 11, 12, 40, 41])
    await sync.run()
    out = await sync.backfill(count=2, until_ts=NOW - 30 * DAY)
    assert out["pages"] == 2 and out["added"] == 3 and out["floor_ts"] == NOW - 30 * DAY and not out["complete"]
    assert ms.get(G, "m5") is None                                          # the 40-day-old one is beyond the request


async def test_backfill_before_the_first_sync_does_nothing(tmp_path):
    ms, prov, sync = gmail_env(tmp_path, [1, 20])
    out = await sync.backfill()
    assert out["added"] == 0 and out["skipped"] and prov.queries == []


class FakeImap:
    def __init__(self, box):
        self.box = box

    def login(self, u, p):
        return "OK", []

    def select(self, f, readonly=False):
        return "OK", [b"1"]

    def response(self, name):
        return name, [str({"UIDVALIDITY": 5, "UIDNEXT": max(self.box, default=0) + 1}[name]).encode()]

    def uid(self, cmd, *a):
        b = self.box
        if cmd == "SEARCH":
            t = [x for x in a if x is not None]
            if t[0] == "SINCE":
                d, mon, y = t[1].split("-")
                day = dt.date(int(y), MONTHS.index(mon) + 1, int(d))
                return "OK", [b" ".join(str(u).encode() for u in sorted(b) if dt.datetime.fromtimestamp(b[u], dt.UTC).date() >= day)]
            lo, hi = t[1].split(":")
            hi = max(b, default=0) if hi == "*" else int(hi)
            return "OK", [b" ".join(str(u).encode() for u in sorted(b) if int(lo) <= u <= hi)]
        ids = [int(x) for x in a[0].split(",")]
        out = []
        for u in ids:
            if u in b:
                when = dt.datetime.fromtimestamp(b[u], dt.UTC)
                stamp = when.strftime("%d-") + MONTHS[when.month - 1] + when.strftime("-%Y %H:%M:%S +0000")
                raw = f"From: A <a{u}@x.com>\r\nSubject: S{u}\r\nDate: Mon, 21 Sep 2026 09:00:00 +0000\r\n\r\n".encode()
                out += [(f'{u} (UID {u} FLAGS () INTERNALDATE "{stamp}" BODY[HEADER] {{{len(raw)}}}'.encode(), raw), b")"]
        return "OK", out

    def close(self):
        pass

    def logout(self):
        return "BYE", []


async def test_imap_backfill_walks_down_the_uids(tmp_path):
    from kai.google.imap import ImapSmtpProvider
    from kai.vault import MemoryBackend, Vault
    st = Store(tmp_path / "i.db")
    ms = MailStore(st)
    ages = {1: 60, 2: 50, 3: 40, 4: 20, 5: 3, 6: 2, 7: 1}          # uid -> age in days; uids 5..7 are inside the window
    box = {u: NOW - a * DAY for u, a in ages.items()}
    v = Vault(MemoryBackend())
    v.put("imap-password", "x")
    prov = ImapSmtpProvider({"imap_host": "h", "smtp_host": "h", "user": "me@y.com", "password_handle": "vault:imap-password"}, v,
                            imap_factory=lambda: FakeImap(box))
    sync = ImapSync(ms, prov, I, clock=lambda: NOW, window_days=7)
    await sync.run()
    assert sorted(ms.ids_since(I, 0)) == ["5", "6", "7"]
    out = await sync.backfill(count=2, max_pages=1)
    assert out["added"] == 2 and ms.get(I, "4") and ms.get(I, "3") and ms.get(I, "2") is None and out["floor_ts"] == NOW - 40 * DAY
    out = await sync.backfill(count=5, max_pages=1)
    assert out["added"] == 2 and out["complete"] is True and ms.get(I, "1")


# ---- service: retention is the limit, the job is silent unless long, busy mailboxes are left alone
def service(tmp_path, ages, retention=90):
    st = Store(tmp_path / "s.db")
    ms = MailStore(st)
    prov = FakeGmail(ages)
    router = SimpleNamespace(resolve_provider=lambda aid: prov, list_accounts=lambda: [{"id": G, "email": "me@x.com"}])
    settings = {"mail.retention_days": retention}
    return ms, prov, MailSyncService(router, ms, MailTriage(ms, lambda: None), settings=lambda k, d=None: settings.get(k, d), clock=lambda: NOW)


async def test_the_service_never_loads_mail_older_than_the_retention_window(tmp_path):
    ms, prov, svc = service(tmp_path, [1, 10, 15, 25, 35, 70], retention=30)
    await svc.sync(G)
    out = await svc.backfill(G, count=2, max_pages=20)
    assert ms.get(G, "m4") and ms.get(G, "m5") is None and ms.get(G, "m6") is None            # 25 days in, 35 and 70 are past 30
    assert out["floor_ts"] == NOW - 30 * DAY and out.get("limit") == "retention"


async def test_a_short_backfill_is_silent_and_a_busy_mailbox_is_skipped(tmp_path):
    ms, prov, svc = service(tmp_path, [1, 10, 11, 12])
    await svc.sync(G)
    seen = []
    orig = svc.triage.ensure_untriaged

    async def peek():
        seen.append(list(svc.jobs()))
        return await orig()
    svc.triage.ensure_untriaged = peek
    out = await svc.backfill(G, count=2, max_pages=2)
    assert out["added"] == 3 and seen == [[]]
    async with svc._locks[G]:
        assert (await svc.backfill(G))["busy"] is True


def test_load_older_endpoint(tmp_path):
    from types import SimpleNamespace as NS

    from fastapi import FastAPI
    from starlette.testclient import TestClient

    from kai.audit import Audit
    from kai.google.service import make_google_api
    ms, prov, svc = service(tmp_path, [1, 10, 11])
    st = ms.st
    g = NS(auth=None, mail=svc.router, gmail=None, st=st, vault=None, reviews=None, calendar=None, tasks=None, mailstore=ms,
           mailtriage=svc.triage, mailsync=svc, tz=lambda: "UTC", llm_fn=None)
    app = FastAPI()
    app.include_router(make_google_api(g, Audit(st)))
    c = TestClient(app)
    import asyncio
    asyncio.run(svc.sync(G))
    r = c.post("/api/mail/load-older", json={"account_id": G, "days": 60}).json()
    assert r["results"][G]["added"] == 2 and ms.get(G, "m3")
