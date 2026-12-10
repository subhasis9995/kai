import datetime
import threading

import pytest

from kai.audit import Audit
from kai.errors import Conflict, ReviewExpired
from kai.receipts import Receipts
from kai.reviews import APPROVED, EXECUTED, EXPIRED, PENDING, REJECTED, SUPERSEDED, Reviews
from kai.store import Store


@pytest.fixture
def rv(tmp_path):
    st = Store(tmp_path / "d.db")
    return Reviews(st, Audit(st))


def mk(rv, **kw):
    return rv.create("mail_send", "WRITE_EXTERNAL", {"to": "a@b.co", "body": "hi"}, account="acc1", **kw)


def test_create_approve_finish(rv):
    r = mk(rv)
    assert r["status"] == PENDING and r["args"]["to"] == "a@b.co"
    a = rv.approve(r["id"], version=1, current_account="acc1")
    assert a["status"] == APPROVED
    rv.finish(r["id"], EXECUTED, "ok")
    assert rv.get(r["id"])["status"] == EXECUTED


def test_double_approve_conflicts(rv):
    r = mk(rv)
    rv.approve(r["id"])
    with pytest.raises(Conflict):
        rv.approve(r["id"])


def test_concurrent_decisions_only_one_wins(rv):
    r = mk(rv)
    wins = []

    def go(fn):
        try:
            fn()
            wins.append(1)
        except Conflict:
            pass
    ts = [threading.Thread(target=go, args=(f,)) for f in (lambda: rv.approve(r["id"]), lambda: rv.reject(r["id"]),
                                                            lambda: rv.approve(r["id"]))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(wins) == 1


def test_expiry(rv):
    r = mk(rv)
    past = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=1)).isoformat()
    rv.st.conn.execute("update review set expires=? where id=?", (past, r["id"]))
    with pytest.raises(ReviewExpired):
        rv.approve(r["id"])
    assert rv.get(r["id"])["status"] == EXPIRED
    assert rv.pending() == []


def test_edit_bumps_version_and_refuses_stale_approval(rv):
    r = mk(rv)
    e = rv.edit(r["id"], {"to": "c@d.co", "body": "changed"})
    assert e["version"] == 2 and e["args"]["to"] == "c@d.co"
    with pytest.raises(Conflict):
        rv.approve(r["id"], version=1)
    assert rv.approve(r["id"], version=2)["status"] == APPROVED


def test_account_change_supersedes(rv):
    r = mk(rv)
    with pytest.raises(Conflict):
        rv.approve(r["id"], current_account="other")
    assert rv.get(r["id"])["status"] == SUPERSEDED


def test_invalidate_account_on_disconnect(rv):
    a, b = mk(rv), rv.create("t", "WRITE_EXTERNAL", {}, account="acc2")
    assert rv.invalidate_account("acc1") == 1
    assert rv.get(a["id"])["status"] == SUPERSEDED and rv.get(b["id"])["status"] == PENDING


def test_tampered_args_rejected(rv):
    r = mk(rv)
    rv.st.conn.execute("update review set args_json=? where id=?", ('{"to":"evil@x.com"}', r["id"]))
    with pytest.raises(Conflict):
        rv.approve(r["id"])
    assert rv.get(r["id"])["status"] == REJECTED


def test_receipts_idempotency_and_undo_flag(tmp_path):
    rc = Receipts(Store(tmp_path / "d.db"))
    r = rc.record("mail_send", "WRITE_EXTERNAL", "ok", idem="k1", undo={"tool": "x", "args": {}})
    assert rc.seen("k1") and not rc.seen("k2")
    assert rc.mark_undone(r["id"]) and not rc.mark_undone(r["id"])
    rc.record("t", "READ", "fail", idem="k3")
    assert not rc.seen("k3")  # failed runs may be retried
    assert len(rc.list()) == 2
