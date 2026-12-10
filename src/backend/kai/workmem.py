"""Working memory (DB-M5): a per-run scratchpad. The goal, open questions, decisions and entities seen so far are shown
to the model at every step (never stored in the run history) and vanish with the run. Only an explicit `promote`
writes anything durable: one episodic cortex row, and never from here - the loop turns it into the registered WRITE_LOCAL
tool `memory_promote` and runs it through the Executor (policy, taint, sensitive filter, audit; AG-7)."""
KINDS = ("decision", "question", "entity")
CAP = 12
TEXT_CAP = 200
SCHEMA = {"name": "scratch_note",
          "risk": "READ",
          "description": "Jot a short note on your run scratchpad (kind: decision | question | entity), shown to you at every "
                         "step of this run only. kind 'promote' saves the decisions as a lasting memory.",
          "parameters": {"type": "object", "properties": {"kind": {"type": "string", "enum": [*KINDS, "promote"]},
                                                          "text": {"type": "string"}}, "required": ["kind"]}}


class WorkingMemory:
    def __init__(self, goal, cortex=None):
        self.goal, self.cortex = goal, cortex   # `cortex` is unused since AG-7 (kept so old callers still construct it)
        self.items: dict[str, list[str]] = {k: [] for k in KINDS}

    def note(self, kind, text) -> str:
        text = (text or "").strip()[:TEXT_CAP]
        if kind == "promote":   # the loop routes this to `memory_promote`; reaching here means no loop did
            return "Promotion runs through the memory_promote tool."
        if kind not in KINDS or not text:
            return "Note ignored: need kind (decision/question/entity) and text."
        lst = self.items[kind]
        if text in lst:
            lst.remove(text)
        lst.append(text)
        del lst[:-CAP]
        return "Noted."

    def render(self) -> str:
        if not any(self.items.values()):
            return ""
        rows = [f"SCRATCHPAD (this run only) - goal: {self.goal[:200]}"]
        for k in KINDS:
            rows += [f"- {k}: {t}" for t in self.items[k]]
        return "\n".join(rows)

    def promote_args(self) -> dict | None:
        """Explicit only: the `memory_promote` arguments for this run's decisions, or None when there are none."""
        if not self.items["decision"]:
            return None
        return {"title": "run:" + self.goal[:60], "text": "; ".join(self.items["decision"])[:1000]}

    def clear(self):
        self.items = {k: [] for k in KINDS}
