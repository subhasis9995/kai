"""Composition and folder rules for the build job (PBD-05). Chat commands and tools join this file in PBD-06."""
from __future__ import annotations

import os
import re
from pathlib import Path

from pydantic import BaseModel, Field

from ..errors import PolicyDenied, Validation
from ..tools_registry import Risk, Tool
from ..turnctx import current_session
from ..xcall import xcall
from .runner import ClaudeRunner
from .service import BuildService

ROOTS_KEY = "delegate.roots"        # the same folder allowlist as the Claude Code delegate


def inside_roots(roots: list[str], path: str) -> str:
    """The real path of `path` (it may not exist yet) when it sits inside an allowed root; otherwise PolicyDenied."""
    if not roots:
        raise PolicyDenied("No folders are allowed for building yet", "Add a folder under Settings > Delegate roots")
    real = os.path.realpath(os.path.expanduser(str(path)))
    target = os.path.normcase(real)
    for root in roots:
        base = os.path.normcase(os.path.realpath(os.path.expanduser(str(root))))
        try:
            if os.path.commonpath([target, base]) == base:
                return real
        except ValueError:                      # different drives
            continue
    raise PolicyDenied(f"{path!r} is outside the allowed folders", "Add its folder under Settings > Delegate roots")


def default_workspace(roots: list[str], idea: str) -> str:
    """A new project folder under the first allowed root, named after the idea."""
    if not roots:
        raise PolicyDenied("No folders are allowed for building yet", "Add a folder under Settings > Delegate roots")
    slug = re.sub(r"[^a-z0-9]+", "-", idea.lower()).strip("-")[:40] or "project"
    base = Path(os.path.expanduser(str(roots[0])))
    cand, n = base / slug, 2
    while cand.exists():
        cand = base / f"{slug}-{n}"
        n += 1
    return str(cand)


class BuildArgs(BaseModel):
    idea: str = Field(..., min_length=4, max_length=4000, description="What to build: the product idea in the user's own words")
    workspace: str = Field("", description="Project folder under an allowed root; blank = a new folder named after the idea")


def register_build_tools(registry, service: BuildService, probe=None) -> list[str]:
    """`build_app` behind a probe: no claude, git, uv or npx on this PC means no tool, listed as degraded (ADR-008 D5)."""

    async def build_app(idea: str, workspace: str = ""):
        sid = current_session.get() or ""
        jid = await service.start(idea, workspace or service.default_workspace(idea), session=sid)
        if sid and service.on_start is not None:
            await xcall(service.on_start, service.get(jid))
        return (f"Started building '{idea[:80]}' (job id: {jid}). It stops for your approval at each gate; "
                f"track it on the Build page at /build/{jid}.")

    registry.register(Tool(
        name="build_app",
        description="Builds an application end to end with the BMAD method: brief, PRD, architecture, stories, code, tests; stops for the user's approval at each gate.",
        params=BuildArgs, risk=Risk.WRITE_EXTERNAL, handler=build_app,
    ), replace=True, probe=probe, degraded_reason="The build needs the Claude CLI, git, uv and npx on this PC")
    return ["build_app"]


def build_build(svc) -> BuildService:
    """Composition for `services._COMPONENTS_POST`."""
    st = svc.st
    runner = ClaudeRunner(svc.cfg, st, ledger=getattr(svc, "ledger", None), bus=getattr(svc, "bus", None), budgets=getattr(svc, "budgets", None))

    def roots() -> list[str]:
        return list(st.get_setting(ROOTS_KEY, []) or [])

    def check(path: str) -> str:
        real = inside_roots(roots(), path)
        Path(real).mkdir(parents=True, exist_ok=True)
        return real

    service = BuildService(st, runner, bus=getattr(svc, "bus", None), check_workspace=check, preflight=runner.missing)
    service.runner_obj = runner
    service.roots, service.default_workspace = roots, lambda idea: default_workspace(roots(), idea)
    if getattr(svc, "hands", None) is not None:
        register_build_tools(svc.hands.registry, service, probe=runner.probe)
    return service


__all__ = ["BuildArgs", "Validation", "build_build", "default_workspace", "inside_roots", "register_build_tools"]
