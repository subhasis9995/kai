"""SQLite-backed tool output cache for the agent loop (RT-04 / PRT-04, fixed for AG-2).

Old tool results are evicted from the step prompt only when the history passes `EVICT_RATIO` of the tier's budget, oldest
first, until it fits again. Each evicted result is stored once per (run, history index) - off the event loop - and replaced
by its first `PREVIEW` chars plus a ref the model can read back with the READ tool `tool_output(ref, focus?)`. The newest
RESULT and the newest `ELEMENTS:` page snapshot are never evicted (their element refs are still in use), nor are notes of
an approved action."""
from __future__ import annotations

import datetime
import re
import sqlite3
import uuid
from pathlib import Path

from . import aio
from .paths import app_home, state_dir

PREVIEW = 220
EVICT_RATIO = 0.70
DEFAULT_BUDGET = 24000    # chars, when the model states no window
MIN_EVICT = PREVIEW + 120  # a result this short is not worth a pointer
OUTPUT_CAP = 6000
_REF = re.compile(r"^tc_[0-9a-f]{12}$")
_KEEP = ("RESULT the user approved", "RESULT already done")


class ToolCache:
    def __init__(self, db_path: Path | str | None = None):
        self.db_path = Path(db_path) if db_path is not None else state_dir(app_home()) / "tool_cache.db"
        self._ready = False
        self._refs: dict[tuple[str, int], str] = {}

    # ---- storage (sync; the loop calls these through aio.run_blocking)
    def _conn(self) -> sqlite3.Connection:
        if not self._ready:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(self.db_path) as conn:  # noqa: TID251 - local tool cache storage
                conn.execute("""CREATE TABLE IF NOT EXISTS tool_cache (
                    ref_id TEXT PRIMARY KEY, tool_name TEXT NOT NULL, full_output TEXT NOT NULL, created_at TEXT NOT NULL)""")
            self._ready = True
        return sqlite3.connect(self.db_path)  # noqa: TID251 - local tool cache storage

    def store(self, tool_name: str, full_output: str) -> str:
        ref_id = f"tc_{uuid.uuid4().hex[:12]}"
        now = datetime.datetime.now(datetime.UTC).isoformat()
        with self._conn() as conn:
            conn.execute("INSERT INTO tool_cache (ref_id, tool_name, full_output, created_at) VALUES (?, ?, ?, ?)",
                         (ref_id, tool_name, full_output, now))
        return ref_id

    def get(self, ref_id: str) -> str | None:
        if not _REF.match(str(ref_id or "")):
            return None
        with self._conn() as conn:
            row = conn.execute("SELECT full_output FROM tool_cache WHERE ref_id = ?", (ref_id,)).fetchone()
        return row[0] if row else None

    def purge_older_than(self, days: int = 7) -> int:
        cutoff = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=days)).isoformat()
        with self._conn() as conn:
            return conn.execute("DELETE FROM tool_cache WHERE created_at < ?", (cutoff,)).rowcount

    # ---- eviction (async: one store per (run, index), never on the event loop)
    def forget(self, run_key: str) -> None:
        """Drop a finished run's memo (the stored rows stay readable until purged)."""
        for k in [k for k in self._refs if k[0] == run_key]:
            del self._refs[k]

    async def evict(self, history: list[str], *, run_key: str, budget_chars: int | None = None) -> list[str]:
        budget = budget_chars or DEFAULT_BUDGET
        limit = EVICT_RATIO * budget
        out = list(history)
        size = sum(len(h) + 1 for h in out)
        if size <= limit:
            return out
        results = [i for i, h in enumerate(out) if h.startswith("RESULT ")]
        protect = set(results[-1:]) | set([i for i in results if "ELEMENTS:" in out[i]][-1:])
        for i in results:   # oldest first, only until the prompt fits again
            if size <= limit:
                break
            body = out[i][len("RESULT "):]
            if i in protect or len(body) < MIN_EVICT or out[i].startswith(_KEEP):
                continue
            ref = self._refs.get((run_key, i))
            if ref is None:
                try:
                    ref = await aio.run_blocking(self.store, _tool_of(out, i), body)
                except (OSError, sqlite3.Error):   # cache unavailable: keep the line, the compactor shrinks it
                    continue
                self._refs[(run_key, i)] = ref
            out[i] = f"RESULT {preview(body)} …[{len(body)} chars cached; read with tool_output ref={ref}]"
            size = sum(len(h) + 1 for h in out)
        return out


def _tool_of(history: list[str], i: int) -> str:
    if i > 0 and history[i - 1].startswith("ACTION "):
        parts = history[i - 1].split()
        if len(parts) >= 2:
            return parts[1]
    return "tool"


def preview(body: str) -> str:
    """The first `PREVIEW` chars; an untrusted block keeps its delimiters so the model still sees where data ends."""
    if body.startswith("<<<UNTRUSTED"):
        head, _, rest = body.partition("\n")
        return f"{head}\n{' '.join(rest.split())[:PREVIEW]}\n>>>"
    return " ".join(body.split())[:PREVIEW]


def focus_output(text: str, focus: str = "", cap: int = OUTPUT_CAP) -> str:
    """The cached output, or with `focus` only the paragraphs that mention its words (with a little context)."""
    words = [w for w in re.findall(r"\w{3,}", (focus or "").lower())][:8]
    if not words:
        return text[:cap]
    paras = [p for p in re.split(r"\n\s*\n|\n", text) if p.strip()]
    hits = [k for k, p in enumerate(paras) if any(w in p.lower() for w in words)]
    if not hits:
        return f"(nothing in this output mentions: {focus[:80]})\n" + text[:min(cap, 1500)]
    keep = sorted({j for k in hits for j in (k - 1, k, k + 1) if 0 <= j < len(paras)})
    return "\n".join(paras[j] for j in keep)[:cap]
