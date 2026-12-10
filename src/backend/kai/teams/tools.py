"""PTM-35: registry tools of teams. `team_start` begins a run and returns at once; `team_status` reads one. Both are named `team_*`, a prefix
no team member may ever have (a member can neither start nor read teams). There is no tool that saves an agent or a skill."""
from pydantic import BaseModel, Field

from ..tools_registry import Risk, Tool
from .chat import TeamChat, card_meta, roster_text


class StartArgs(BaseModel):
    task: str = Field(min_length=3, max_length=2000, description="The task to give a team of agents")


class StatusArgs(BaseModel):
    run_id: str = Field(default="", max_length=40, description="A team run id; empty = the latest")


def register_team_tools(reg, chat: TeamChat) -> list[str]:
    async def team_start(task):
        text, meta = await chat.request(task, "", forced=True)
        return {"reply": text, **(meta or {})}

    async def team_status(run_id=""):
        runs = chat.svc.store.list_runs(limit=1)
        rid = run_id or (runs[0]["run_id"] if runs else "")
        row = chat.svc.row(rid) if rid else None
        if row is None:
            return {"reply": "No team run found."}
        return {"reply": f"Team run `{rid}` is {row['status']}.\n{roster_text(row)}", **card_meta(row)}

    tools = [Tool("team_start", "Give a task to a team of agents that work in parallel and are joined into one answer (runs in the background).", StartArgs,
                  Risk.WRITE_LOCAL, team_start, preview_fn=lambda a: f"Start a team: {str(a.get('task'))[:80]}"),
             Tool("team_status", "Show the status of a team run (agents, progress, result).", StatusArgs, Risk.READ, team_status, idempotent=True)]
    return [t.name for t in tools if reg.register(t, replace=True) is not None]
