"""Outcome memory (DB-L2): every run leaves one procedural cortex row per tool it used - (tool, condition, action, outcome
+ tier) - so `success_rate(tool, condition)` is queryable and a repeatedly failing combination is surfaced into the next
run's context. `condition` is a coarse key of the goal (its first two significant words), so "book a flight to Delhi" and
"book flight Mumbai" count as the same kind of job."""
import re

from .store import dbcall

_STOP = {"the", "and", "for", "with", "that", "this", "from", "please", "can", "you", "could", "would", "just", "some", "your", "into"}
MIN_SAMPLES = 3
LOW_RATE = 0.4


def condition_key(goal: str) -> str:
    words = [w for w in re.findall(r"[a-z0-9]+", (goal or "").lower()) if len(w) >= 3 and w not in _STOP]
    return " ".join(words[:2]) or "general"


class OutcomeMemory:
    def __init__(self, cortex):
        self.cortex = cortex

    def record(self, tool, condition, outcome, tier="", action="run"):
        outcome = "success" if outcome == "success" else "failure"
        self.cortex.remember_procedural(tool, condition_key(condition), action, f"{outcome} tier={tier or 'unknown'}")

    @dbcall
    def _rows(self, condition, tool=None):
        sql = "select subject, context from cortex_memory where kind='procedural' and predicate=? and deprecated_at is null and (context like 'success%' or context like 'failure%')"
        a = [condition_key(condition)]
        if tool:
            sql += " and subject=?"
            a.append(tool)
        return self.cortex.st.conn.execute(sql, a).fetchall()

    def success_rate(self, tool, condition) -> tuple[float | None, int]:
        rows = self._rows(condition, tool)
        n = len(rows)
        return ((sum(1 for r in rows if str(r["context"]).startswith("success")) / n), n) if n else (None, 0)

    def warnings(self, goal, min_samples=MIN_SAMPLES, low=LOW_RATE) -> list[str]:
        by: dict[str, list[bool]] = {}
        for r in self._rows(goal):
            by.setdefault(r["subject"], []).append(str(r["context"]).startswith("success"))
        return [f"{t} failed {sum(1 for x in v if not x)} of {len(v)} recent runs for '{condition_key(goal)}' jobs - prefer another approach or check first."
                for t, v in sorted(by.items()) if len(v) >= min_samples and sum(v) / len(v) < low]
