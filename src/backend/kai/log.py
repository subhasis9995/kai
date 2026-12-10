"""Structured logging (A-X1): JSON lines, rotating files in data/logs, correlation id, secret redaction."""
import atexit
import contextvars
import copy
import json
import logging
import queue
import re
import time
import uuid
from logging.handlers import QueueHandler, QueueListener, RotatingFileHandler

from .paths import state_dir

_cid = contextvars.ContextVar("cid", default="-")

_REDACT = [
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"), r"\1***"),
    (re.compile(r"\b(?:sk|ghp|gho|xox[bp]|AIza)[-_A-Za-z0-9]{10,}"), "***"),
    (re.compile(r"(?i)\b(api[_-]?key|token|password|passwd|secret|authorization)\b(\s*[=:]\s*)\S+"), r"\1\2***"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "***@***"),
    (re.compile(r"(?<!\w)\+?\d[\d\s().-]{8,}\d"), "***"),
]


def redact(text) -> str:
    text = str(text)
    for rx, sub in _REDACT:
        text = rx.sub(sub, text)
    return text


def new_cid(prefix="req") -> str:
    c = f"{prefix}-{uuid.uuid4().hex[:8]}"
    _cid.set(c)
    return c


def set_cid(c: str):
    _cid.set(c)


def get_cid() -> str:
    return _cid.get()


# AG-11: the unit of work a model call belongs to (a chat turn or a durable run). The gateway stamps it on every usage row
# (`usage.cid`), so "what did this turn / run cost" is one query instead of an id watermark that also counts concurrent work.
_turn = contextvars.ContextVar("turn_id", default="")


def new_turn(prefix: str = "turn") -> str:
    """Start a new unit of work in the current context and return its id (e.g. `turn-1a2b3c4d`)."""
    t = f"{prefix}-{uuid.uuid4().hex[:10]}"
    _turn.set(t)
    return t


def set_turn(turn_id: str):
    """Set the unit-of-work id; returns the token for `reset_turn` (a run starter restores the caller's id when it ends)."""
    return _turn.set(str(turn_id or "")[:60])


def reset_turn(token) -> None:
    try:
        _turn.reset(token)
    except ValueError:   # reset from another context (a generator closed elsewhere): keep the current value
        pass


def get_turn() -> str:
    return _turn.get()


# PTR-13 (THR-7): the thread (`T-12`) the current work is for; the ledger stamps it on usage rows so a thread's cost is one query.
_thread = contextvars.ContextVar("thread_ref", default="")


def set_thread(ref: str):
    return _thread.set(str(ref or "")[:20])


def reset_thread(token) -> None:
    try:
        _thread.reset(token)
    except ValueError:
        pass


def get_thread() -> str:
    return _thread.get()


class JsonFormatter(logging.Formatter):
    def format(self, record):
        d = {"ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"), "level": record.levelname,
             "logger": record.name, "cid": getattr(record, "cid", None) or get_cid(), "msg": redact(record.getMessage())}
        if turn := getattr(record, "turn", None):
            d["turn"] = turn
        d.update(getattr(record, "ctx", {}))
        if record.exc_info:
            d["exc"] = redact(self.formatException(record.exc_info))
        elif record.exc_text:  # QueueHandler already rendered the traceback on the emitting thread
            d["exc"] = redact(record.exc_text)
        return json.dumps(d, ensure_ascii=False, default=str)


def event(logger, level, msg, **ctx):
    """Log msg with structured context fields (names/sizes only, never message bodies)."""
    logger.log(level, msg, extra={"ctx": ctx})


class _CidQueueHandler(QueueHandler):
    """Non-blocking hand-off: the emitting task only enqueues. The correlation id is stamped here because the
    contextvar does not exist on the listener thread that does the file IO."""

    def prepare(self, record):
        rec = copy.copy(record)
        rec.cid = get_cid()
        rec.turn = get_turn()
        rec.msg, rec.args = record.getMessage(), None
        rec.exc_text = logging.Formatter().formatException(record.exc_info) if record.exc_info else record.exc_text
        rec.exc_info = rec.stack_info = None
        return rec

    def handleError(self, record):  # queue full / closed: never raise into application code
        pass


_listeners: dict[str, tuple[QueueListener, "queue.Queue", _CidQueueHandler, bool]] = {}


def setup_logging(home, level="INFO", name="app", console=False, max_bytes=2_000_000, backups=5):
    """Idempotent. Log records go through a queue to one background listener that owns the file/console IO, so
    logging never blocks the event loop. Call shutdown_logging() (lifespan does) to flush and stop."""
    root = logging.getLogger("kai")
    root.setLevel(level)
    root.propagate = False
    path = state_dir(home) / "data" / "logs" / f"{name}.log"
    key = str(path)
    if key in _listeners and _listeners[key][3] == bool(console):
        return path
    if key in _listeners:
        _stop(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = []
    fh = RotatingFileHandler(path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8")
    fh.setFormatter(JsonFormatter())
    handlers.append(fh)
    if console:
        c = logging.StreamHandler()
        c.setFormatter(JsonFormatter())
        handlers.append(c)
    q: queue.Queue = queue.Queue(-1)
    qh = _CidQueueHandler(q)
    listener = QueueListener(q, *handlers, respect_handler_level=True)
    listener.start()
    root.addHandler(qh)
    _listeners[key] = (listener, q, qh, bool(console))
    return path


def flush(timeout: float = 5.0) -> None:
    """Block until every queued record has been written (tests, shutdown). Not for use on the event loop."""
    end = time.monotonic() + timeout
    for _, q, _, _ in list(_listeners.values()):
        while q.unfinished_tasks and time.monotonic() < end:
            time.sleep(0.005)
    for listener, *_ in list(_listeners.values()):
        for h in listener.handlers:
            h.flush()


def _stop(key: str) -> None:
    listener, q, qh, _ = _listeners.pop(key)
    logging.getLogger("kai").removeHandler(qh)
    listener.stop()  # drains the queue first
    for h in listener.handlers:
        h.close()


def shutdown_logging() -> None:
    for key in list(_listeners):
        _stop(key)


atexit.register(shutdown_logging)
