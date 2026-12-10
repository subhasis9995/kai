"""Hippocampal & Cortical Memory Architecture (Phase 3 / P32-01).

Implements a structured tripartite cognitive memory model:
1. Episodic: Temporal trace records of interactions, tasks, and reflections.
2. Semantic: Structured knowledge graph (Subject-Predicate-Object triples) with confidence and context.
3. Procedural: Condition-Action heuristics and tool usage patterns.

Includes contradiction detection and temporal deprecation/superseding to prevent cognitive dissonance.
"""
import datetime
import logging
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field

from .recall_index import cortex_fts_delete, cortex_fts_insert, ensure_fts
from .store import Store, dbcall, ensure_column
from .tools_registry import Risk, Tool, ToolRegistry

log = logging.getLogger("kai.memory.cortex")


def _now_iso() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


@dataclass
class MemoryNode:
    id: int | None
    kind: str  # "episodic" | "semantic" | "procedural"
    subject: str
    predicate: str
    object: str
    context: str = ""
    confidence: float = 1.0
    created_at: str = ""
    deprecated_at: str | None = None
    superseded_by: int | None = None


class MemoryCortex:
    def __init__(self, store: Store, llm=None):
        self.st = store
        self.llm = llm
        self.ensure_schema()

    @dbcall
    def ensure_schema(self):
        """Idempotently initialize cortex_memory SQLite table."""
        with self.st.conn:
            self.st.conn.execute("""
                CREATE TABLE IF NOT EXISTS cortex_memory (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    predicate TEXT NOT NULL,
                    object TEXT NOT NULL,
                    context TEXT DEFAULT '',
                    confidence REAL DEFAULT 1.0,
                    created_at TEXT NOT NULL,
                    deprecated_at TEXT,
                    superseded_by INTEGER,
                    FOREIGN KEY(superseded_by) REFERENCES cortex_memory(id)
                )
            """)
            self.st.conn.execute("CREATE INDEX IF NOT EXISTS idx_cortex_kind ON cortex_memory(kind)")
            self.st.conn.execute("CREATE INDEX IF NOT EXISTS idx_cortex_sub_pred ON cortex_memory(subject, predicate)")
        ensure_column(self.st.conn, "cortex_memory", "emb", "text")
        ensure_column(self.st.conn, "cortex_memory", "emb_tag", "text")
        ensure_fts(self.st.conn)

    @dbcall
    def remember_episodic(self, source_ref: str, summary: str, details: str = "") -> int:
        """Store an episodic event from a task or conversation."""
        now = _now_iso()
        with self.st.conn:
            cur = self.st.conn.execute(
                """INSERT INTO cortex_memory (kind, subject, predicate, object, context, confidence, created_at)
                   VALUES ('episodic', ?, 'occurred', ?, ?, 1.0, ?)""",
                (source_ref, summary, details, now)
            )
            new_id = cur.lastrowid
            cortex_fts_insert(self.st.conn, new_id, source_ref, "occurred", summary)
            return new_id

    @dbcall
    def remember_semantic(self, subject: str, predicate: str, obj: str, context: str = "",
                          confidence: float = 1.0, exclusive: bool | None = None) -> int:
        """Store a semantic triple. Resolves contradictions by deprecating older contradictory facts

        when exclusive=True or when the predicate is inherently functional (e.g. 'prefers_*', 'port', 'theme').
        """
        now = _now_iso()
        is_exclusive = exclusive
        if is_exclusive is None:
            functional_predicates = {"port", "theme", "status", "version", "path", "root", "color"}
            is_exclusive = predicate in functional_predicates or predicate.startswith("prefers_")

        with self.st.conn:
            existing = []
            if is_exclusive:
                existing = self.st.conn.execute(
                    """SELECT id, object FROM cortex_memory
                       WHERE kind = 'semantic' AND subject = ? AND predicate = ? AND deprecated_at IS NULL""",
                    (subject, predicate)
                ).fetchall()

            cur = self.st.conn.execute(
                """INSERT INTO cortex_memory (kind, subject, predicate, object, context, confidence, created_at)
                   VALUES ('semantic', ?, ?, ?, ?, ?, ?)""",
                (subject, predicate, obj, context, confidence, now)
            )
            new_id = cur.lastrowid
            cortex_fts_insert(self.st.conn, new_id, subject, predicate, obj)

            if is_exclusive:
                for row in existing:
                    old_id = row["id"]
                    old_obj = row["object"]
                    if old_obj != obj:
                        log.info("Deprecating memory #%s (%s %s %s) in favor of #%s (%s)",
                                 old_id, subject, predicate, old_obj, new_id, obj)
                        self.st.conn.execute(
                            "UPDATE cortex_memory SET deprecated_at = ?, superseded_by = ? WHERE id = ?",
                            (now, new_id, old_id)
                        )
                        cortex_fts_delete(self.st.conn, old_id, subject, predicate, old_obj)

            return new_id

    @dbcall
    def mirror_set(self, mem_id: int, mem_kind: str, text: str) -> int:
        """Mirror a MemoryStore row as a semantic triple tagged `context='mem:<id>'`; the previous mirror (if any) is
        superseded by the new one (DB-M3). `MemoryStore` stays canonical: `Brain.recall` skips mirrored rows."""
        now, tag = _now_iso(), f"mem:{mem_id}"
        with self.st.conn:
            old = self.st.conn.execute("SELECT id, subject, predicate, object FROM cortex_memory WHERE context = ? AND deprecated_at IS NULL", (tag,)).fetchall()
            new_id = self.st.conn.execute(
                "INSERT INTO cortex_memory (kind, subject, predicate, object, context, confidence, created_at) VALUES ('semantic','user',?,?,?,1.0,?)",
                (mem_kind, text, tag, now)).lastrowid
            cortex_fts_insert(self.st.conn, new_id, "user", mem_kind, text)
            for r in old:
                self.st.conn.execute("UPDATE cortex_memory SET deprecated_at = ?, superseded_by = ? WHERE id = ?", (now, new_id, r["id"]))
                cortex_fts_delete(self.st.conn, r["id"], r["subject"], r["predicate"], r["object"])
        return new_id

    @dbcall
    def mirror_drop(self, mem_id: int) -> None:
        tag = f"mem:{mem_id}"
        with self.st.conn:
            old = self.st.conn.execute("SELECT id, subject, predicate, object FROM cortex_memory WHERE context = ? AND deprecated_at IS NULL", (tag,)).fetchall()
            self.st.conn.execute("UPDATE cortex_memory SET deprecated_at = ? WHERE context = ? AND deprecated_at IS NULL",
                                 (_now_iso(), tag))
            for r in old:
                cortex_fts_delete(self.st.conn, r["id"], r["subject"], r["predicate"], r["object"])

    @dbcall
    def remember_procedural(self, tool_or_skill: str, condition: str, action: str, outcome: str = "success",
                            confidence: float = 1.0) -> int:
        """Store a procedural pattern / heuristic."""
        now = _now_iso()
        with self.st.conn:
            cur = self.st.conn.execute(
                """INSERT INTO cortex_memory (kind, subject, predicate, object, context, confidence, created_at)
                   VALUES ('procedural', ?, ?, ?, ?, ?, ?)""",
                (tool_or_skill, condition, action, outcome, confidence, now)
            )
            new_id = cur.lastrowid
            cortex_fts_insert(self.st.conn, new_id, tool_or_skill, condition, action)
            return new_id

    def _search(self, query: str, kinds: list[str] | None, *, deprecated: bool) -> list[dict]:
        q = "SELECT * FROM cortex_memory WHERE 1=1"
        args: list[Any] = []
        q += " AND deprecated_at IS NOT NULL" if deprecated else " AND deprecated_at IS NULL"
        if kinds:
            q += f" AND kind IN ({','.join('?' * len(kinds))})"  # noqa: S608 - placeholders are '?' only
            args.extend(kinds)
        pattern = f"%{query}%"
        q += " AND (subject LIKE ? OR predicate LIKE ? OR object LIKE ? OR context LIKE ?)"
        args.extend([pattern, pattern, pattern, pattern])
        q += " ORDER BY confidence DESC, id DESC"
        rows = self.st.conn.execute(q, args).fetchall()
        return [dict(r) for r in rows]

    def _current_version(self, row: dict) -> dict | None:
        """Follow `superseded_by` to the fact that replaced `row`; `None` if the chain is broken."""
        cur, seen = row, set()
        while cur.get("superseded_by") is not None and cur["id"] not in seen:
            seen.add(cur["id"])
            nxt = self.st.conn.execute("SELECT * FROM cortex_memory WHERE id = ?", (cur["superseded_by"],)).fetchone()
            if nxt is None:
                return None
            cur = dict(nxt)
        return cur if cur.get("deprecated_at") is None else None

    @dbcall
    def recall(self, query: str, kinds: str | list[str] | None = None, active_only: bool = True,
              limit: int = 10) -> list[dict]:
        """Recall matching memories by substring match across subject, predicate, object, and context, ranked by
        confidence then recency. A query that only matches a now-superseded value still surfaces (as the CURRENT
        fact, annotated `note: "(superseded: <old> -> <new>)"`) instead of coming back empty (C-B5) - unless
        `active_only=False`, which returns every matching row, deprecated or not, exactly as stored."""
        kind_list = [kinds] if isinstance(kinds, str) else (list(kinds) if kinds else None)
        rows = self._search(query, kind_list, deprecated=False)
        if not active_only:
            rows = rows + self._search(query, kind_list, deprecated=True)
            return sorted(rows, key=lambda r: (-r["confidence"], -r["id"]))[:limit]
        seen_ids = {r["id"] for r in rows}
        for old in self._search(query, kind_list, deprecated=True):
            current = self._current_version(old)
            if current is not None and current["id"] not in seen_ids:
                entry = dict(current)
                entry["note"] = f"(superseded: {old['object']} -> {current['object']})"
                rows.append(entry)
                seen_ids.add(current["id"])
        return rows[:limit]

    @dbcall
    def history_of(self, subject: str, predicate: str) -> list[dict]:
        """Retrieve historical lineage of beliefs for a subject and predicate."""
        rows = self.st.conn.execute(
            """SELECT * FROM cortex_memory
               WHERE subject = ? AND predicate = ?
               ORDER BY id ASC""",
            (subject, predicate)
        ).fetchall()
        return [dict(r) for r in rows]

    @dbcall
    def active_semantic_graph(self) -> list[dict]:
        """Return all active semantic triples as knowledge graph edges."""
        rows = self.st.conn.execute(
            """SELECT id, subject, predicate, object, context, confidence, created_at
               FROM cortex_memory
               WHERE kind = 'semantic' AND deprecated_at IS NULL
               ORDER BY subject, predicate"""
        ).fetchall()
        return [dict(r) for r in rows]


class RecallArgs(BaseModel):
    query: str = Field(max_length=300)
    kind: str | None = None
    limit: int = Field(10, ge=1, le=50)


def _format_recall(rows: list[dict]) -> str:
    if not rows:
        return "No relevant memories found."
    lines = [f"- [{r['kind']}] {r['subject']} {r['predicate']} {r['object']}" + (f" {r['note']}" if r.get("note") else "")
            for r in rows]
    return "\n".join(lines)


def register_memory_tools(reg: ToolRegistry, cortex: MemoryCortex, brain=None, tool_cache=None) -> list[str]:
    """Register `recall_memory` as a first-class `Risk.READ` tool over the cortex's structured
    episodic/semantic/procedural graph (C-B5). It sees the cortex, so superseded facts are surfaced
    instead of silently dropped."""
    def recall_memory(query: str, kind: str | None = None, limit: int = 10) -> str:
        if brain is not None:   # PD-11: merged semantic recall over both stores (cortex.recall stays the substring path)
            got = brain.recall(query, k=limit, kinds=kind, hops=1)
            return "\n".join(f"- [{g['kind']}] {g['text']}" for g in got) or "No relevant memories found."
        return _format_recall(cortex.recall(query, kinds=kind, limit=limit))

    reg.register(Tool("recall_memory",
                      "Retrieve stored facts, habits and user preferences from structured memory. "
                      "Superseded facts are shown as '(superseded: <old> -> <new>)'.",
                      RecallArgs, Risk.READ, recall_memory))
    names = ["recall_memory"]
    if reg.register(memory_promote_tool(cortex), replace=True) is not None:
        names.append("memory_promote")
    if reg.register(tool_output_tool(tool_cache), replace=True, probe=_cache_probe(tool_cache),
                    degraded_reason="tool output cache not writable") is not None:
        names.append("tool_output")
    return names


class PromoteArgs(BaseModel):
    title: str = Field(max_length=120)
    text: str = Field(min_length=1, max_length=1000)


def memory_promote_tool(cortex: MemoryCortex) -> Tool:
    """AG-7: an agent run's decisions become one episodic memory row only through this WRITE_LOCAL tool, so the Executor
    decides it (policy, audit). `clean_context` = denied after untrusted content (a hostile page must never plant
    "memories"); sensitive text (passwords, card or account numbers...) is refused."""
    from .errors import Validation  # noqa: PLC0415
    from .memory import _SENSITIVE  # noqa: PLC0415

    def memory_promote(title: str, text: str) -> str:
        if _SENSITIVE.search(text) or _SENSITIVE.search(title):
            raise Validation("this looks like sensitive information; it is not saved as a memory")
        cortex.remember_episodic(title.strip()[:120], " ".join(text.split())[:1000], "promoted from working memory")
        return "Promoted to memory."

    return Tool("memory_promote", "Save this run's decisions as one lasting memory (only after reading nothing untrusted).",
                PromoteArgs, Risk.WRITE_LOCAL, memory_promote, tags=("clean_context",),
                preview_fn=lambda a: f"Remember: {str(a.get('text', ''))[:100]}")


class ToolOutputArgs(BaseModel):
    ref: str = Field(pattern=r"^tc_[0-9a-f]{12}$")
    focus: str = Field("", max_length=200)


def tool_output_tool(cache=None) -> Tool:
    """AG-2: read back a tool result the loop evicted from the prompt (`...cached; read with tool_output ref=tc_...`)."""
    from .errors import NotFound  # noqa: PLC0415
    from .tool_cache import ToolCache, focus_output  # noqa: PLC0415
    cache = cache if cache is not None else ToolCache()

    def tool_output(ref: str, focus: str = "") -> str:
        text = cache.get(ref)
        if text is None:
            raise NotFound(f"no cached tool output {ref}", "Use a ref shown in this run's history")
        return focus_output(text, focus)

    return Tool("tool_output", "Read the full text of an earlier tool result that was shortened to a ref; "
                "focus = words to keep only the matching parts.", ToolOutputArgs, Risk.READ, tool_output,
                untrusted_output=True, idempotent=True)


def _cache_probe(cache=None):
    def probe() -> bool:
        from .tool_cache import ToolCache  # noqa: PLC0415
        (cache if cache is not None else ToolCache())._conn().close()
        return True
    return probe
