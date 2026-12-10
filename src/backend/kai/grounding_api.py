"""Grounding configuration API (Phase 1 / P30-04).

Allows configuring Google Search Grounding API key and toggling
dual-stream search providers.
"""
from fastapi import APIRouter
from pydantic import BaseModel

from .api_util import A
from .grounding_dual import DualStreamGrounding


class GroundingConfigBody(BaseModel):
    google_api_key: str | None = None
    google_enabled: bool | None = None
    duckduckgo_enabled: bool | None = None


def make_grounding_api(store, dual_grounding: DualStreamGrounding, audit) -> APIRouter:
    r = APIRouter()

    @r.get("/api/grounding/config")
    async def get_config():
        key = await store.a.get_setting("grounding.google_api_key") or dual_grounding.google.api_key
        has_key = bool(key and str(key).strip())
        return {
            "has_api_key": has_key,
            "google_available": has_key,
            "google_enabled": await store.a.get_setting("grounding.google_enabled", True),
            "duckduckgo_enabled": await store.a.get_setting("grounding.duckduckgo_enabled", True),
            "model": dual_grounding.google.model,
        }

    @r.put("/api/grounding/config")
    async def update_config(b: GroundingConfigBody):
        if b.google_api_key is not None:
            clean_key = b.google_api_key.strip()
            await store.a.set_setting("grounding.google_api_key", clean_key)
            dual_grounding.google.api_key = clean_key or None

        if b.google_enabled is not None:
            await store.a.set_setting("grounding.google_enabled", b.google_enabled)

        if b.duckduckgo_enabled is not None:
            await store.a.set_setting("grounding.duckduckgo_enabled", b.duckduckgo_enabled)

        await A(audit).record("user", "grounding.update", "grounding", meta={
            "has_key": bool(dual_grounding.google.api_key),
            "google_enabled": b.google_enabled,
            "duckduckgo_enabled": b.duckduckgo_enabled,
        })

        return await get_config()

    return r
