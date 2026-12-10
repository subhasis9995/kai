"""Scoped micro-agent definitions with personas and tool allowlists (RT-06, PRT-08)."""
from __future__ import annotations

from dataclasses import dataclass

from .tools_registry import Risk


class ToolNotAllowedError(ValueError):
    """Raised when an agent attempts to call a tool outside its allowed scope."""


@dataclass(frozen=True)
class AgentScope:
    scope_id: str
    persona_prompt: str = ""
    allowed_tools: frozenset[str] = frozenset()
    risk_ceiling: Risk = Risk.WRITE_LOCAL
    # PTM-12: an empty allowlist normally means "every tool". A strict scope turns an empty allowlist into "no tool", so a role
    # whose tools came out empty can never silently get everything. Default False: every existing caller is unchanged.
    strict: bool = False


def scope_dict(scope: AgentScope | None) -> dict | None:
    """A scope as JSON-safe data, so a paused run's `agent_run.ctx_json` keeps it across a resume (PRF-52)."""
    if scope is None:
        return None
    return {"scope_id": scope.scope_id, "persona_prompt": scope.persona_prompt, "allowed_tools": sorted(scope.allowed_tools),
            "risk_ceiling": scope.risk_ceiling.name, "strict": scope.strict}


def scope_from(data: dict | None) -> AgentScope | None:
    """The inverse of `scope_dict`; None for no (or unreadable) data. An unknown risk name falls back to READ (the safer side)."""
    if not isinstance(data, dict) or not data.get("scope_id"):
        return None
    try:
        ceiling = Risk[str(data.get("risk_ceiling") or "READ")]
    except KeyError:
        ceiling = Risk.READ
    return AgentScope(str(data["scope_id"]), str(data.get("persona_prompt") or ""),
                      frozenset(str(t) for t in data.get("allowed_tools") or ()), ceiling, bool(data.get("strict", False)))
