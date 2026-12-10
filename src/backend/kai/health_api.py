"""Capability health API (C-T3 / C-U8): what the agent can and cannot really do right now, and why.

Surfaces `ToolRegistry.degraded()` - tools whose registration probe failed (ADR-008 D5) - so Settings
can tell the user "image generation is not configured" instead of the agent silently faking success.
"""
from fastapi import APIRouter


def make_health_api(hands) -> APIRouter:
    r = APIRouter()

    @r.get("/api/health/capabilities")
    async def capabilities():
        registry = getattr(hands, "registry", None)
        return {"degraded": registry.degraded() if registry is not None else {}}

    return r
