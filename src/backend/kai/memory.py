"""Long-term memory (A-M): what Kai learns about you, kept local and fully under your control.

Two-phase learning: (1) extract candidate facts from what the USER said, (2) reconcile them with what is
already known (ADD / UPDATE / DELETE / NONE). Facts must be grounded in the user's own words, secrets are never stored,
and nothing leaves the machine for Claude unless 'share memory with Claude' is switched on."""
import datetime
import json
import logging
import math
import queue
import re
import threading
import time

from . import aio
from .errors import AppError, NotFound, Validation
from .recall_index import ensure_fts
from .skills import hash_embed
from .store import dbcall

log = logging.getLogger("kai.memory")
KINDS = {"preference", "fact", "habit", "goal"}
SIMILAR_MIN = 0.35
_SENSITIVE = re.compile(
    r"(password|passwd|passcode|\botp\b|\bpin\b|cvv|card\s*(number|no)|account\s*(number|no)|aadhaar|aadhar|\bpan\s*(card|number)|"
    r"passport|ssn|secret|api[_ -]?key|token|\b\d{4}[ -]?\d{4}[ -]?\d{4}([ -]?\d{4})?\b)", re.I)
_STOP = {"the", "and", "for", "with", "that", "this", "from", "user", "has", "have", "are", "was", "his", "her", "their", "its", "into"}

SCHEMA = """
create table if not exists memory(
  id integer primary key autoincrement, text text not null, norm text not null, kind text not null default 'fact',
  source text not null default '', confidence real not null default 0.8, emb text, emb_tag text,
  created_at text not null, updated_at text not null, last_used text, use_count integer not null default 0,
  pinned integer not null default 0, deleted integer not null default 0);
create index if not exists memory_norm on memory(norm);
"""


def _now():
    return datetime.datetime.now(datetime.UTC).isoformat()


def _norm(t):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", t.lower())).strip()


def _cos(a, b):
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb) if na and nb and len(a) == len(b) else 0.0


def default_embed(text):
    v = hash_embed(text)
    return f"hash:{len(v)}", v


def is_fallback_tag(tag: str | None) -> bool:
    """Offline hash embedding (memory.default_embed): fine for one comparison, never stored over a real vector (ADR-019 D1)."""
    return str(tag or "").startswith("hash:")


class MemoryStore:
    def __init__(self, store, embed=default_embed):
        """embed(text) -> (tag, vector). Vectors from a different tag are re-embedded lazily."""
        self.st, self.embed = store, embed
        store.conn.executescript(SCHEMA)
        ensure_fts(store.conn)

    # -------------------------------------------------------------------- CRUD
    @staticmethod
    def _row(r):
        return dict(r)

    @dbcall
    def add(self, text, kind="fact", confidence=0.8, source="") -> int:
        text = (text or "").strip()[:300]
        if not text:
            raise Validation("Memory text cannot be empty.")
        if kind not in KINDS:
            raise Validation("Unknown memory kind: " + str(kind))
        n = _norm(text)
        row = self.st.conn.execute("select id, deleted from memory where norm=?", (n,)).fetchone()
        if row:
            if row["deleted"]:
                with self.st.conn:
                    self.st.conn.execute("update memory set deleted=0, updated_at=? where id=?", (_now(), row["id"]))
            return row["id"]
        tag, vec = self.embed(text)
        with self.st.conn:
            c = self.st.conn.execute(
                "insert into memory(text,norm,kind,source,confidence,emb,emb_tag,created_at,updated_at) values(?,?,?,?,?,?,?,?,?)",
                (text, n, kind, str(source)[:60], float(confidence), json.dumps(vec), tag, _now(), _now()))
        return c.lastrowid

    @dbcall
    def get(self, mid) -> dict:
        r = self.st.conn.execute("select * from memory where id=?", (mid,)).fetchone()
        if not r:
            raise NotFound(f"Memory {mid} not found.")
        return self._row(r)

    @dbcall
    def update(self, mid, text, kind=None):
        text = (text or "").strip()[:300]
        if not text:
            raise Validation("Memory text cannot be empty.")
        self.get(mid)
        tag, vec = self.embed(text)
        with self.st.conn:
            self.st.conn.execute("update memory set text=?, norm=?, kind=coalesce(?,kind), emb=?, emb_tag=?, updated_at=? where id=?",
                                 (text, _norm(text), kind, json.dumps(vec), tag, _now(), mid))

    def _flag(self, mid, col, v):
        self.get(mid)
        with self.st.conn:
            self.st.conn.execute(f"update memory set {col}=?, updated_at=? where id=?", (int(v), _now(), mid))

    def pin(self, mid, pinned=True):
        self._flag(mid, "pinned", pinned)

    def delete(self, mid):
        self._flag(mid, "deleted", True)

    @dbcall
    def purge(self, mid):
        """Hard delete (Memory page: 'forget for good')."""
        self.get(mid)
        with self.st.conn:
            self.st.conn.execute("delete from memory where id=?", (mid,))

    @dbcall
    def list(self, q=None, kind=None, include_deleted=False, limit=500):
        sql, a = "select * from memory where 1=1", []
        if not include_deleted:
            sql += " and deleted=0"
        if kind:
            sql += " and kind=?"
            a.append(kind)
        if q:
            sql += " and lower(text) like ?"
            a.append(f"%{q.lower()}%")
        return [self._row(r) for r in self.st.conn.execute(sql + " order by pinned desc, id desc limit ?", (*a, limit))]

    # ---------------------------------------------------------------- retrieval
    def _vec(self, r, tag):
        if r["emb_tag"] == tag and r["emb"]:
            return json.loads(r["emb"])
        t, v = self.embed(r["text"])  # stale embedding: refresh lazily
        if not is_fallback_tag(t) or not r["emb"] or is_fallback_tag(r["emb_tag"]):
            with self.st.conn:
                self.st.conn.execute("update memory set emb=?, emb_tag=? where id=?", (json.dumps(v), t, r["id"]))
        return v

    @dbcall
    def similar(self, text, k=3, min_sim=SIMILAR_MIN):
        tag, q = self.embed(text)
        rows = self.st.conn.execute("select * from memory where deleted=0").fetchall()
        scored = sorted(((_cos(q, self._vec(r, tag)), r) for r in rows), key=lambda x: -x[0])
        return [{**self._row(r), "sim": s} for s, r in scored[:k] if s >= min_sim]

    @dbcall
    def recall(self, query, k=5, min_sim=0.15):
        if k <= 0:
            return []
        out = self.list()  # pinned first
        pinned = [m for m in out if m["pinned"]][:3]
        rel = [m for m in self.similar(query, k=k, min_sim=min_sim) if not m["pinned"]]
        got = pinned + rel[:k]
        if got:
            with self.st.conn:
                self.st.conn.executemany("update memory set use_count=use_count+1, last_used=? where id=?",
                                         [(_now(), m["id"]) for m in got])
        return [self.get(m["id"]) for m in got]

    @dbcall
    def touch(self, ids):
        with self.st.conn:
            self.st.conn.executemany("update memory set use_count=use_count+1, last_used=? where id=?", [(_now(), i) for i in ids])

    @dbcall
    def share_with_claude(self) -> bool:
        return bool(self.st.get_setting("memory.share_claude", False))

    @dbcall
    def set_share_with_claude(self, v: bool):
        self.st.set_setting("memory.share_claude", bool(v))

    @dbcall
    def context(self, query, k=5, for_claude=False) -> str:
        if for_claude and not self.share_with_claude():
            return ""
        mem = self.recall(query, k)
        if not mem:
            return ""
        return "What you know about the user (use only when relevant, never recite it):\n" + "\n".join(f"- {m['text']}" for m in mem)

    async def acontext(self, query, k=5, for_claude=False) -> str:
        return await aio.run_blocking(self.context, query, k, for_claude)

    @dbcall
    def reembed_fallback(self, limit=200) -> int:
        rows = self.st.conn.execute(
            "select id, text from memory where deleted=0 and (emb is null or emb_tag like 'hash:%') limit ?",
            (limit,),
        ).fetchall()
        count = 0
        for r in rows:
            t, v = self.embed(r["text"])
            if is_fallback_tag(t):
                return count
            with self.st.conn:
                self.st.conn.execute("update memory set emb=?, emb_tag=? where id=?", (json.dumps(v), t, r["id"]))
            count += 1
        return count


def _stems(text):
    return {w[:4] for w in re.findall(r"\w+", text.lower()) if len(w) > 2 and w not in _STOP}


def _json(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        return json.loads(m.group(0)) if m else None
    except ValueError:
        return None


class Memorizer:
    def __init__(self, memory, llm, audit, today=datetime.date.today, cortex=None):
        self.mem, self.llm, self.audit, self.today = memory, llm, audit, today
        self.cortex = cortex   # DB-M3: every change is mirrored as a cortex semantic triple (supersede / deprecate)

    def _mirror(self, op, mid, text="", kind="fact"):
        if self.cortex is None:
            return
        try:
            (self.cortex.mirror_set(mid, kind, text) if op == "set" else self.cortex.mirror_drop(mid))
        except Exception:  # noqa: BLE001 - the mirror is best-effort; the memory write already succeeded
            log.warning("cortex mirror failed", exc_info=True)

    def _grounded(self, fact, user_text):
        need = _stems(fact)
        return bool(need) and len(need & _stems(user_text)) / len(need) >= 0.5

    def learn(self, user_text, source="") -> int:
        """Learn from one user message. Never raises; returns the number of memory changes."""
        text = (user_text or "").strip()
        if text.startswith("/"):   # a command still carries preferences in its arguments: learn from those, not the command word
            text = text.partition(" ")[2].strip()
        if len(text) < 15:
            return 0
        t0, counts = time.monotonic(), {"added": 0, "updated": 0, "deleted": 0}
        try:
            raw = self.llm.ask("memory_extract", f"Today is {self.today().isoformat()}.\n\nUser message:\n{text}",
                               feature="memory", ref=source).text
            facts = [f for f in (_json(raw) or {}).get("facts", []) if isinstance(f, dict)]
            todo, reconcile = [], []
            for f in facts[:6]:
                ft, kind = str(f.get("text", "")).strip(), f.get("kind", "fact")
                if not ft or kind not in KINDS or _SENSITIVE.search(ft) or _SENSITIVE.search(text) and _SENSITIVE.search(ft):
                    continue
                if not self._grounded(ft, text):
                    continue
                todo.append((ft, kind, float(f.get("confidence", 0.7) or 0.7)))
            for ft, kind, conf in todo:
                sims = self.mem.similar(ft, k=3)
                if sims:
                    reconcile.append((ft, kind, conf, sims))
                else:
                    self._mirror("set", self.mem.add(ft, kind, conf, source), ft, kind)
                    counts["added"] += 1
            if reconcile:
                self._reconcile(reconcile, source, counts)
            self.audit.record("system", "memory.learn", source or "chat", "ok", None, (time.monotonic() - t0) * 1000, counts)
        except AppError as e:
            log.warning("memory learn failed: %s", e.code)
            self.audit.record("system", "memory.learn", source or "chat", "fail", e.code, (time.monotonic() - t0) * 1000)
        except Exception:  # noqa: BLE001 - learning must never break a chat turn
            log.exception("memory learn crashed")
            self.audit.record("system", "memory.learn", source or "chat", "fail", "INTERNAL")
        return counts["added"] + counts["updated"]

    def _reconcile(self, items, source, counts):
        existing = {}
        for _, _, _, sims in items:
            for s in sims:
                existing[s["id"]] = s["text"]
        prompt = ("NEW facts:\n" + "\n".join(f"{i}. {t}" for i, (t, _, _, _) in enumerate(items, 1)) +
                  "\n\nEXISTING memories:\n" + "\n".join(f"id {i}: {t}" for i, t in existing.items()))
        d = _json(self.llm.ask("memory_update", prompt, feature="memory", ref=source).text) or {}
        for op in d.get("ops", []):
            try:
                n, ev, target, text = int(op.get("fact")), str(op.get("event", "")).upper(), op.get("target"), str(op.get("text") or "").strip()
            except (TypeError, ValueError):
                continue
            if not (1 <= n <= len(items)):
                continue
            ft, kind, conf, _ = items[n - 1]
            valid = target in existing if target is not None else False
            if ev == "ADD":
                self._mirror("set", self.mem.add(text or ft, kind, conf, source), text or ft, kind)
                counts["added"] += 1
            elif ev == "UPDATE" and valid and text:
                self.mem.update(target, text, kind)
                self._mirror("set", target, text, kind or self.mem.get(target)["kind"])
                counts["updated"] += 1
            elif ev == "DELETE" and valid:
                self.mem.delete(target)
                self._mirror("drop", target)
                counts["deleted"] += 1


class Learner:
    """Runs Memorizer.learn on a background thread so replies are never delayed; drops work if the queue is full."""

    def __init__(self, memorizer, maxsize=20):
        self.m, self.q, self._started = memorizer, queue.Queue(maxsize=maxsize), False
        self._lock, self._threading = threading.Lock(), threading

    def submit(self, sid, text, ans=None):
        with self._lock:
            if not self._started:
                self._thread = self._threading.Thread(target=self._run, name="memory-learner", daemon=True)
                self._thread.start()
                self._started = True
        try:
            self.q.put_nowait((sid, text))
        except queue.Full:
            log.warning("memory queue full; skipping one message")

    def stop(self, timeout=5):
        """Ask the worker thread to exit (after the current item) and wait for it."""
        self.q.put(None)
        t = getattr(self, "_thread", None)
        if t:
            t.join(timeout)

    def _run(self):
        while True:
            item = self.q.get()
            if item is None:
                self.q.task_done()
                return
            sid, text = item
            try:
                self.m.learn(text, source=f"chat:{sid}")
            finally:
                self.q.task_done()

    def flush(self, timeout=5):
        """Test helper: wait until queued work is done."""
        self.q.join()
