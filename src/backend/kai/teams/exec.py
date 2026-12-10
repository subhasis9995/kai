"""PTM-23/26: the production way to run one team member: an `AgentLoop` with the member's strict scope and its OWN fresh `Ctx`.

Every model call is the gateway's (`llm.ask`), ledgered with `ref = "<run_id>:<role_id>"` (plus `:<skill>` for a join of one skill), so
`ledger_cost` can read a member's real spend back from the usage table. Tools only run through the Executor (scope enforced there)."""
from __future__ import annotations

from ..agent_loop import AgentLoop, LLMActionModel
from ..llm import aw
from ..policy import Ctx
from .runner import MemberJob, MemberResult

TIER = {"L": "local", "H1": "claude", "H2": "gemini"}


def ledger_cost(store, ref_prefix: str) -> float:
    """Sum of `usage.cost_usd` for calls whose ref is `ref_prefix` or starts with `ref_prefix:`."""
    try:
        r = store.conn.execute("select coalesce(sum(cost_usd),0) c from usage where ref=? or ref like ?", (ref_prefix, ref_prefix + ":%")).fetchone()
        return float(r["c"])
    except Exception:  # noqa: BLE001 - no usage table in a bare test store: cost is simply unknown (0)
        return 0.0


class AgentLoopExec:
    def __init__(self, llm, executor, registry, store=None, *, feature: str = "team"):
        self.llm, self.executor, self.registry, self.store, self.feature = llm, executor, registry, store, feature

    def _ask(self, tier: str, ref: str):
        async def ask(kind, prompt):
            reply = await aw(self.llm.ask(kind, prompt, tier=tier, ref=ref, feature=self.feature))
            return reply.text
        return ask

    async def __call__(self, job: MemberJob) -> MemberResult:
        ref = f"{job.run_id}:{job.role.role_id}"
        model = LLMActionModel(self._ask(TIER.get(job.role.tier, "claude"), ref), kind="agent_step", prompt="agent_step")
        ctx = Ctx(scope=job.scope, user_text=job.goal)        # fresh per member: AgentLoop only sets ctx.scope when it is empty
        loop = AgentLoop(model, self.executor, self.registry, max_steps=job.max_steps, scope=job.scope)
        res = await loop.run(job.goal, ctx=ctx, tools_filter=sorted(job.scope.allowed_tools), pinned=job.pinned)
        cost = ledger_cost(self.store, ref) if self.store is not None else 0.0
        ok = res.status == "done"
        return MemberResult(ok, res.final if ok else "", cost, res.steps, res.status == "stalled", "" if ok else (res.reason or res.final or res.status)[:200])
