"""Crash-recovery matrix test suite (A-OP3):
- Worker crash: auto-restart with exponential backoff
- Retries exhausted: task transitions to needs_attention (AwaitingApproval)
- No duplicate external writes on restart (idempotency key protection)
- Browser crash mid-run: transitions to needs_user with cause
- Sandbox crash mid-run: catches failure, marks failed, releases resources
"""
import pytest

from kai.errors import Conflict
from kai.executor import Executor
from kai.receipts import Receipts
from kai.recovery import CrashSupervisor
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import Risk, Tool, ToolRegistry


def test_worker_crash_retry_with_backoff(tmp_path):
    store = Store(str(tmp_path / "store.db"))
    tid = store.create_task("chat", "user", "Heavy processing")
    store.transition(tid, "Planning")
    store.transition(tid, "Running")

    sup = CrashSupervisor(store, max_retries=3, base_delay_s=2.0)

    # 1st crash
    res1 = sup.handle_worker_crash(tid, "OOM killed worker")
    assert res1["action"] == "restart"
    assert res1["attempt"] == 1
    assert res1["backoff_s"] == 2.0  # 2.0 * 2^0

    # 2nd crash
    res2 = sup.handle_worker_crash(tid, "Host reboot")
    assert res2["action"] == "restart"
    assert res2["attempt"] == 2
    assert res2["backoff_s"] == 4.0  # 2.0 * 2^1

    # 3rd crash
    res3 = sup.handle_worker_crash(tid, "Thread timeout")
    assert res3["action"] == "restart"
    assert res3["attempt"] == 3
    assert res3["backoff_s"] == 8.0  # 2.0 * 2^2

    # Check trace log reflects all crash events
    trace = store.get_trace(tid)
    assert len(trace) == 3
    assert "crash_detected" in trace[0]["action"]


def test_worker_crash_retries_exhausted_needs_attention(tmp_path):
    store = Store(str(tmp_path / "store.db"))
    tid = store.create_task("chat", "user", "Problematic task")
    store.transition(tid, "Planning")
    store.transition(tid, "Running")

    sup = CrashSupervisor(store, max_retries=2, base_delay_s=1.0)

    # Attempt 1 and 2
    sup.handle_worker_crash(tid, "Crash 1")
    sup.handle_worker_crash(tid, "Crash 2")

    # Attempt 3: retries exhausted -> needs_attention
    res = sup.handle_worker_crash(tid, "Crash 3")
    assert res["action"] == "needs_attention"
    assert res["status"] == "AwaitingApproval"

    # Task status in database must be AwaitingApproval
    updated = store.get_task(tid)
    assert updated["status"] == "AwaitingApproval"


async def test_no_duplicate_external_write_on_restart(tmp_path):
    store = Store(str(tmp_path / "store.db"))
    receipts = Receipts(store)
    reg = ToolRegistry()

    sent_emails = []

    def mock_send(to: str, subject: str, body: str):
        sent_emails.append((to, subject, body))
        return "sent"

    reg.register(
        Tool(
            name="mail_send",
            description="Send an email",
            params=dict,
            risk=Risk.WRITE_EXTERNAL,
            handler=mock_send,
        )
    )

    sup = CrashSupervisor(store, receipts=receipts)
    args = {"to": "partner@corp.com", "subject": "Quarterly Report", "body": "Attached"}

    # 1. First execution creates receipt with idempotency key
    from kai.reviews import args_hash
    idem_key = f"mail_send:{args_hash(args)}:rev1"
    receipts.record("mail_send", "WRITE_EXTERNAL", "ok", summary="sent email", idem=idem_key)
    assert receipts.seen(idem_key) is True

    # 2. CrashSupervisor checks idempotency before executing on restart: duplicate blocked!
    with pytest.raises(Conflict, match="this exact action already ran"):
        sup.verify_no_duplicate_external_write("mail_send", args=args, review_id="rev1")

    # 3. Verify through Executor as well
    reviews = Reviews(store)
    executor = Executor(reg, reviews, receipts)
    # Re-executing through executor should detect seen idempotency key and reject. Post-PC-06,
    # `_run` reports this as a denied ExecResult (so a caller like AgentLoop can render and continue)
    # rather than raising Conflict - `_run` is also async (part of the broader async migration), so
    # this must be awaited, not called bare.
    res = await executor._run(reg.get("mail_send"), args, ctx=None, tracker=None, review_id="rev1", t0=0, meta={})
    assert res.status == "denied" and res.error_code == "ALREADY_RAN"

    assert len(sent_emails) == 0  # No second external write was dispatched!


def test_browser_crash_transition_to_needs_user():
    class MockSession:
        def __init__(self, sid):
            self.id = sid
            self.status = "running"
            self.error = None

    class MockBrowserManager:
        def __init__(self):
            self.sessions = {"sess_123": MockSession("sess_123")}
            self.closed = []

        def close(self, sid):
            self.closed.append(sid)
            self.sessions.pop(sid, None)

    mgr = MockBrowserManager()
    sup = CrashSupervisor(store=None)

    res = sup.handle_browser_crash(mgr, "sess_123", cause="Chromium crashed unexpectedly")
    assert res["status"] == "needs_user"
    assert res["cause"] == "Chromium crashed unexpectedly"
    assert "sess_123" in mgr.closed


def test_sandbox_crash_recovery():
    class MockJob:
        def __init__(self, jid):
            self.id = jid
            self.status = "running"
            self.exit_code = None
            self.result = None

    class MockComputer:
        def __init__(self):
            self.jobs = {"job_456": MockJob("job_456")}

    comp = MockComputer()
    sup = CrashSupervisor(store=None)

    res = sup.handle_sandbox_crash(comp, "job_456", cause="Process killed (SIGKILL / memory limit)")
    assert res["status"] == "failed"
    assert comp.jobs["job_456"].status == "failed"
    assert comp.jobs["job_456"].exit_code == -9
