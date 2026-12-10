"""PMS-10 / MS-11: retention purge, account-delete cleanup."""
from types import SimpleNamespace

from kai.google.mailstore import MailStore
from kai.google.mailsyncsvc import MailSyncService
from kai.google.mailtriage import MailTriage
from kai.store import Store

NOW = 1_800_000_000
DAY = 86400
A = "google:me@x.com"


def row(i, age):
    return {"id": f"m{i}", "thread_id": f"t{i}", "from": "A <a@x.com>", "to": "me", "subject": f"S{i}", "snippet": "", "labels": ["INBOX"],
            "date_ts": NOW - age * DAY, "list_unsubscribe": "", "auto_submitted": "", "precedence": ""}


def make(tmp_path, retention=30):
    st = Store(tmp_path / "r.db")
    ms = MailStore(st)
    ms.upsert_messages(A, [row(1, 2), row(2, 20), row(3, 40), row(4, 100)])
    ms.sync_set(A, kind="gmail", phase="ready", backfill_floor_ts=1)
    router = SimpleNamespace(list_accounts=lambda: [{"id": A}], resolve_provider=lambda a: None)
    cfg = {"mail.retention_days": retention}
    return ms, MailSyncService(router, ms, MailTriage(ms, lambda: None), settings=lambda k, d=None: cfg.get(k, d), clock=lambda: NOW)


async def test_purge_drops_mail_past_retention_and_raises_the_floor(tmp_path):
    ms, svc = make(tmp_path)
    assert await svc.purge() == 2
    assert sorted(m for m in ("m1", "m2", "m3", "m4") if ms.get(A, m)) == ["m1", "m2"]
    assert ms.sync_get(A)["backfill_floor_ts"] == NOW - 30 * DAY          # older mail is "not stored", so it loads on demand again


async def test_purge_keeps_a_floor_that_is_already_newer(tmp_path):
    ms, svc = make(tmp_path)
    ms.sync_set(A, backfill_floor_ts=NOW - 7 * DAY)
    await svc.purge()
    assert ms.sync_get(A)["backfill_floor_ts"] == NOW - 7 * DAY


def test_deleting_an_account_removes_its_stored_mail(tmp_path):
    ms, svc = make(tmp_path)
    ms.delete_account(A)
    assert ms.message_count(A) == 0 and ms.sync_get(A) is None
