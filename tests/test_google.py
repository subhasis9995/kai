import base64
import email
import email.policy

import httpx
import pytest

from kai.audit import Audit
from kai.errors import AuthRequired, Conflict, NotFound, ProviderDown, Validation
from kai.google.calendar import CalendarProvider, diff, resolve_local
from kai.google.fakeserver import FakeGoogle, message
from kai.google.gmail import GmailProvider, body_text, build_raw, parse_message
from kai.google.oauth import GoogleAuth
from kai.reviews import Reviews
from kai.store import Store
from kai.vault import MemoryBackend, Vault

CLIENT = "1234-abc.apps.googleusercontent.com"


async def nosleep(_s):
    pass


@pytest.fixture(scope="module")
def fake():
    f = FakeGoogle("me@example.com")
    yield f
    f.stop()


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def env(tmp_path, fake):
    fake.__init__ if False else None
    fake.messages.clear(); fake.drafts.clear(); fake.sent.clear(); fake.events.clear(); fake.attachments.clear()
    fake.valid_access.clear(); fake.granted = set(__import__("kai.google.oauth", fromlist=["SCOPES"]).SCOPES.values())
    fake.refresh_ok, fake.revoked, fake.fail_next, fake.log = True, [], [], []
    fake.email = "me@example.com"
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    vault = Vault(MemoryBackend(), audit)
    reviews = Reviews(st, audit)
    clock = Clock()
    auth = GoogleAuth(st, vault, audit, reviews, endpoints=fake.endpoints(), clock=clock,
                      client=httpx.AsyncClient(transport=fake.transport()))
    auth.set_client(CLIENT, "s3cret-client-secret")
    auth.env_ = (st, audit, vault, reviews, clock)
    return auth


async def connect(auth, fake, want=("mail.read", "mail.compose", "mail.send", "mail.modify", "calendar.read", "calendar.write")):
    url = auth.begin(list(want))
    code, state = fake.authorize(url)
    return await auth.complete(code, state)


# ------------------------------------------------------------------ OAuth
def test_client_id_validated_and_begin_requires_client(tmp_path, fake):
    st = Store(tmp_path / "d.db")
    a = GoogleAuth(st, Vault(MemoryBackend()), endpoints=fake.endpoints())
    with pytest.raises(Validation):
        a.begin(["mail.read"])
    with pytest.raises(Validation):
        a.set_client("not-a-google-id")
    a.set_client(CLIENT)
    assert a.client_configured()
    with pytest.raises(Validation):
        a.begin(["nope"])


def test_authorize_url_has_pkce_state_offline_and_incremental_scopes(env, fake):
    import urllib.parse
    url = env.begin(["mail.read"])
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
    assert q["code_challenge_method"] == "S256" and len(q["code_challenge"]) >= 43 and len(q["state"]) >= 24
    assert q["access_type"] == "offline" and q["include_granted_scopes"] == "true"
    assert "gmail.readonly" in q["scope"] and "gmail.send" not in q["scope"] and "calendar" not in q["scope"]
    assert q["client_id"] == CLIENT and "client_secret" not in q


async def test_connect_stores_refresh_token_only_in_vault(env, fake):
    st, audit, vault, reviews, clock = env.env_
    s = await connect(env, fake)
    assert s["connected"] and s["email"] == "me@example.com" and "mail.send" in s["scopes"]
    assert vault.reveal("vault:google-refresh:me@example.com") == "rt-secret-1"
    blob = str(audit.query(limit=500)) + str(env.status()) + str(st.conn.execute("select * from google_account").fetchall().__repr__())
    assert "rt-secret-1" not in blob and "s3cret-client-secret" not in blob and "at-" not in blob


async def test_forged_replayed_and_expired_state_rejected(env, fake):
    st, audit, vault, reviews, clock = env.env_
    with pytest.raises(Validation):
        await env.complete("code-x", "forged-state")
    url = env.begin(["mail.read"])
    code, state = fake.authorize(url)
    await env.complete(code, state)
    code2, _ = fake.authorize(env.begin(["mail.read"]))
    with pytest.raises(Validation):
        await env.complete(code2, state)            # replay of a used state
    url3 = env.begin(["mail.read"])
    code3, state3 = fake.authorize(url3)
    clock.t += 601
    with pytest.raises(Validation):
        await env.complete(code3, state3)           # expired
    assert any(a["outcome"] == "denied" for a in audit.query(action="google.authorize.complete"))


async def test_pkce_verifier_mismatch_is_refused_by_google(env, fake):
    url = env.begin(["mail.read"])
    code, state = fake.authorize(url)
    fake.codes[code]["challenge"] = "someone-elses-challenge"
    with pytest.raises(AuthRequired):
        await env.complete(code, state)
    assert not env.status()["connected"]


async def test_access_token_is_cached_then_refreshed_when_expired(env, fake):
    st, audit, vault, reviews, clock = env.env_
    await connect(env, fake)
    t1 = await env.access_token()
    n = sum(1 for m, p in fake.log if p == "/token")
    assert await env.access_token() == t1 and sum(1 for m, p in fake.log if p == "/token") == n
    clock.t += 4000
    t2 = await env.access_token()
    assert t2 != t1 and sum(1 for m, p in fake.log if p == "/token") == n + 1


async def test_refresh_failure_marks_reconnect_and_invalidates_reviews(env, fake):
    st, audit, vault, reviews, clock = env.env_
    await connect(env, fake)
    rv = reviews.create("mail_send", "WRITE_EXTERNAL", {"to": "a@b.co"}, account="google:me@example.com")
    fake.refresh_ok = False
    clock.t += 4000
    with pytest.raises(AuthRequired):
        await env.access_token()
    assert env.status()["status"] == "needs_reconnect" and not env.status()["connected"]
    assert reviews.get(rv["id"])["status"] == "superseded"
    with pytest.raises(AuthRequired):
        await env.access_token()


async def test_disconnect_revokes_deletes_and_supersedes_reviews(env, fake):
    st, audit, vault, reviews, clock = env.env_
    await connect(env, fake)
    rv = reviews.create("mail_send", "WRITE_EXTERNAL", {"to": "a@b.co"}, account="google:me@example.com")
    s = await env.disconnect()
    assert not s["connected"] and fake.revoked == ["rt-secret-1"]
    assert not vault.has("vault:google-refresh:me@example.com")
    assert reviews.get(rv["id"])["status"] == "superseded"
    with pytest.raises(Conflict):
        await env.disconnect()


async def test_switching_account_drops_the_old_one(env, fake):
    st, audit, vault, reviews, clock = env.env_
    await connect(env, fake)
    rv = reviews.create("mail_send", "WRITE_EXTERNAL", {"to": "a@b.co"}, account="google:me@example.com")
    fake.email = "other@example.com"
    await connect(env, fake)
    assert env.status()["email"] == "other@example.com" and env.account_id() == "google:other@example.com"
    assert reviews.get(rv["id"])["status"] == "superseded" and not vault.has("vault:google-refresh:me@example.com")


# ------------------------------------------------------------------ Gmail
def seed_inbox(fake):
    fake.attachments["att1"] = b"%PDF-1.4 permission slip"
    fake.messages["m1"] = message("m1", "t1", "School <office@school.example>", "me@example.com", "Permission slip for the aquarium trip",
                                  "Please return the signed slip by Friday.", atts=[{"id": "att1", "filename": "slip.pdf", "mime": "application/pdf", "data": fake.attachments["att1"]}])
    fake.messages["m2"] = message("m2", "t1", "me@example.com", "office@school.example", "Re: Permission slip", "Thanks, will do.",
                                  html="<p>ignored html</p>")
    fake.messages["m3"] = message("m3", "t2", "News <n@news.example>", "me@example.com", "Weekly digest", "", html="<h1>Digest</h1><p>Top <b>story</b> today</p>")


async def test_search_and_full_thread_parsing(env, fake):
    await connect(env, fake)
    seed_inbox(fake)
    g = GmailProvider(env)
    hits = await g.search("permission")
    assert {h["subject"] for h in hits} >= {"Permission slip for the aquarium trip"} and "body" not in hits[0]
    t = await g.get_thread("t1")
    assert [m["id"] for m in t] == ["m1", "m2"]
    assert t[0]["attachments"] == [{"id": "att1", "filename": "slip.pdf", "mime": "application/pdf", "size": 24}]
    assert "signed slip" in t[0]["body"] and t[1]["body"] == "Thanks, will do."     # plain text preferred over html
    assert "Digest" in (await g.get_thread("t2"))[0]["body"] and "<h1>" not in (await g.get_thread("t2"))[0]["body"]
    assert (await g.attachment("m1", "att1")).startswith(b"%PDF-")


async def test_missing_scope_is_a_typed_error_with_a_hint(env, fake):
    await connect(env, fake, want=("mail.read",))
    g = GmailProvider(env)
    with pytest.raises(AuthRequired) as e:
        await g.send(["a@b.co"], "hi", "x")
    assert "mail.send" in e.value.hint


async def test_google_side_missing_scope_and_not_found_and_server_errors(env, fake):
    await connect(env, fake)
    g = GmailProvider(env, sleep=nosleep)
    fake.granted = {s for s in fake.granted if "gmail.readonly" not in s}
    with pytest.raises(AuthRequired):
        await g.search("x")
    fake.granted = set(__import__("kai.google.oauth", fromlist=["SCOPES"]).SCOPES.values())
    with pytest.raises(NotFound):
        await g.get_thread("nope")
    fake.fail_next = [500]
    with pytest.raises(ProviderDown):
        await g.search("x")


async def test_stale_access_token_is_refreshed_once_and_retried(env, fake):
    await connect(env, fake)
    seed_inbox(fake)
    fake.valid_access.clear()                        # google forgot our access token
    g = GmailProvider(env, sleep=nosleep)
    assert await g.get_thread("t1")
    assert sum(1 for m, p in fake.log if p == "/token") >= 2


async def test_rate_limit_is_retried(env, fake):
    await connect(env, fake)
    seed_inbox(fake)
    fake.fail_next = [429]
    assert await GmailProvider(env, sleep=nosleep).get_thread("t1")


def test_build_raw_is_crlf_valid_and_rejects_header_injection():
    raw = build_raw(["a@b.co"], "Hello", "line1\nline2", cc=["c@d.co"], in_reply_to="<m1@mail.example>", references="<m0@mail.example>",
                    attachments=[{"filename": "x.pdf", "mime": "application/pdf", "data": b"%PDF-1"}])
    data = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    assert b"\r\n" in data and b"\n" not in data.replace(b"\r\n", b"")
    m = email.message_from_bytes(data, policy=email.policy.default)
    assert m["To"] == "a@b.co" and m["Cc"] == "c@d.co" and m["In-Reply-To"] == "<m1@mail.example>"
    assert "<m0@mail.example>" in m["References"] and [p.get_filename() for p in m.iter_attachments()] == ["x.pdf"]
    for bad in ({"to": ["a@b.co\r\nBcc: evil@x.com"], "subject": "s"}, {"to": ["a@b.co"], "subject": "s\r\nBcc: evil@x.com"},
                {"to": ["not-an-address"], "subject": "s"}, {"to": [], "subject": "s"}):
        with pytest.raises(Validation):
            build_raw(bad["to"], bad["subject"], "b")


async def test_draft_send_and_delete_go_through_the_api(env, fake):
    await connect(env, fake)
    seed_inbox(fake)
    g = GmailProvider(env)
    d = await g.create_draft(["office@school.example"], "Re: slip", "Signed.", thread_id="t1", in_reply_to="<m1@mail.example>")
    assert d["draft_id"] in fake.drafts and fake.drafts[d["draft_id"]]["threadId"] == "t1"
    await g.delete_draft(d["draft_id"])
    assert d["draft_id"] not in fake.drafts
    out = await g.send(["office@school.example"], "Re: slip", "Signed.", thread_id="t1")
    assert out["thread_id"] == "t1" and len(fake.sent) == 1
    raw = base64.urlsafe_b64decode(fake.sent[0]["raw"] + "==")
    assert b"Subject: Re: slip" in raw


def test_parse_message_and_body_text_edge_cases():
    m = message("x", "t", "a@b.co", "c@d.co", "S", "", html="<div>only <i>html</i></div>")
    assert "only html" in parse_message(m)["body"]
    assert body_text({"mimeType": "text/plain", "body": {}}) == ""


# ------------------------------------------------------------------ Calendar
def test_resolve_local_rejects_dst_gap_and_flags_ambiguous():
    with pytest.raises(Validation):
        resolve_local("2026-03-08T02:30", "America/New_York")       # skipped hour
    d, amb = resolve_local("2026-11-01T01:30", "America/New_York")  # repeated hour
    assert amb and d.utcoffset().total_seconds() == -4 * 3600
    d, amb = resolve_local("2026-06-01T10:00", "Asia/Kolkata")
    assert not amb and d.utcoffset().total_seconds() == 5.5 * 3600
    for bad in ("tomorrow", "2026-06-01T10:00+05:30"):
        with pytest.raises(Validation):
            resolve_local(bad, "UTC")
    with pytest.raises(Validation):
        resolve_local("2026-06-01T10:00", "Mars/Base")


async def test_create_list_and_free_slots(env, fake):
    await connect(env, fake)
    c = CalendarProvider(env)
    ev = await c.create_event("Dentist", "2026-09-28T10:00", "2026-09-28T11:00", "Asia/Kolkata", attendees=["d@clinic.example"], location="Clinic")
    assert ev["summary"] == "Dentist" and ev["start"]["timeZone"] == "Asia/Kolkata" and ev["attendees"] == ["d@clinic.example"]
    got = await c.list_events("2026-09-28T00:00:00+05:30", "2026-09-29T00:00:00+05:30")
    assert [e["summary"] for e in got] == ["Dentist"]
    free = await c.find_free("Asia/Kolkata", "2026-09-28", duration_min=60)
    starts = [s["start"][11:16] for s in free]
    assert "09:00" in starts and "10:00" not in starts and "10:30" not in starts and "11:00" in starts
    with pytest.raises(Validation):
        await c.create_event(" ", "2026-09-28T10:00", "2026-09-28T11:00", "UTC")
    with pytest.raises(Validation):
        await c.create_event("x", "2026-09-28T11:00", "2026-09-28T10:00", "UTC")
    with pytest.raises(Validation):
        await c.create_event("x", "2026-09-28T10:00", "2026-09-28T11:00", "UTC", recurrence=["RRULE:FREQ=HOURLY;evil"])


async def test_update_delete_guarded_by_etag(env, fake):
    await connect(env, fake)
    c = CalendarProvider(env)
    ev = await c.create_event("Lunch", "2026-09-28T13:00", "2026-09-28T14:00", "UTC")
    before, after = await c.preview_update(ev["id"], {"summary": "Lunch with Ada", "start": "2026-09-28T12:30"}, "UTC")
    assert "summary: Lunch -> Lunch with Ada" in diff(before, after) and "start:" in diff(before, after)
    upd = await c.update_event(ev["id"], {"summary": "Lunch with Ada"}, before["etag"])
    assert upd["summary"] == "Lunch with Ada"
    with pytest.raises(Conflict):
        await c.update_event(ev["id"], {"summary": "stale"}, before["etag"])         # old etag
    with pytest.raises(Conflict):
        await c.delete_event(ev["id"], before["etag"])
    await c.delete_event(ev["id"], upd["etag"])
    with pytest.raises(NotFound):
        await c.get_event(ev["id"])


async def test_series_edit_scopes(env, fake):
    await connect(env, fake)
    c = CalendarProvider(env)
    fake.add_event(id="m", summary="Standup", start={"dateTime": "2026-09-28T09:00:00+00:00", "timeZone": "UTC"},
                   end={"dateTime": "2026-09-28T09:15:00+00:00", "timeZone": "UTC"}, recurrence=["RRULE:FREQ=DAILY;COUNT=10"])
    fake.add_event(id="i2", summary="Standup", recurringEventId="m", start={"dateTime": "2026-09-30T09:00:00+00:00", "timeZone": "UTC"},
                   end={"dateTime": "2026-09-30T09:15:00+00:00", "timeZone": "UTC"})
    cur = await c.get_event("i2")
    await c.update_event("i2", {"summary": "Standup (only today)"}, cur["etag"], scope="this")
    assert fake.events["i2"]["summary"] == "Standup (only today)" and fake.events["m"]["summary"] == "Standup"
    cur = await c.get_event("i2")
    await c.update_event("i2", {"location": "Room 5"}, cur["etag"], scope="all")
    assert fake.events["m"]["location"] == "Room 5"
    cur = await c.get_event("i2")
    await c.update_event("i2", {"summary": "Daily sync"}, cur["etag"], scope="following", tz="UTC")
    assert "UNTIL=20260930T085959Z" in fake.events["m"]["recurrence"][0]
    new = [e for e in fake.events.values() if e["summary"] == "Daily sync"][0]
    assert new["recurrence"] == ["RRULE:FREQ=DAILY"]
    with pytest.raises(Validation):
        await c.update_event("m", {"summary": "x"}, fake.events["m"]["etag"], scope="weird")


async def test_calendar_scope_and_auth_errors(env, fake):
    await connect(env, fake, want=("calendar.read",))
    c = CalendarProvider(env)
    assert await c.list_events("2026-09-28T00:00:00Z", "2026-09-29T00:00:00Z") == []
    with pytest.raises(AuthRequired):
        await c.create_event("x", "2026-09-28T10:00", "2026-09-28T11:00", "UTC")


# ------------------------------------------------------------------ async behaviour: timeouts, cancellation, single-flight
async def test_real_loopback_server_serves_the_full_flow(tmp_path):
    f = FakeGoogle("me@example.com")
    await f.start()
    try:
        st = Store(tmp_path / "d.db")
        auth = GoogleAuth(st, Vault(MemoryBackend()), endpoints=f.endpoints())      # shared net client, real socket
        auth.set_client(CLIENT)
        code, state = f.authorize(auth.begin(["mail.read"]))
        assert (await auth.complete(code, state))["connected"]
        f.messages["m1"] = message("m1", "t1", "a@b.co", "me@example.com", "Hi", "hello there")
        assert [m["id"] for m in await GmailProvider(auth).search("hello")] == ["m1"]
    finally:
        f.stop()


async def test_timeout_and_connection_errors_are_typed(env, fake):
    from kai.errors import Timeout
    await connect(env, fake)

    def boom(exc):
        def h(req):
            if "/token" in str(req.url):
                return httpx.Response(200, json={"access_token": "x", "expires_in": 3600})
            raise exc
        return h
    env.http = httpx.AsyncClient(transport=httpx.MockTransport(boom(httpx.ReadTimeout("slow"))))
    env.invalidate_access()
    with pytest.raises(Timeout):
        await GmailProvider(env).search("x")
    env.http = httpx.AsyncClient(transport=httpx.MockTransport(boom(httpx.ConnectError("down"))))
    with pytest.raises(ProviderDown):
        await GmailProvider(env).search("x")


async def test_cancelling_a_request_propagates(env, fake):
    import asyncio
    await connect(env, fake)
    started = asyncio.Event()

    async def hang(req):
        started.set()
        await asyncio.sleep(30)
    env.http = httpx.AsyncClient(transport=httpx.MockTransport(hang))
    t = asyncio.create_task(GmailProvider(env).search("x"))
    await started.wait()
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t


async def test_concurrent_token_refresh_is_single_flight(env, fake):
    import asyncio
    st, audit, vault, reviews, clock = env.env_
    await connect(env, fake)
    clock.t += 4000
    n = sum(1 for m, p in fake.log if p == "/token")
    toks = await asyncio.gather(*[env.access_token() for _ in range(8)])
    assert len(set(toks)) == 1 and sum(1 for m, p in fake.log if p == "/token") == n + 1


async def test_retry_backoff_uses_injected_async_sleep(env, fake):
    await connect(env, fake)
    seed_inbox(fake)
    waits = []

    async def fake_sleep(s):
        waits.append(s)
    fake.fail_next = [429, 503]
    assert await GmailProvider(env, sleep=fake_sleep).get_thread("t1")
    assert len(waits) == 2 and all(w <= 5 for w in waits)


def test_sync_callers_still_work_through_the_bridge(tmp_path):
    f = FakeGoogle("me@example.com")                 # sync ctor serves on the legacy loop
    try:
        auth = GoogleAuth(Store(tmp_path / "d.db"), Vault(MemoryBackend()), endpoints=f.endpoints())
        auth.set_client(CLIENT)
        code, state = f.authorize(auth.begin(["mail.read"]))
        assert auth.complete(code, state)["connected"]
        assert auth.disconnect()["connected"] is False
    finally:
        f.stop()


def test_parse_message_extracts_bulk_and_automated_headers():
    raw = {
        "id": "msg-1",
        "threadId": "thread-1",
        "snippet": "Hello world",
        "payload": {
            "headers": [
                {"name": "From", "value": "Newsletter <news@example.com>"},
                {"name": "To", "value": "me@example.com"},
                {"name": "Subject", "value": "Weekly digest"},
                {"name": "List-Unsubscribe", "value": "<mailto:unsub@example.com>"},
                {"name": "Auto-Submitted", "value": "auto-generated"},
                {"name": "Precedence", "value": "bulk"},
            ],
            "body": {"data": ""},
        },
    }
    p = parse_message(raw)
    assert p["list_unsubscribe"] == "<mailto:unsub@example.com>"
    assert p["auto_submitted"] == "auto-generated"
    assert p["precedence"] == "bulk"
