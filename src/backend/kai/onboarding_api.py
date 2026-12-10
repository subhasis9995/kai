"""First-run onboarding wizard API (PC-38/C-U3): tracks whether `/welcome` has been shown once.

Every wizard STEP (connect Google, pick models per tier, choose autonomy, grant desktop apps, pick
starter routines) reuses its own existing settings endpoint (`/api/google/*`, `/api/models/*`,
`/api/permissions/*`, `/api/routines`) - this router only owns the single `onboarded` flag so the app
knows not to show the wizard again after the user has been through it once (or skipped it). Re-entrant:
Settings can call `POST /api/onboarding/complete` again, or just re-navigate to `/welcome`, at any time."""
from fastapi import APIRouter

from .api_util import A


def make_onboarding_api(store, audit=None) -> APIRouter:
    r = APIRouter()

    @r.get("/api/onboarding/status")
    async def status():
        return {"onboarded": await store.a.get_setting("onboarded") == "1"}

    @r.post("/api/onboarding/complete")
    async def complete():
        await store.a.set_setting("onboarded", "1")
        if audit is not None:
            await A(audit).record("user", "onboarding.complete", "wizard")
        return {"onboarded": True}

    return r
