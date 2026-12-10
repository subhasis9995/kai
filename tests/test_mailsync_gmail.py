"""PMS-02 / MS-03, MS-04: Gmail initial + incremental sync into the local store (engine against an in-memory provider),
and the new GmailProvider calls against the Google fake."""
import re

import httpx
import pytest

from kai.audit import Audit
from kai.errors import NotFound, ProviderDown
from kai.google.fakeserver import FakeGoogle, message
from kai.google.gmail import GmailProvider
from kai.google.mailstore import MailStore
from kai.google.mailsync import GmailSync
from kai.google.oauth import SCOPES, GoogleAuth
from kai.store import Store
from kai.vault import MemoryBackend, Vault

NOW = 10_000_000
DAY = 86400
ACCT = "google:me@x.com"


def meta(i, age_days=1.0, labels=("INBOX", "UNREAD")):
    return {"id": f"m{i}", "thread_id": f"t{i}", "from": f"A <a{i}@x.com>", "to": "me@x.com", "subject": f"S{i}", "snippet": f"snip {i}",
            "date_ts": NOW - int(age_days * DAY), "labels": list(labels), "list_unsubscribe": "", "auto_submitted": "", "precedence": ""}


class FakeProv:
    """What GmailSync needs from a Gmail provider, with a history log and failure switches."""

    def __init__(self):
        self.msgs, self.events, self.hid = {}, [], 100
        self.calls, self.fetched = [], []
        self.expired, self.fail_list_on, self.after_list, self._lists = False, None, None, 0

    def deliver(self, m):
        self.msgs[m["id"]] = m
        self.hid += 1
        self.events.append((self.hid, "add", m["id"]))

    def remove(self, mid):
        self.msgs.pop(mid)
        self.hid += 1
        self.events.append((self.hid, "del", mid))

    def relabel(self, mid, add=(), remove=()):
        m = self.msgs[mid]
        m["labels"] = [x for x in m["labels"] if x not in remove] + [x for x in add if x not in m["labels"]]
        self.hid += 1
        self.events.append((self.hid, "label", mid))

    async def profile(self):
        self.calls.append("profile")
        return {"email": "me@x.com", "history_id": str(self.hid)}

    async def list_ids(self, q, page_token="", limit=500):
        self.calls.append("list")
        self._lists += 1
        if self.fail_list_on == self._lists:
            raise ProviderDown("boom")
        floor = NOW - int(re.search(r"newer_than:(\d+)d", q).group(1)) * DAY
        ids = [x["id"] for x in sorted(self.msgs.values(), key=lambda x: -x["date_ts"])
               if x["date_ts"] >= floor and not ({"SPAM", "TRASH", "DRAFT"} & set(x["labels"]))]
        off = int(page_token or 0)
        out, nxt = ids[off:off + limit], (str(off + limit) if off + limit < len(ids) else "")
        if self.after_list and self._lists == 1:
            self.after_list()
        return out, nxt

    async def get_meta(self, ids):
        self.fetched.extend(ids)
        return [dict(self.msgs[i]) for i in ids if i in self.msgs]

    async def history(self, start, page_token=""):
        self.calls.append("history")
        if self.expired:
            raise NotFound("history too old")
        ev = [e for e in self.events if e[0] > int(start)]
        return {"added": [e[2] for e in ev if e[1] == "add"], "deleted": [e[2] for e in ev if e[1] == "del"],
                "changed": [e[2] for e in ev if e[1] == "label"], "next": "", "history_id": str(self.hid)}


def setup(tmp_path, n=5, page_size=500, **kw):
    st = Store(tmp_path / "m.db")
    ms = MailStore(st)
    prov = FakeProv()
    for i in range(1, n + 1):
        prov.deliver(meta(i, age_days=i))        # m1 newest ... m5 oldest, all inside the 7-day window
    prov.events.clear()                          # history starts after the initial state
    sync = GmailSync(ms, prov, ACCT, clock=lambda: NOW, window_days=7, page_size=page_size, **kw)
    return ms, prov, sync


@pytest.mark.asyncio
async def test_initial_sync_stores_the_window_newest_first_and_marks_ready(tmp_path):
    ms, prov, sync = setup(tmp_path)
    prov.deliver(meta(9, age_days=30))
    prov.events.clear()
    out = await sync.run()
    assert out["mode"] == "initial" and sorted(out["new"]) == ["m1", "m2", "m3", "m4", "m5"]
    assert prov.fetched == ["m1", "m2", "m3", "m4", "m5"]            # newest first
    assert ms.get(ACCT, "m9") is None                                 # outside the 7-day window
    s = ms.sync_get(ACCT)
    assert (s["kind"], s["phase"], s["page_token"], s["last_error"]) == ("gmail", "ready", "", "")
    assert s["cursor"] == "106" and s["backfill_floor_ts"] == NOW - 7 * DAY and s["last_sync_ts"]
    assert ms.get(ACCT, "m1")["date_ts"] == NOW - DAY and ms.get(ACCT, "m1")["in_inbox"] == 1


@pytest.mark.asyncio
async def test_the_history_cursor_is_taken_before_listing_so_mail_arriving_meanwhile_is_not_lost(tmp_path):
    ms, prov, sync = setup(tmp_path)
    assert prov.calls == []
    prov.after_list = lambda: prov.deliver(meta(50, age_days=0))      # arrives right after the list was computed
    await sync.run()
    assert prov.calls[0] == "profile" and ms.get(ACCT, "m50") is None
    assert ms.sync_get(ACCT)["cursor"] == "105"
    out = await sync.run()                                            # first incremental run picks it up
    assert out["mode"] == "incremental" and out["new"] == ["m50"] and ms.get(ACCT, "m50")["subject"] == "S50"


@pytest.mark.asyncio
async def test_a_crash_mid_sync_resumes_from_the_saved_page_without_refetching(tmp_path):
    ms, prov, sync = setup(tmp_path, page_size=2)
    prov.fail_list_on = 2
    with pytest.raises(ProviderDown):
        await sync.run()
    s = ms.sync_get(ACCT)
    assert s["phase"] == "backfilling" and s["page_token"] == "2" and "boom" in s["last_error"]
    assert ms.get(ACCT, "m1") and ms.get(ACCT, "m2") and ms.get(ACCT, "m3") is None
    prov.fail_list_on, prov.calls, prov.fetched = None, [], []
    out = await sync.run()
    assert "profile" not in prov.calls and prov.fetched == ["m3", "m4", "m5"]
    assert sorted(out["new"]) == ["m3", "m4", "m5"] and ms.sync_get(ACCT)["phase"] == "ready"


@pytest.mark.asyncio
async def test_cancel_stops_between_pages_and_the_next_run_continues(tmp_path):
    ms, prov, sync = setup(tmp_path, page_size=2, cancel=lambda: True)
    out = await sync.run()
    assert out["cancelled"] is True and ms.sync_get(ACCT)["phase"] == "backfilling" and ms.get(ACCT, "m3") is None
    sync.cancel = None
    out2 = await sync.run()
    assert ms.sync_get(ACCT)["phase"] == "ready" and ms.get(ACCT, "m5") is not None and "cancelled" not in out2


@pytest.mark.asyncio
async def test_incremental_fetches_only_what_changed(tmp_path):
    ms, prov, sync = setup(tmp_path)
    await sync.run()
    prov.calls, prov.fetched = [], []
    out = await sync.run()                                            # nothing happened
    assert prov.calls == ["history"] and prov.fetched == [] and out["new"] == []
    prov.deliver(meta(20, age_days=0))
    prov.relabel("m2", remove=["INBOX"])                              # archived elsewhere
    prov.remove("m3")                                                 # deleted elsewhere
    prov.deliver(meta(21, age_days=0, labels=["SPAM"]))               # spam never enters the store
    prov.relabel("m1", remove=["UNREAD"])
    prov.msgs["m77"] = meta(77, age_days=40)                          # old mail we never stored
    prov.hid += 1
    prov.events.append((prov.hid, "label", "m77"))
    prov.fetched = []
    out = await sync.run()
    assert out["new"] == ["m20"] and out["mode"] == "incremental"
    assert sorted(prov.fetched) == ["m1", "m2", "m20", "m21"]         # not m3 (deleted), not m77 (unknown)
    assert ms.get(ACCT, "m2")["in_inbox"] == 0 and ms.get(ACCT, "m1")["unread"] == 0
    assert ms.get(ACCT, "m3") is None and ms.get(ACCT, "m21") is None and ms.get(ACCT, "m77") is None
    assert ms.sync_get(ACCT)["cursor"] == str(prov.hid)


@pytest.mark.asyncio
async def test_incremental_keeps_local_state_of_a_message(tmp_path):
    ms, prov, sync = setup(tmp_path)
    await sync.run()
    ms.set_fields(ACCT, "m1", dismissed=1)
    prov.relabel("m1", remove=["UNREAD"])
    await sync.run()
    assert ms.get(ACCT, "m1")["dismissed"] == 1 and ms.get(ACCT, "m1")["unread"] == 0


@pytest.mark.asyncio
async def test_expired_history_does_one_windowed_resync_and_drops_what_vanished(tmp_path):
    ms, prov, sync = setup(tmp_path)
    await sync.run()
    prov.expired = True
    prov.msgs.pop("m2")                                               # vanished while we were away (no history kept)
    prov.deliver(meta(7, age_days=0))
    prov.calls = []
    out = await sync.run()
    assert out["mode"] == "resync" and "m7" in out["new"]
    assert ms.get(ACCT, "m2") is None and ms.get(ACCT, "m7") is not None and ms.get(ACCT, "m1") is not None
    s = ms.sync_get(ACCT)
    assert s["phase"] == "ready" and s["cursor"] == str(prov.hid)
    prov.expired = False
    assert (await sync.run())["mode"] == "incremental"


@pytest.mark.asyncio
async def test_a_failed_run_records_the_error_and_leaves_the_cursor(tmp_path):
    ms, prov, sync = setup(tmp_path)
    await sync.run()
    cur = ms.sync_get(ACCT)["cursor"]

    async def boom(*a, **k):
        raise ProviderDown("offline")
    prov.history = boom
    with pytest.raises(ProviderDown):
        await sync.run()
    s = ms.sync_get(ACCT)
    assert s["cursor"] == cur and "offline" in s["last_error"] and s["phase"] == "ready"


# ---------------------------------------------------------------- GmailProvider against the Google fake
@pytest.fixture
def prov_env(tmp_path):
    fake = FakeGoogle("me@example.com")
    st = Store(tmp_path / "g.db")
    audit = Audit(st)
    auth = GoogleAuth(st, Vault(MemoryBackend(), audit), audit, None, endpoints=fake.endpoints(), clock=lambda: 1_000_000.0,
                      client=httpx.AsyncClient(transport=fake.transport()))
    auth.set_client("1234-abc.apps.googleusercontent.com", "s3cret")
    yield fake, auth
    fake.stop()


async def _connect(auth, fake):
    code, state = fake.authorize(auth.begin(list(SCOPES)))
    await auth.complete(code, state)


@pytest.mark.asyncio
async def test_provider_profile_list_pages_metadata_and_history(prov_env):
    fake, auth = prov_env
    await _connect(auth, fake)
    for i in range(5):
        fake.deliver(message(f"g{i}", f"gt{i}", "Bob <bob@x.com>", "me@example.com", f"Hello {i}", "body", date="Mon, 21 Sep 2026 09:00:00 +0000"))
    gm = GmailProvider(auth)
    p = await gm.profile()
    assert p["email"] == "me@example.com" and p["history_id"] == str(fake.history_id)
    ids, tok = await gm.list_ids("newer_than:7d", "", 2)
    ids2, tok2 = await gm.list_ids("newer_than:7d", tok, 2)
    ids3, tok3 = await gm.list_ids("newer_than:7d", tok2, 2)
    assert len(ids) == 2 and len(ids2) == 2 and len(ids3) == 1 and tok3 == "" and len(set(ids + ids2 + ids3)) == 5
    rows = await gm.get_meta(ids + ["nope"])
    assert len(rows) == 2 and "body" not in rows[0] and rows[0]["date_ts"] > 0 and rows[0]["labels"] == ["INBOX"]
    start = p["history_id"]
    fake.deliver(message("g9", "gt9", "Bob <bob@x.com>", "me@example.com", "New", "body"))
    fake.relabel("g1", remove=["INBOX"])
    fake.remove("g2")
    h = await gm.history(start)
    assert h["added"] == ["g9"] and h["changed"] == ["g1"] and h["deleted"] == ["g2"] and h["history_id"] == str(fake.history_id)
    fake.expire_history()
    with pytest.raises(NotFound):
        await gm.history(start)
