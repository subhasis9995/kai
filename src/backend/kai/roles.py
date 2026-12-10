"""Role sub-agents (DB-R3): researcher / coder / reviewer are `Cognition` instances over a SCOPED registry and a scoped
executor - the offered tools are the role's, and a call to anything else is refused before it reaches the real executor
(offering fewer tools is not enough: the executor would still run any registered name). Same policy engine, same audit;
each role run is a durable run (kind "role", origin "role:<name>")."""
from fastapi import APIRouter
from pydantic import BaseModel

from .cognition import Cognition
from .errors import Validation
from .executor import ExecResult
from .tools_registry import Risk, ToolRegistry

ROLES = {
    # PCH-02: real registry names (dual_search / fetch_web_page / *_workspace_file / sandbox_run were never registered)
    "researcher": {"tools": {"web_search", "read_page", "recall_memory", "search_docs"}, "max_risk": Risk.READ,
                   "brief": "Find and verify facts. You can read and search; you cannot change anything."},
    "coder": {"tools": {"delegate", "delegate_status", "delegate_continue", "computer_read", "computer_write", "computer_list",
                        "computer_run", "recall_memory"}, "max_risk": None,
              "brief": "Write and run code in the workspace; every write still goes through the usual approvals."},
    "reviewer": {"tools": {"recall_memory", "search_docs", "computer_read", "computer_list", "delegate_status"}, "max_risk": Risk.READ,
                 "brief": "Check someone else's work against the goal; read-only."},
}


def role_registry(registry: ToolRegistry, role: str) -> ToolRegistry:
    if role not in ROLES:
        raise Validation(f"Unknown role: {role}.", "Choose researcher, coder or reviewer.")
    scoped = ToolRegistry()
    for t in registry.list():
        if t.name in ROLES[role]["tools"]:
            scoped.register(t, replace=True)
    return scoped


class ScopedExecutor:
    """Refuses any tool outside `allowed`; everything else goes to the real executor unchanged."""

    def __init__(self, inner, allowed, role):
        self._inner, self._allowed, self._role = inner, set(allowed), role

    async def execute(self, name, args, ctx=None, tracker=None):
        if name not in self._allowed:
            return ExecResult("denied", reason=f"The tool '{name}' is not available to the {self._role}.", error_code="POLICY_DENIED")
        return await self._inner.execute(name, args, ctx, tracker)

    def __getattr__(self, item):
        return getattr(self._inner, item)


def scoped_cognition(base, registry: ToolRegistry, role: str):
    scoped = role_registry(registry, role)
    return Cognition(scoped, ScopedExecutor(base.executor, {t.name for t in scoped.list()}, role), base.llm, profile=base.profile,
                     cortex=base.cortex, memory=base.memory, goals=base.goals, threads=base.threads, critic=base.critic, brain=base.brain,
                     outcomes=base.outcomes, max_steps=base.max_steps, loop_kind=base.loop_kind, loop_prompt=base.loop_prompt,
                     model_factory=base._model_factory)


class RoleRuns:
    KIND = "role"

    def __init__(self, runs, cognition, registry):
        self.runs, self.base, self.registry = runs, cognition, registry

    def _begin(self, role: str, goal: str):
        if role not in ROLES:
            raise Validation(f"Unknown role: {role}.", "Choose researcher, coder or reviewer.")
        return scoped_cognition(self.base, self.registry, role), self.runs.create(self.KIND, goal, origin=f"role:{role}")

    async def _exec(self, cog, rid: str, role: str, goal: str) -> dict:
        hist = [f"user: You are the {role}. {ROLES[role]['brief']}"]
        try:
            res = await cog.run(goal, history=hist, max_risk=ROLES[role]["max_risk"])
            self.runs.update(rid, status=res.status, final=res.final, history=res.history)
            return {"run_id": rid, "role": role, "status": res.status, "final": res.final}
        except Exception:  # noqa: BLE001 - a run must always end in a recorded state
            self.runs.update(rid, status="error", final="The role run failed unexpectedly.")
            return {"run_id": rid, "role": role, "status": "error", "final": "The role run failed unexpectedly."}

    async def run(self, role: str, goal: str) -> dict:
        cog, rid = self._begin(role, goal)
        return await self._exec(cog, rid, role, goal)

    def start(self, role: str, goal: str) -> dict:
        """Background variant for the API: returns the run id at once."""
        cog, rid = self._begin(role, goal)
        self.runs.spawn_task(rid, self._exec(cog, rid, role, goal), name=f"role-{rid}")
        return {"run_id": rid, "role": role, "status": "running"}


class RoleIn(BaseModel):
    goal: str


def make_roles_api(rr: RoleRuns, audit) -> APIRouter:
    r = APIRouter()

    @r.post("/api/roles/{role}/run", status_code=202)
    async def run_role(role: str, b: RoleIn):
        out = rr.start(role, b.goal)
        audit.record("user", "role.run", out["run_id"], meta={"role": role})
        return out

    return r
