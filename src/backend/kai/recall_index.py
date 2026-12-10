import logging
import re
from collections.abc import Callable
from typing import TYPE_CHECKING

import numpy as np

from .onebrain.selector import _STOP

if TYPE_CHECKING:
    import sqlite3

log = logging.getLogger("kai.recall_index")

_TOK = re.compile(r"[\wঀ-৿]+", re.U)


def fts_query(text: str) -> str:
    """Format text into an FTS5 OR query of tokens length >= 2, skipping stopwords."""
    tokens = [t.lower() for t in _TOK.findall(text or "") if len(t) >= 2 and t.lower() not in _STOP]
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"' for t in tokens)


def ensure_fts(conn: sqlite3.Connection) -> None:
    """Ensure FTS5 tables and triggers exist; rebuild if first time created."""
    mem_fts_exists = conn.execute("select 1 from sqlite_master where type='table' and name='memory_fts'").fetchone() is not None
    cortex_fts_exists = conn.execute("select 1 from sqlite_master where type='table' and name='cortex_fts'").fetchone() is not None

    with conn:
        has_mem = conn.execute("select 1 from sqlite_master where type='table' and name='memory'").fetchone() is not None
        if has_mem:
            conn.execute("create virtual table if not exists memory_fts using fts5(text, content='memory', content_rowid='id');")
            conn.execute("create trigger if not exists memory_ai after insert on memory begin insert into memory_fts(rowid, text) values (new.id, new.text); end;")
            conn.execute("create trigger if not exists memory_ad after delete on memory begin insert into memory_fts(memory_fts, rowid, text) values('delete', old.id, old.text); end;")
            conn.execute("create trigger if not exists memory_au after update of text on memory begin insert into memory_fts(memory_fts, rowid, text) values('delete', old.id, old.text); insert into memory_fts(rowid, text) values (new.id, new.text); end;")

        conn.execute("create virtual table if not exists cortex_fts using fts5(text, content='');")

    if not mem_fts_exists or not cortex_fts_exists:
        rebuild_fts(conn)


def rebuild_fts(conn: sqlite3.Connection) -> None:
    """Rebuild memory_fts and refill cortex_fts from active rows."""
    with conn:
        has_mem = conn.execute("select 1 from sqlite_master where type='table' and name='memory'").fetchone() is not None
        has_mem_fts = conn.execute("select 1 from sqlite_master where type='table' and name='memory_fts'").fetchone() is not None
        if has_mem and has_mem_fts:
            conn.execute("insert into memory_fts(memory_fts) values('rebuild')")

        has_cortex = conn.execute("select 1 from sqlite_master where type='table' and name='cortex_memory'").fetchone() is not None
        has_cortex_fts = conn.execute("select 1 from sqlite_master where type='table' and name='cortex_fts'").fetchone() is not None
        if has_cortex_fts:
            conn.execute("drop table if exists cortex_fts")
            conn.execute("create virtual table cortex_fts using fts5(text, content='')")
            if has_cortex:
                rows = conn.execute("select id, subject, predicate, object from cortex_memory where deprecated_at is null").fetchall()
                for r in rows:
                    cortex_fts_insert(conn, r["id"], r["subject"], r["predicate"], r["object"])


def cortex_fts_insert(conn: sqlite3.Connection, rowid: int, subject: str, predicate: str, obj: str) -> None:
    text = f"{subject} {predicate} {obj}"
    conn.execute("insert into cortex_fts(rowid, text) values(?, ?)", (rowid, text))


def cortex_fts_delete(conn: sqlite3.Connection, rowid: int, subject: str, predicate: str, obj: str) -> None:
    text = f"{subject} {predicate} {obj}"
    try:
        conn.execute("insert into cortex_fts(cortex_fts, rowid, text) values('delete', ?, ?)", (rowid, text))
    except Exception as e:
        log.debug("cortex_fts_delete failed for rowid %s: %s", rowid, e)


def cortex_fts_deprecate(conn: sqlite3.Connection, rowid: int, subject: str | None = None, predicate: str | None = None, obj: str | None = None) -> None:
    """Helper to delete a cortex row from FTS on deprecation."""
    if subject is None or predicate is None or obj is None:
        r = conn.execute("select subject, predicate, object from cortex_memory where id=?", (rowid,)).fetchone()
        if not r:
            return
        subject, predicate, obj = r["subject"], r["predicate"], r["object"]
    cortex_fts_delete(conn, rowid, subject, predicate, obj)


def bm25_hits(conn: sqlite3.Connection, table: str, q: str, limit: int = 50) -> dict[int, float]:
    """Return top hits matching q from FTS5 table with normalized score in [0..1]."""
    if not q or table not in ("memory_fts", "cortex_fts"):
        return {}
    try:
        cur = conn.execute(
            f"select rowid, bm25({table}) from {table} where {table} match ? order by bm25({table}) limit ?",
            (q, limit),
        )
        hits: dict[int, float] = {}
        for rowid, score in cur.fetchall():
            s = max(0.0, -score)
            hits[rowid] = s / (s + 1.0)
        return hits
    except Exception:
        return {}


class VectorCache:
    """Tracks normalized embedding matrices per source ('memory'/'cortex') keyed by (tag, count, max_id, max_ts)."""

    def __init__(self) -> None:
        self._keys: dict[str, tuple[str, int, int, str]] = {}
        self._ids: dict[str, list[int]] = {}
        self._mats: dict[str, np.ndarray] = {}

    def _get_key(self, conn: sqlite3.Connection, source: str, tag: str) -> tuple[str, int, int, str]:
        if source == "memory":
            has_table = conn.execute("select 1 from sqlite_master where type='table' and name='memory'").fetchone()
            if not has_table:
                return (tag, 0, 0, "")
            r = conn.execute("select count(*), coalesce(max(id), 0), coalesce(max(updated_at), '') from memory where deleted = 0").fetchone()
            return (tag, int(r[0]), int(r[1]), str(r[2]))
        if source == "cortex":
            has_table = conn.execute("select 1 from sqlite_master where type='table' and name='cortex_memory'").fetchone()
            if not has_table:
                return (tag, 0, 0, "")
            r = conn.execute("select count(*), coalesce(max(id), 0), coalesce(max(created_at), '') from cortex_memory where deprecated_at is null").fetchone()
            return (tag, int(r[0]), int(r[1]), str(r[2]))
        return (tag, 0, 0, "")

    def get(self, conn: sqlite3.Connection, source: str, tag: str, loader: Callable[[sqlite3.Connection, str], list[tuple[int, list[float]]]]) -> tuple[list[int], np.ndarray]:
        key = self._get_key(conn, source, tag)
        if source in self._keys and self._keys[source] == key and source in self._ids and source in self._mats:
            return self._ids[source], self._mats[source]

        pairs = loader(conn, tag)
        ids = [p[0] for p in pairs]
        if pairs:
            arr = np.asarray([p[1] for p in pairs], dtype=np.float32)
            norms = np.linalg.norm(arr, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            mat = arr / norms
        else:
            mat = np.empty((0, 0), dtype=np.float32)

        self._keys[source] = key
        self._ids[source] = ids
        self._mats[source] = mat
        return ids, mat

    def top_k(self, conn: sqlite3.Connection, source: str, tag: str, q: list[float] | None, loader: Callable[[sqlite3.Connection, str], list[tuple[int, list[float]]]], k: int = 50) -> dict[int, float]:
        if q is None:
            return {}
        ids, mat = self.get(conn, source, tag, loader)
        if not ids or mat.size == 0:
            return {}
        q_arr = np.asarray(q, dtype=np.float32)
        norm = np.linalg.norm(q_arr)
        if norm > 0:
            q_arr = q_arr / norm
        sims = mat.dot(q_arr)
        n = len(ids)
        if n <= k:
            order = np.argsort(-sims)
        else:
            part = np.argpartition(-sims, k)[:k]
            order = part[np.argsort(-sims[part])]
        return {ids[idx]: float(sims[idx]) for idx in order}
