"""PMS-03 / MS-05: IMAP sync into the local store - first window, resume, UID-after, flag refresh, UIDVALIDITY reset.
The fake speaks real imaplib response shapes so the provider's parsing is exercised too."""
import datetime as dt
import email.policy
from email.message import EmailMessage

import pytest

from kai.errors import ProviderDown
from kai.google.imap import ImapSmtpProvider
from kai.google.mailstore import MailStore
from kai.google.mailsync import ImapSync
from kai.store import Store
from kai.vault import MemoryBackend, Vault

NOW = int(dt.datetime(2026, 12, 2, 12, 0, tzinfo=dt.UTC).timestamp())
DAY = 86400
ACCT = "imap:me@mail.example"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def header(frm, subject, mid):
    m = EmailMessage(policy=email.policy.SMTP)
    m["From"], m["To"], m["Subject"], m["Message-ID"], m["Date"] = frm, "me@mail.example", subject, mid, "Mon, 21 Sep 2026 09:00:00 +0000"
    m.set_content("hello")
    return m.as_bytes().split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n"


class Box:
    def __init__(self):
        self.uidvalidity, self.msgs, self.next_uid = 777, {}, 1
        self.fetches, self.fail_fetch_on, self._n = [], None, 0

    def add(self, age_days=1.0, flags=(), subject=None):
        uid = self.next_uid
        self.next_uid += 1
        when = dt.datetime.fromtimestamp(NOW - int(age_days * DAY), dt.UTC)
        self.msgs[uid] = {"raw": header(f"Bob <bob{uid}@x.com>", subject or f"Subject {uid}", f"<{uid}@x>"), "flags": set(flags), "when": when}
        return uid


class FakeImap:
    def __init__(self, box):
        self.box = box

    def login(self, user, pw):
        return "OK", []

    def select(self, folder, readonly=False):
        return "OK", [str(len(self.box.msgs)).encode()]

    def response(self, name):
        val = {"UIDVALIDITY": self.box.uidvalidity, "UIDNEXT": self.box.next_uid}[name]
        return name, [str(val).encode()]

    def uid(self, cmd, *a):
        b = self.box
        if cmd == "SEARCH":
            terms = [x for x in a if x is not None]
            uids = sorted(b.msgs)
            if terms[0] == "SINCE":
                d, mon, y = terms[1].split("-")
                day = dt.date(int(y), MONTHS.index(mon) + 1, int(d))
                uids = [u for u in uids if b.msgs[u]["when"].date() >= day]
            elif terms[0] == "UID":
                lo = int(terms[1].split(":")[0])
                hit = [u for u in uids if u >= lo]
                uids = hit or uids[-1:]                      # IMAP quirk: `n:*` always returns the last message
            return "OK", [b" ".join(str(u).encode() for u in uids)]
        if cmd == "FETCH":
            ids, items = a[0], a[1]
            if "BODY.PEEK[HEADER]" in items:
                b._n += 1
                if b.fail_fetch_on == b._n:
                    raise OSError("connection reset")
                want = [int(x) for x in ids.split(",")]
                b.fetches.append(want)
                out = []
                for u in want:
                    m = b.msgs.get(u)
                    if not m:
                        continue
                    fl = " ".join(sorted(m["flags"]))
                    stamp = m["when"].strftime("%d-") + MONTHS[m["when"].month - 1] + m["when"].strftime("-%Y %H:%M:%S +0000")
                    out.append((f'{u} (UID {u} FLAGS ({fl}) INTERNALDATE "{stamp}" BODY[HEADER] {{{len(m["raw"])}}}'.encode(), m["raw"]))
                    out.append(b")")
                return "OK", out
            lo, hi = (ids.split(":") + ["*"])[:2] if ":" in ids else (ids, ids)
            hi_n = max(b.msgs, default=0) if hi == "*" else int(hi)
            return "OK", [f"{u} (UID {u} FLAGS ({' '.join(sorted(m['flags']))}))".encode()
                          for u, m in sorted(b.msgs.items()) if int(lo) <= u <= hi_n]
        return "NO", []

    def close(self):
        pass

    def logout(self):
        return "BYE", []


CFG = {"imap_host": "imap.mail.example", "smtp_host": "smtp.mail.example", "user": "me@mail.example", "password_handle": "vault:imap-password"}


def setup(tmp_path, ages=(1, 2, 3, 4, 5), chunk=100, **kw):
    st = Store(tmp_path / "i.db")
    ms = MailStore(st)
    box = Box()
    for a in ages:
        box.add(age_days=a)
    v = Vault(MemoryBackend())
    v.put("imap-password", "x")
    prov = ImapSmtpProvider(CFG, v, imap_factory=lambda: FakeImap(box))
    return ms, box, ImapSync(ms, prov, ACCT, clock=lambda: NOW, window_days=7, chunk=chunk, **kw)


async def test_initial_sync_fetches_the_window_newest_first_with_flags_and_dates(tmp_path):
    ms, box, sync = setup(tmp_path, ages=(1, 2, 3, 30))
    box.msgs[1]["flags"] = {"\\Seen"}
    box.msgs[2]["flags"] = {"\\Flagged"}
    out = await sync.run()
    assert out["mode"] == "initial" and sorted(out["new"]) == ["1", "2", "3"]
    assert box.fetches == [[3, 2, 1]] and ms.get(ACCT, "4") is None            # newest uid first; 30-day-old mail is outside
    r1, r2 = ms.get(ACCT, "1"), ms.get(ACCT, "2")
    assert r1["unread"] == 0 and r1["in_inbox"] == 1 and r2["unread"] == 1 and "STARRED" in r2["labels"]
    assert r1["date_ts"] == NOW - DAY and r1["from_addr"] == "bob1@x.com" and r1["subject"] == "Subject 1"
    s = ms.sync_get(ACCT)
    assert (s["kind"], s["phase"], s["uidvalidity"], s["last_uid"], s["page_token"]) == ("imap", "ready", "777", 4, "")
    assert s["backfill_floor_ts"] == NOW - 7 * DAY


async def test_a_dropped_connection_resumes_below_the_saved_uid(tmp_path):
    ms, box, sync = setup(tmp_path, ages=(1, 1, 1, 1, 1), chunk=2)
    box.fail_fetch_on = 2
    with pytest.raises(ProviderDown):
        await sync.run()
    s = ms.sync_get(ACCT)
    assert s["phase"] == "backfilling" and s["page_token"] == "4" and s["last_error"]
    assert ms.get(ACCT, "5") and ms.get(ACCT, "4") and ms.get(ACCT, "3") is None
    box.fail_fetch_on, box.fetches = None, []
    out = await sync.run()
    assert box.fetches == [[3, 2], [1]] and sorted(out["new"]) == ["1", "2", "3"] and ms.sync_get(ACCT)["phase"] == "ready"


async def test_incremental_fetches_only_uids_after_the_last_one_and_ignores_the_n_star_quirk(tmp_path):
    ms, box, sync = setup(tmp_path, ages=(1, 2))
    await sync.run()
    box.fetches = []
    out = await sync.run()                                      # nothing new: `3:*` returns uid 2 again, which must be ignored
    assert out["new"] == [] and out["mode"] == "incremental" and box.fetches == []
    box.add(age_days=0)
    box.add(age_days=0)
    out = await sync.run()
    assert out["new"] == ["3", "4"] and box.fetches == [[3, 4]] and ms.sync_get(ACCT)["last_uid"] == 4


async def test_flag_changes_and_removals_elsewhere_reach_the_store(tmp_path):
    ms, box, sync = setup(tmp_path, ages=(1, 2, 3, 4))
    await sync.run()
    box.msgs[1]["flags"].add("\\Seen")                          # read in another client
    del box.msgs[2]                                             # moved or deleted in another client
    box.msgs[3]["flags"].add("\\Deleted")                       # marked for deletion
    await sync.run()
    assert ms.get(ACCT, "1")["unread"] == 0
    assert ms.get(ACCT, "2") is None and ms.get(ACCT, "3") is None and ms.get(ACCT, "4") is not None


async def test_a_changed_uidvalidity_starts_over_for_that_account(tmp_path):
    ms, box, sync = setup(tmp_path, ages=(1, 2))
    await sync.run()
    ms.set_fields(ACCT, "1", dismissed=1)
    box.uidvalidity = 888
    box.msgs = {}
    box.next_uid = 1
    box.add(age_days=0, subject="Fresh")
    out = await sync.run()
    assert out["mode"] == "resync" and out["new"] == ["1"]
    assert ms.get(ACCT, "1")["subject"] == "Fresh" and ms.get(ACCT, "1")["dismissed"] == 0 and ms.get(ACCT, "2") is None
    assert ms.sync_get(ACCT)["uidvalidity"] == "888"


async def test_an_empty_window_still_sets_the_cursor_from_uidnext(tmp_path):
    ms, box, sync = setup(tmp_path, ages=(40, 50))
    await sync.run()
    assert ms.sync_get(ACCT)["last_uid"] == 2 and ms.sync_get(ACCT)["phase"] == "ready"
    box.add(age_days=0)
    assert (await sync.run())["new"] == ["3"]
