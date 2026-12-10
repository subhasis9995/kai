import json
import logging

from kai import log


def test_redacts_secrets_and_pii():
    t = log.redact("key=sk-abcdefghijklmnop token: abc123 Bearer abcdefgh12345 me@x.com +91 98765 43210")
    assert "sk-abcdef" not in t and "abc123" not in t and "abcdefgh12345" not in t
    assert "me@x.com" not in t and "98765" not in t


def test_json_file_with_cid(tmp_path):
    path = log.setup_logging(tmp_path, name="t1")
    cid = log.new_cid("job")
    lg = logging.getLogger("kai.t")
    log.event(lg, logging.INFO, "hello password=hunter2", action="x", n=3)
    log.flush()
    d = json.loads(path.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert d["cid"] == cid and d["level"] == "INFO" and d["n"] == 3 and "hunter2" not in d["msg"]


def test_setup_idempotent(tmp_path):
    log.setup_logging(tmp_path, name="t2")
    n = len(logging.getLogger("kai").handlers)
    log.setup_logging(tmp_path, name="t2")
    assert len(logging.getLogger("kai").handlers) == n


def test_logging_is_queued_not_inline(tmp_path):
    """The emitting thread only enqueues; file IO belongs to the listener thread."""
    import threading
    path = log.setup_logging(tmp_path, name="t3")
    qh = [h for h in logging.getLogger("kai").handlers if isinstance(h, log._CidQueueHandler)]
    assert qh and not any(type(h).__name__ == "RotatingFileHandler" for h in logging.getLogger("kai").handlers)
    logging.getLogger("kai.t").error("boom", exc_info=ValueError("v"))
    log.flush()
    d = json.loads(path.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert d["level"] == "ERROR" and "ValueError" in d["exc"]
    assert threading.current_thread().name  # sanity


def test_cid_is_captured_on_emitting_context(tmp_path):
    path = log.setup_logging(tmp_path, name="t4")
    log.set_cid("cid-emit")
    logging.getLogger("kai.t").info("x")
    log.set_cid("other")
    log.flush()
    assert json.loads(path.read_text(encoding="utf-8").splitlines()[-1])["cid"] == "cid-emit"
