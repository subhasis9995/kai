from kai.audit import Audit
from kai.store import Store


def test_record_and_query(tmp_path):
    a = Audit(Store(tmp_path / "d.db"))
    a.record("user", "llm.call", "chat", latency_ms=12, meta={"tokens": 5, "prompt": "x" * 500, "ok": True})
    a.record("scheduler", "job.run", "morning_brief", outcome="fail", error_code="TIMEOUT")
    assert [r["action"] for r in a.query()] == ["job.run", "llm.call"]
    assert a.query(outcome="fail")[0]["error_code"] == "TIMEOUT"
    assert a.query(action="llm.call")[0]["meta"] == {"tokens": 5, "ok": True}  # long text values dropped


def test_never_raises_and_never_stores_secret_keys(tmp_path):
    st = Store(tmp_path / "d.db")
    a = Audit(st)
    st.conn.execute("drop table audit")
    a.record("user", "x", "y")  # audit failure swallowed
    a2 = Audit(st)
    a2.record("user", "x", "y", meta={"api_key": "short", "n": 1})
    assert a2.query()[0]["meta"] == {"n": 1}


def test_purge_old(tmp_path):
    a = Audit(Store(tmp_path / "d.db"))
    a.record("user", "old", "")
    a.st.conn.execute("update audit set ts='2020-01-01T00:00:00+00:00'")
    a.record("user", "new", "")
    assert a.purge(days=180) == 1 and len(a.query()) == 1
