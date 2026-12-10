"""API for reviews, receipts, permissions, autonomy and the kill switch (A-T4..T9)."""
import inspect
import logging

from fastapi import APIRouter
from pydantic import BaseModel

from .api_util import A
from .errors import NotFound, Validation
from .policy import AUTONOMY

log = logging.getLogger("kai.hands_api")


async def _maybe_await(v):
    return await v if inspect.isawaitable(v) else v


def _resolved_kw(fn, res) -> dict:
    """PRF-50: a hook that takes `resolved=` gets this decision's `ExecResult`, so the run waiting on the review continues from
    it (`AgentRunner.resume(resolved=...)`) instead of resolving the review a second time. Older one-argument hooks get nothing."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return {}
    takes = "resolved" in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
    return {"resolved": res} if takes else {}


class Decide(BaseModel):
    approve: bool
    version: int | None = None
    allow_domain: bool = False   # also grant `interact` on the review's domain (PB-05); ignored unless eligible


class EditBody(BaseModel):
    args: dict


class GrantBody(BaseModel):
    domain: str
    kind: str


class AutonomyBody(BaseModel):
    level: str


class PauseBody(BaseModel):
    reason: str = "user"


class DesktopAppBody(BaseModel):
    app: str


def make_hands_api(h, st, audit, on_approved=None, desktop=None, desktop_grants=None, on_decided=None, on_failed=None) -> APIRouter:
    """`on_approved(review_id)`, if given, is called (best-effort) after an approve that actually executed -
    e.g. `Routines.resume_if_pending`, so a routine waiting on this exact review continues automatically.

    `desktop`/`desktop_grants` (PC-34, C-D4), when given, add the desktop-app permissions list and the
    "controlling" overlay endpoint the React overlay banner polls; without them (no UIA backend wired)
    those routes report an empty/unavailable state rather than 500ing.

    `on_decided(review_id, approve)`, if given, is called (best-effort) after EVERY accepted decision, approve or reject -
    e.g. to resume the browser run that was waiting on that review in the same request (PB-09)."""
    r = APIRouter()
    rv, ex, rc, gr, ks = A(h.reviews), A(h.executor), A(h.receipts), A(h.grants), A(h.killswitch)

    def offer(row: dict) -> dict:
        """`allow_domain_offer`: approving this review could also remember the site (a plain first-interaction review)."""
        row["allow_domain_offer"] = bool(row.get("domain")) and row["status"] == "pending" \
            and row["risk"] in ("READ", "WRITE_LOCAL") and str(row.get("reason", "")).startswith("first 'interact' use of")
        return row

    @r.get("/api/reviews")
    async def reviews(status: str | None = None):
        rows = await rv.pending() if status in (None, "pending") else await rv.list()
        return {"reviews": [offer(x) for x in (rows if status in (None, "pending") else [x for x in rows if x["status"] == status])]}

    @r.get("/api/reviews/{rid}")
    async def review(rid: str):
        return offer(await rv.get(rid))

    @r.post("/api/reviews/{rid}/decide")
    async def decide(rid: str, b: Decide):
        res = await ex.resolve(rid, b.approve, version=b.version, allow_domain=b.allow_domain and b.approve)
        if on_decided is not None:
            try:
                await _maybe_await(on_decided(rid, b.approve, **_resolved_kw(on_decided, res)))
            except Exception:  # noqa: BLE001 - best effort: resuming a waiting run must never break the decision response
                log.warning("on_decided callback failed for review %s", rid, exc_info=True)
        if b.approve and res.status == "ok" and on_approved is not None:
            try:
                await _maybe_await(on_approved(rid, **_resolved_kw(on_approved, res)))
            except Exception:  # noqa: BLE001 - best effort: a routine-resume failure must never break this response
                log.warning("on_approved callback failed for review %s", rid, exc_info=True)
        if b.approve and res.status != "ok" and on_failed is not None:   # approved, then the action itself failed
            try:
                await _maybe_await(on_failed(rid, res.reason, **_resolved_kw(on_failed, res)))
            except Exception:  # noqa: BLE001 - best effort: telling a waiting run why it failed must never break the response
                log.warning("on_failed callback failed for review %s", rid, exc_info=True)
        return {"status": res.status, "reason": res.reason, "error_code": res.error_code,
                "receipt_id": res.receipt_id, "granted_domain": res.granted_domain, "review": offer(await rv.get(rid))}

    @r.put("/api/reviews/{rid}")
    async def edit(rid: str, b: EditBody):
        await A(h.registry).validate((await rv.get(rid))["tool"], b.args)
        return await rv.edit(rid, b.args)

    @r.get("/api/receipts")
    async def receipts(limit: int = 100, task_id: int | None = None):
        return {"receipts": await rc.list(min(limit, 500), task_id)}

    @r.post("/api/receipts/{rid}/undo")
    async def undo(rid: str):
        await ex.undo(rid)
        return {"undone": True}

    @r.get("/api/permissions")
    async def permissions():
        out = {"grants": await gr.list(), "autonomy": await A(h).autonomy(), "levels": list(AUTONOMY),
               "paused": h.killswitch.paused, "vault": await A(h.vault).names(),
               "desktop_apps": (await A(desktop_grants).list()) if desktop_grants is not None else []}
        return out

    @r.post("/api/permissions/desktop-apps")
    async def add_desktop_app(b: DesktopAppBody):
        if desktop_grants is None:
            raise NotFound("desktop control is not available", "No UI Automation backend is installed")
        await A(desktop_grants).allow(b.app)
        return {"desktop_apps": await A(desktop_grants).list()}

    @r.delete("/api/permissions/desktop-apps")
    async def revoke_desktop_app(app: str):
        if desktop_grants is None:
            raise NotFound("desktop control is not available", "No UI Automation backend is installed")
        return {"removed": await A(desktop_grants).revoke(app)}

    @r.get("/api/desktop/overlay")
    async def desktop_overlay():
        """Polled by the React "Kai is controlling &lt;app&gt;" banner (C-D4)."""
        if desktop is None:
            return {"controlling": False, "target": None, "granted_apps": [], "paused": h.killswitch.paused}
        return await A(desktop).overlay_status()

    @r.post("/api/permissions/grants")
    async def grant(b: GrantBody):
        await gr.allow(b.domain, b.kind)
        return {"grants": await gr.list()}

    @r.delete("/api/permissions/grants")
    async def revoke(domain: str, kind: str | None = None):
        return {"removed": await gr.revoke(domain, kind)}

    @r.put("/api/permissions/autonomy")
    async def set_autonomy(b: AutonomyBody):
        if b.level not in AUTONOMY:
            raise Validation("bad autonomy level", f"one of {list(AUTONOMY)}")
        await st.a.set_setting("agent.autonomy", b.level)
        await A(audit).record("user", "autonomy.set", b.level)
        return {"autonomy": b.level}

    @r.get("/api/agent/state")
    async def state():
        return {"paused": h.killswitch.paused, "reason": h.killswitch.reason,
                "pending_reviews": len(await rv.pending()), "tools": len(await A(h.registry).list())}

    @r.post("/api/agent/pause")
    async def pause(b: PauseBody | None = None):
        await ks.pause((b.reason if b else "user")[:60])
        return await state()

    @r.post("/api/agent/resume")
    async def resume():
        await ks.resume()
        return await state()

    @r.get("/api/tools")
    async def tools():
        return {"tools": [{"name": t.name, "risk": t.risk.name, "description": t.description[:200],
                           "untrusted_output": t.untrusted_output} for t in await A(h.registry).list()]}

    return r
