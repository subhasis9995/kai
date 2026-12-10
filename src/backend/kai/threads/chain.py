"""The hash chain of a thread's timeline (PTR-10, THR-2 and THR-7).

Each entry's hash covers the previous entry's hash and every immutable field, using the hash of the text rather than the text itself.
So a user-requested erase (the text replaced by a tombstone) leaves the chain valid, while any edit of the rest is detected by `verify`."""
from __future__ import annotations

import datetime
import hashlib
import json

GENESIS = "0" * 64
ERASED = "[erased]"
_FIELDS = ("thread_id", "ts", "kind", "author", "actor", "origin", "session", "message_id", "run_id", "cid", "text_hash", "refs", "cost", "undo")


def now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


def text_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def entry_hash(prev_hash: str, fields: dict) -> str:
    canon = json.dumps({k: fields.get(k) for k in _FIELDS}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256((prev_hash + canon).encode("utf-8")).hexdigest()


def last_hash(conn, thread_id: str) -> str:
    row = conn.execute("select hash from thread_entry where thread_id=? order by id desc limit 1", (thread_id,)).fetchone()
    return row["hash"] if row else GENESIS


def append(conn, thread_id: str, kind: str, text: str = "", *, author: str = "user", actor: str = "user", origin: str = "chat",
           session: str = "", message_id: int | None = None, run_id: str = "", cid: str = "", refs: dict | None = None,
           cost: float = 0.0, undo: dict | None = None, ts: str | None = None) -> dict:
    """Add one entry to the thread's chain and return it. Call inside the caller's transaction; the connection lock serialises writers."""
    fields = {
        "thread_id": thread_id, "ts": ts or now(), "kind": kind, "author": author, "actor": actor, "origin": origin, "session": session,
        "message_id": message_id, "run_id": run_id, "cid": cid, "text_hash": text_hash(text),
        "refs": json.dumps(refs or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=False), "cost": float(cost),
        "undo": json.dumps(undo, sort_keys=True, separators=(",", ":"), ensure_ascii=False) if undo else "",
    }
    prev = last_hash(conn, thread_id)
    h = entry_hash(prev, fields)
    cur = conn.execute(
        "insert into thread_entry(thread_id,ts,kind,author,actor,origin,session,message_id,run_id,cid,text,text_hash,refs,cost,undo,prev_hash,hash) "
        "values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (thread_id, fields["ts"], kind, author, actor, origin, session, message_id, run_id, cid, text, fields["text_hash"], fields["refs"],
         fields["cost"], fields["undo"], prev, h))
    return {"id": cur.lastrowid, **fields, "text": text, "prev_hash": prev, "hash": h}


def verify(conn, thread_id: str) -> dict:
    """Recompute the chain. -> {"ok", "entries", "broken_at" (entry id or None), "reason"}."""
    prev, n = GENESIS, 0
    for row in conn.execute("select * from thread_entry where thread_id=? order by id", (thread_id,)).fetchall():
        n += 1
        if row["prev_hash"] != prev:
            return {"ok": False, "entries": n, "broken_at": row["id"], "reason": "previous hash does not match (an entry was removed or reordered)"}
        if entry_hash(prev, dict(row)) != row["hash"]:
            return {"ok": False, "entries": n, "broken_at": row["id"], "reason": "entry fields were changed"}
        if row["text"] != ERASED and text_hash(row["text"]) != row["text_hash"]:
            return {"ok": False, "entries": n, "broken_at": row["id"], "reason": "entry text was changed"}
        prev = row["hash"]
    return {"ok": True, "entries": n, "broken_at": None, "reason": ""}
