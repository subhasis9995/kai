"""Observability API: usage meter, budgets, audit viewer (read-only), health (A-U4, A-X3, A-X6)."""
from fastapi import APIRouter
from pydantic import BaseModel

from .api_util import A
from .errors import Validation
from .xcall import xcall


class BudgetBody(BaseModel):
    daily: int | None = None
    monthly: int | None = None


def make_obs_api(store, ledger, audit, budgets, gateway, extra_health=None) -> APIRouter:
    r = APIRouter()

    @r.get("/api/usage")
    async def usage(days: int = 30):
        return {"summary": await A(ledger).summary(), "budget": await A(budgets).status(),
                "by_day": await A(ledger).by_day(days), "by_feature": await A(ledger).by_feature(days)}

    @r.get("/api/usage/refs")
    async def usage_refs(refs: str = ""):
        """Local vs Claude tokens per job id (comma separated): research, study, blog, stock, task ids."""
        return {"usage": await A(ledger).by_ref([x for x in refs.split(",") if x][:100])}

    @r.get("/api/usage/meter")
    async def meter():
        return await A(budgets).status()

    @r.put("/api/usage/budget")
    async def set_budget(b: BudgetBody):
        try:
            await A(budgets).set(daily=b.daily, monthly=b.monthly)
        except ValueError as e:
            raise Validation(str(e), hint="Caps are token counts; 0 means unlimited.") from e
        await A(audit).record("user", "budget.set", "external_tokens", meta={"daily": b.daily or 0, "monthly": b.monthly or 0})
        return await A(budgets).status()

    @r.get("/api/audit")
    async def audit_events(action: str | None = None, outcome: str | None = None, actor: str | None = None, limit: int = 200):
        return {"events": await A(audit).query(action=action, outcome=outcome, actor=actor, limit=min(limit, 1000))}

    @r.get("/api/health")
    async def health():
        errs = await A(audit).query(outcome="fail", limit=20)
        h = {"status": "ok", "breakers": await A(gateway).health(), "budget": (await A(budgets).status())["level"],
             "recent_errors": [{"ts": e["ts"], "action": e["action"], "code": e["error_code"], "cid": e["cid"]}
                               for e in errs]}
        if any(b["state"] == "open" for b in h["breakers"].values()):
            h["status"] = "degraded"
        if extra_health:
            h.update(await xcall(extra_health))
        return h

    return r
