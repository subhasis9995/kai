"""PTM-61: the build phases' personas, read from Kai's own role library (`src/ai/agents/<role>/AGENT.md`, our wording; see
`SOURCE-build-roles.md` there). Nothing here reads a user-level or project-level BMad skill folder for a persona (PTM-62, guarded by a test)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from ..onebrain.catalog import _front
from ..paths import agents_dir, resource_root

ROLE_OF_PHASE = {"brief": "analyst", "prd": "product-manager", "architecture": "architect", "stories": "product-manager", "build": "developer",
                 "review": "reviewer", "tests": "tester", "retro": "retro-facilitator", "fix": "developer", "standards": "developer"}


@lru_cache(maxsize=32)
def _persona(role: str, home: str) -> str:
    p = agents_dir(home) / role / "AGENT.md"
    if not p.is_file():
        return ""
    _, body = _front(p.read_text(encoding="utf-8"))
    return body.replace("The team's task: {task}", "").strip()


def persona_block(phase: str, home: str | Path | None = None) -> str:
    """'You act as ...' text for a build phase, or '' when the phase has no role or the file is missing (the phase prompt works without it)."""
    role = ROLE_OF_PHASE.get(phase, "")
    text = _persona(role, str(home or resource_root())) if role else ""
    return f"Role for this phase ({role}): {text}\n" if text else ""
