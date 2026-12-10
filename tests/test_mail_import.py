"""PMS-10 / MS-12: old per-message settings carry over once, after the first sync."""
from types import SimpleNamespace

from kai.google.mailstore import MailStore
from kai.google.mailsyncsvc import MailSyncService
from kai.google.mailtriage import MailTriage
from kai.store import Store

A = "google:me@x.com"


def row(i):
    return {"id": f"m{i}", "thread_id": f"t{i}", "from": "A <a@x.com>", "to": "me", "subject": f"S{i}", "snippet": "", "labels": ["INBOX", "UNREAD"],
            "date_ts": 1_800_000_000 - i, "list_unsubscribe": "", "auto_submitted": "", "precedence": ""}


async def test_dismissed_and_seen_keys_are_imported_once(tmp_path):
    st = Store(tmp_path / "i.db")
    ms = MailStore(st)
    ms.upsert_messages(A, [row(1), row(2), row(3)])
    st.set_setting("mail.dismissed", [f"{A}:m1", "imap:other@y.com:zz"])
    st.set_setting("automation.mail_seen", [f"{A}:m2"])
    svc = MailSyncService(SimpleNamespace(list_accounts=lambda: [{"id": A}]), ms, MailTriage(ms, lambda: None), clock=lambda: 1_800_000_100)
    svc._settings_store = st
    assert await svc.import_legacy(A) == 2
    assert ms.get(A, "m1")["dismissed"] == 1 and int(ms.get(A, "m2")["notified_ts"]) == 1_800_000_100 and ms.get(A, "m3")["dismissed"] == 0
    ms.set_fields(A, "m1", dismissed=0)
    assert await svc.import_legacy(A) == 0 and ms.get(A, "m1")["dismissed"] == 0            # second run changes nothing
