"""Profile API + Settings -> Profile page (A-P1)."""
import dataclasses

from fastapi import APIRouter

from .api_util import A
from .profile import LANGS, TONES, ProfileStore

TIMEZONES = ["Asia/Kolkata", "Asia/Dhaka", "Asia/Dubai", "Asia/Singapore", "Europe/London", "America/New_York",
             "America/Los_Angeles", "UTC"]

def make_profile_api(profiles: ProfileStore, audit) -> APIRouter:
    r = APIRouter()

    @r.get("/api/profile")
    async def get():
        return dataclasses.asdict(await A(profiles).get())

    @r.put("/api/profile")
    async def put(body: dict):
        p = await A(profiles).update(body)  # Validation -> typed 400
        await A(audit).record("user", "profile.update", "profile", meta={"fields": len(body)})
        return dataclasses.asdict(p)

    @r.get("/api/profile/options")
    async def options():
        return {"languages": LANGS, "tones": sorted(TONES), "timezones": TIMEZONES}

    return r
