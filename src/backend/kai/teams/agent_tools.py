"""PTM-72: the registry tools of Agent Studio (`agent_*`: a prefix no team member may ever hold). There is NO approve tool and no tool that saves
a drafted role: a model can draft, change, delete and restore; going live is a person's word, checked against the hash-bound verification."""
from pydantic import BaseModel, Field

from ..tools_registry import Risk, Tool
from .agent_chat import AgentChat


class RequestArgs(BaseModel):
    request: str = Field(min_length=3, max_length=2000, description="What the agent should do, in plain words")


class ChangeArgs(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    change: str = Field(min_length=3, max_length=2000, description="What to change in the agent")


class NameArgs(BaseModel):
    name: str = Field(min_length=1, max_length=40)


class NoArgs(BaseModel):
    pass


def register_agent_tools(reg, chat: AgentChat) -> list[str]:
    studio = chat.studio

    async def agent_create(request):
        text, meta = await chat.create(request)
        return {"reply": text, **meta}

    async def agent_update(name, change):
        text, meta = await chat.change(name, change)
        return {"reply": text, **meta}

    async def agent_delete(name):
        o = await studio.delete(name, builtin_ok=False)
        return {"reply": o.message, "kind": o.kind}

    async def agent_restore(name):
        o = await studio.restore(name)
        return {"reply": o.message, "kind": o.kind}

    async def agent_list():
        text, _ = chat._list()   # noqa: SLF001
        return {"reply": text}

    tools = [
        Tool("agent_create", "Draft a new reusable agent (a specialist role for team runs) from a plain request with Claude (checked and trial-run in a dry run, NOT live until the user approves it).",
             RequestArgs, Risk.WRITE_LOCAL, agent_create, preview_fn=lambda a: f"Draft an agent: {str(a.get('request'))[:80]}"),
        Tool("agent_update", "Propose a change to a saved agent, staged beside the live version until the user approves it.",
             ChangeArgs, Risk.WRITE_LOCAL, agent_update, preview_fn=lambda a: f"Change agent {a.get('name')}: {str(a.get('change'))[:80]}"),
        Tool("agent_delete", "Delete a saved agent (it goes to the trash for 30 days).", NameArgs, Risk.DESTRUCTIVE, agent_delete,
             preview_fn=lambda a: f"Delete the agent {a.get('name')}"),
        Tool("agent_restore", "Bring a deleted agent back from the trash.", NameArgs, Risk.WRITE_LOCAL, agent_restore),
        Tool("agent_list", "List the saved agents with status, version and uses.", NoArgs, Risk.READ, agent_list, idempotent=True),
    ]
    return [t.name for t in tools if reg.register(t, replace=True) is not None]
