"""Goal Progress & Semantic Alignment Tracking (Phase 4 / P33-02).

Maps individual user tasks to overarching semantic goals:
1. Tracks multi-task progress velocities towards high-level milestones.
2. Automatically aligns incoming tasks with existing strategic goals.
3. Records milestone completion into Hippocampal MemoryCortex.
"""
import datetime
import logging
from typing import Any

from .automation.goals import goal_progress
from .memory import _cos, default_embed
from .memory_cortex import MemoryCortex
from .store import Store, dbcall

log = logging.getLogger("kai.goals")

ALIGN_MIN_SIM = 0.62  # C-T7: embedding cosine floor for auto-aligning a task to a goal


def _now_iso() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


class GoalTracker:
    def __init__(self, store: Store, cortex: MemoryCortex | None = None, llm=None, embed=None):
        """`embed(text) -> (tag, vector)` - same contract as `MemoryStore.embed` (and normally the
        exact same callable, wired in `services.py`), used to auto-align tasks to goals by meaning
        instead of shared vocabulary. Defaults to the offline hash embedder so this class still works
        standalone (tests, no model configured)."""
        self.st = store
        self.cortex = cortex
        self.llm = llm
        self.embed = embed or default_embed
        self.ensure_schema()

    @dbcall
    def ensure_schema(self):
        """Idempotently initialize goal tracking tables. `goal_link` is the SHARED cross-feature table
        (also written by `automation.goals.Goals` for watch/routine/idea/document links - PE-06/07);
        task links used to go into a separate `goal_task` table that the Goals UI never read at all
        (C-T7). Any rows already in `goal_task` are migrated in once, then the table is dropped."""
        with self.st.conn:
            self.st.conn.execute("""
                CREATE TABLE IF NOT EXISTS goal (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    status TEXT DEFAULT 'active',
                    progress REAL DEFAULT 0.0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            self.st.conn.execute("""
                CREATE TABLE IF NOT EXISTS goal_link (
                    goal_id INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    ref TEXT NOT NULL,
                    PRIMARY KEY(goal_id, kind, ref)
                )
            """)
            if self.st.conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='goal_task'").fetchone():
                self.st.conn.execute(
                    """INSERT OR IGNORE INTO goal_link (goal_id, kind, ref)
                       SELECT goal_id, 'task', CAST(task_id AS TEXT) FROM goal_task""")
                self.st.conn.execute("DROP TABLE goal_task")

    @dbcall
    def create_goal(self, title: str, description: str = "") -> int:
        """Create a new high-level semantic goal."""
        now = _now_iso()
        with self.st.conn:
            cur = self.st.conn.execute(
                """INSERT INTO goal (title, description, status, progress, created_at, updated_at)
                   VALUES (?, ?, 'active', 0.0, ?, ?)""",
                (title.strip(), description.strip(), now, now)
            )
            return cur.lastrowid

    @dbcall
    def link_task(self, goal_id: int, task_id: int):
        """Link a task to a goal via the shared `goal_link` table (kind='task') - the same table
        `GET /api/goals/{id}/links` (automation/service.py) reads, so orchestrator-auto-aligned tasks
        actually show up in the Goals UI (they did not, before C-T7)."""
        with self.st.conn:
            self.st.conn.execute(
                "INSERT OR IGNORE INTO goal_link (goal_id, kind, ref) VALUES (?, 'task', ?)",
                (goal_id, str(task_id))
            )
            self.st.conn.execute(
                "UPDATE goal SET updated_at = ? WHERE id = ?",
                (_now_iso(), goal_id)
            )

    @dbcall
    def best_goal(self, text: str) -> int | None:
        """The active goal `text` is most semantically similar to (cosine >= ALIGN_MIN_SIM), else None. Does not link anything."""
        if not text.strip():
            return None
        active_goals = self.list_goals(status="active")
        if not active_goals:
            return None

        _, task_vec = self.embed(text)
        best_goal_id, best_sim = None, 0.0
        for g in active_goals:
            gtext = f"{g['title']} {g['description']}".strip()
            if not gtext:
                continue
            _, goal_vec = self.embed(gtext)
            sim = _cos(task_vec, goal_vec)
            if sim > best_sim:
                best_sim, best_goal_id = sim, g["id"]
        self._last_sim = best_sim
        return best_goal_id if best_goal_id is not None and best_sim >= ALIGN_MIN_SIM else None

    @dbcall
    def auto_align_task(self, task_id: int, task_message: str) -> int | None:
        """Match a task to the most semantically similar active goal via embedding cosine similarity
        (C-T7). Replaces a "one shared word of 3+ letters" heuristic that linked nearly any task to
        nearly any goal (e.g. both mentioning "app" or "task")."""
        best_goal_id = self.best_goal(task_message)
        if best_goal_id is not None:
            self.link_task(best_goal_id, task_id)
            log.info("Task #%s automatically aligned to Goal #%s (sim=%.2f)", task_id, best_goal_id, self._last_sim)
        return best_goal_id

    @dbcall
    def update_progress(self, goal_id: int) -> float:
        """Recompute progress with THE shared rule (`automation.goals.goal_progress`): milestones when the goal has any, else
        linked tasks. A goal with open milestones is never marked completed because its linked tasks are all done."""
        g = self.st.conn.execute("SELECT progress, status FROM goal WHERE id = ?", (goal_id,)).fetchone()
        if g is None:
            return 0.0
        p = goal_progress(self.st.conn, goal_id, g["progress"])
        if p["source"] == "none":
            return 0.0
        progress = p["progress"]
        was = g["status"]
        new_status = "completed" if p["complete"] else ("active" if was == "completed" else was)

        now = _now_iso()
        with self.st.conn:
            self.st.conn.execute(
                """UPDATE goal SET progress = ?, status = ?, updated_at = ?
                   WHERE id = ?""",
                (progress, new_status, now, goal_id)
            )

        # If it just completed, notify cortex
        if new_status == "completed" and was != "completed" and self.cortex:
            g = self.st.conn.execute("SELECT title, description FROM goal WHERE id = ?", (goal_id,)).fetchone()
            if g:
                title = g["title"]
                self.cortex.remember_episodic(
                    f"goal:{goal_id}",
                    f"Goal '{title}' completed successfully.",
                    g["description"]
                )
                self.cortex.remember_semantic(
                    subject=title,
                    predicate="status",
                    obj="completed",
                    exclusive=True
                )

        return progress

    @dbcall
    def list_goals(self, status: str | None = None) -> list[dict]:
        """List tracked goals."""
        q = "SELECT * FROM goal WHERE 1=1"
        args: list[Any] = []
        if status:
            q += " AND status = ?"
            args.append(status)
        q += " ORDER BY id DESC"
        rows = self.st.conn.execute(q, args).fetchall()
        return [dict(r) for r in rows]

    @dbcall
    def goal_summary(self, goal_id: int) -> dict:
        """Get full status of a goal and all linked tasks."""
        g = self.st.conn.execute("SELECT * FROM goal WHERE id = ?", (goal_id,)).fetchone()
        if not g:
            return {}

        tasks = self.st.conn.execute(
            """SELECT CAST(gl.ref AS INTEGER) AS task_id, t.status, t.message, t.result
               FROM goal_link gl
               LEFT JOIN task t ON t.id = CAST(gl.ref AS INTEGER)
               WHERE gl.goal_id = ? AND gl.kind = 'task'
               ORDER BY task_id ASC""",
            (goal_id,)
        ).fetchall()

        out = dict(g)
        out["tasks"] = [dict(t) for t in tasks]
        return out
