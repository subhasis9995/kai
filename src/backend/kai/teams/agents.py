"""PTM-31: the saved-agent library. Same folder layout, staging, trash, history and `record_use` as skills (`SkillLibrary`), with
`AGENT.md` as the file. Front matter: title, description, tools, skills, tier, risk_ceiling, deliverable, examples, negative_phrases;
the body is the persona."""
from __future__ import annotations

from pathlib import Path

from ..paths import agents_dir
from ..skills import SkillLibrary


class AgentLibrary(SkillLibrary):
    FILE = "AGENT.md"
    NOUN = "agent"

    @staticmethod
    def _items_dir(root) -> Path:
        return agents_dir(root)

    # a saved agent has no sandboxed python and no lessons file of its own
    def test_run(self, name: str, computer=None, browser=None) -> dict:
        self._dir(name)
        return {"ok": True, "output": f"agent '{name}' parsed"}
