"""PTM-74: the REST face of teams and Agent Studio (SPEC-teams TM-S3). Approving a plan or an agent is a call only a person's UI makes; the
agent approval is the same hash-bound check as in chat, there is no way around it and no tool that calls it."""
from fastapi import APIRouter
from pydantic import BaseModel

from ..api_util import A
from ..errors import NotFound, ProviderDown, Validation
from ..skills import SkillError
from . import agent_view, garden, overview
from .agent_chat import AgentChat
from .service import TeamService
from .agent_studio import AgentDraftError
from .spec import SpecError


class TaskBody(BaseModel):
    task: str
    chat_id: str = ""
    force: bool = True


class AuthorBody(BaseModel):
    request: str
    force: bool = False


class FormBody(BaseModel):
    form: dict


class SuggestBody(BaseModel):
    request: str
    form: dict | None = None


class TryBody(BaseModel):
    form: dict
    sample: str = ""


class TrialBody(BaseModel):
    request: str = ""


def make_teams_api(teams: TeamService, agentchat: AgentChat | None = None) -> APIRouter:
    r = APIRouter()

    # ---------------------------------------------------------------- runs
    @r.get("/api/teams/runs")
    async def runs(chat_id: str = "", limit: int = 30):
        out = [{"id": run["run_id"], "status": run["status"], "task": run["task_text"], "chat_id": run["chat_id"], "cost_usd": run["cost_usd"],
                "shape": run["team"].shape, "source": run["team"].source, "created_at": run["created_at"], "ended_at": run.get("ended_at")}
               for run in teams.store.list_runs(chat_id, min(max(limit, 1), 100))]
        return {"runs": out}

    @r.get("/api/teams/runs/{run_id}")
    async def run_detail(run_id: str):
        row = teams.row(run_id)
        if row is None:
            raise NotFound("No such team run.")
        row["offers"] = [{"kind": o.kind, "text": o.text, "command": o.command} for o in teams.offers(run_id)]
        return row

    @r.post("/api/teams/runs")
    async def start(b: TaskBody):
        if not b.task.strip():
            raise Validation("Say what the team should do.")
        s = await teams.start(b.task.strip(), b.chat_id, forced=True if b.force else None)
        return {"kind": s.kind, "message": s.message, "run_id": s.run_id, "approval": bool(s.plan and s.plan.approval) if s.kind == "awaiting_plan" else False}

    @r.post("/api/teams/runs/{run_id}/approve-plan")
    async def approve_plan(run_id: str):
        s = await teams.approve(run_id)
        if s.kind != "started":
            raise Validation(s.message or "That plan cannot be started.")
        return {"run_id": run_id, "status": "running"}

    @r.post("/api/teams/runs/{run_id}/cancel")
    async def cancel(run_id: str):
        if teams.store.get_run(run_id) is None:
            raise NotFound("No such team run.")
        if not await teams.cancel(run_id):
            raise Validation("That team run is not running.")
        return {"run_id": run_id, "status": "cancelled"}

    @r.get("/api/garden")
    async def garden_read():
        return await A(garden).build(teams.skills_lib, teams.planner.pbs)

    @r.get("/api/garden/pending")
    async def garden_pending(kind: str, name: str):
        if kind not in ("agent", "skill"):
            raise Validation("kind must be agent or skill.")
        return {"text": await A(garden).pending(teams.skills_lib, teams.planner.pbs, kind, name)}

    @r.get("/api/garden/runs")
    async def garden_runs(kind: str = "", name: str = "", limit: int = 30):
        if kind not in ("", "agent", "skill"):
            raise Validation("kind must be agent or skill.")
        return {"runs": garden.runs(teams.store.st, teams.store, kind, name.strip(), min(max(limit, 1), 100))}

    @r.get("/api/agent-pipelines")
    async def agent_pipelines():
        return await A(overview).pipelines(teams.planner.pbs)

    @r.post("/api/agents/{name}/run")
    async def run_alone(name: str, b: TaskBody):
        if not b.task.strip():
            raise Validation("Say what the agent should do.")
        s = await teams.start_solo(name, b.task.strip(), b.chat_id)
        if s.kind == "refused":
            raise Validation(s.message)
        return {"kind": s.kind, "message": s.message, "run_id": s.run_id}

    if agentchat is None:
        return r
    studio, lib = agentchat.studio, agentchat.lib

    async def known(name: str):
        try:
            return await A(lib)._meta(name)
        except (SkillError, FileNotFoundError) as e:
            raise NotFound(f"No agent called {name}.") from e

    # ---------------------------------------------------------------- agents
    @r.get("/api/agents")
    async def agents():
        return {"agents": await A(lib).all_skills()}

    @r.get("/api/agent-trash")
    async def agent_trash():
        return {"trash": await A(lib).list_trash()}

    @r.get("/api/agents/{name}")
    async def agent(name: str):
        meta = await known(name)
        return {"name": name, "text": await A(lib).read_skill(name), **meta}

    @r.get("/api/agent-builder/options")
    async def builder_options():
        return await A(agent_view).options(studio)

    @r.post("/api/agent-builder/preview")
    async def builder_preview(b: FormBody):
        return await A(agent_view).preview(studio, b.form)

    @r.post("/api/agent-builder/suggest")
    async def builder_suggest(b: SuggestBody):
        if not b.request.strip():
            raise Validation("Say what the agent should do or change.")
        try:
            return await agent_view.suggest(studio, b.request, b.form)
        except (AgentDraftError, ProviderDown) as e:
            raise Validation(f"Claude could not draft that right now: {e}") from e

    @r.post("/api/agent-builder/try")
    async def builder_try(b: TryBody):
        try:
            return await agent_view.try_form(studio, b.form, b.sample)
        except (SpecError, ValueError) as e:
            raise Validation(str(e)) from e

    @r.post("/api/agents/compose")
    async def compose(b: FormBody):
        try:
            out = await A(agent_view).compose(studio, b.form)
        except (SpecError, ValueError) as e:
            raise Validation(str(e)) from e
        if out["kind"] == "invalid":
            raise Validation("; ".join(f["message"] for f in out["findings"] if f["level"] == "error") or "That agent cannot be saved.")
        return out

    @r.get("/api/agents/{name}/inspect")
    async def inspect(name: str):
        await known(name)
        return await A(agent_view).inspect(studio, name)

    @r.post("/api/agents/author")
    async def author(b: AuthorBody):
        if not b.request.strip():
            raise Validation("Say what the agent should do.")
        o = await studio.create(b.request.strip(), force=b.force)
        if o.kind == "need":
            return {"kind": "need", "message": o.message, "capability": o.name}
        if o.kind in ("refused", "invalid", "error"):
            raise Validation(o.message or "The agent could not be drafted.")
        text, meta = agentchat._outcome(o)   # noqa: SLF001
        return {"kind": o.kind, "name": o.name, "passed": o.passed, "text": text, **meta}

    @r.post("/api/agents/{name}/revise")
    async def revise(name: str, b: TrialBody):
        await known(name)
        if not b.request.strip():
            raise Validation("Say what to change.")
        o = await studio.revise(name, b.request.strip())
        if o.kind in ("refused", "error"):
            raise Validation(o.message)
        text, meta = agentchat._outcome(o)   # noqa: SLF001
        return {"kind": o.kind, "name": o.name, "passed": o.passed, "text": text, **meta}

    @r.post("/api/agents/{name}/review")
    async def review(name: str):
        await known(name)
        return await A(studio).review_saved(name)

    @r.post("/api/agents/{name}/trial")
    async def trial(name: str, b: TrialBody):
        await known(name)
        o = await studio.try_run(name, b.request.strip() or name)
        return {"name": name, "passed": o.passed, "text": agentchat._tried(o)[0]}   # noqa: SLF001

    @r.post("/api/agents/{name}/approve")
    async def approve(name: str):
        await known(name)
        o = await studio.approve(name)
        if o.kind != "approved":
            raise Validation(o.message)
        return {"name": name, "message": o.message, **(await A(lib)._meta(name))}

    @r.post("/api/agents/{name}/discard")
    async def discard(name: str):
        await known(name)
        o = await studio.discard(name)
        if o.kind != "discarded":
            raise Validation(o.message)
        return {"name": name, "message": o.message}

    @r.delete("/api/agents/{name}")
    async def delete(name: str, builtin: bool = False):
        await known(name)
        o = await studio.delete(name, builtin_ok=builtin)
        if o.kind != "deleted":
            raise Validation(o.message)
        return {"name": name, "message": o.message}

    @r.post("/api/agents/{name}/restore")
    async def restore(name: str):
        o = await studio.restore(name)
        if o.kind != "restored":
            raise Validation(o.message)
        return {"name": name, "message": o.message}

    @r.post("/api/agents/promote")
    async def promote(run_id: str, role_id: str):
        o = await studio.promote(run_id, role_id)
        if o.kind in ("refused", "error", "invalid"):
            raise Validation(o.message or "That agent cannot be saved.")
        text, meta = agentchat._outcome(o)   # noqa: SLF001
        return {"kind": o.kind, "name": o.name, "passed": o.passed, "text": text, **meta}

    return r
