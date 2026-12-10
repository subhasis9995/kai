"""PSK-20: the registry tools of Skill Studio, so an agent loop (and any caller of the ToolRegistry) uses the same flow as chat.

There is NO approve tool: a model can draft, change, trial, delete and restore, but going live is the user's word (`/skill approve`,
the preview card or the REST call), checked against the hash-bound verification. Delete is DESTRUCTIVE so the executor's policy reviews it."""
from pydantic import BaseModel, Field

from ..tools_registry import Risk, Tool
from .chat import SkillChat


class RequestArgs(BaseModel):
    request: str = Field(min_length=3, max_length=2000, description="What the skill should do, in plain words")


class ChangeArgs(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    change: str = Field(min_length=3, max_length=2000, description="What to change in the skill")


class NameArgs(BaseModel):
    name: str = Field(min_length=1, max_length=40)


class RunArgs(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    request: str = Field(default="", max_length=2000, description="A sample request to try the skill on (a dry run: nothing is sent or changed)")


class NoArgs(BaseModel):
    pass


def register_skill_tools(reg, chat: SkillChat) -> list[str]:
    studio = chat.studio

    async def skill_create(request):
        text, meta = await chat.create(request)
        return {"reply": text, **meta}

    async def skill_update(name, change):
        text, meta = await chat.change(name, change)
        return {"reply": text, **meta}

    async def skill_delete(name):
        o = await studio.delete(name, builtin_ok=False)
        return {"reply": o.message, "kind": o.kind}

    async def skill_restore(name):
        o = await studio.restore(name)
        return {"reply": o.message, "kind": o.kind}

    async def skill_run(name, request=""):
        o = await studio.try_run(name, request or name)
        text, _ = chat._tried(o)
        return {"reply": text, "passed": o.passed}

    async def skill_list():
        text, _ = chat._list()
        return {"reply": text}

    tools = [
        Tool("skill_create", "Draft a new skill from a plain request with Claude (checked, trial-run in a dry run, NOT live until the user approves it).",
             RequestArgs, Risk.WRITE_LOCAL, skill_create, preview_fn=lambda a: f"Draft a skill: {str(a.get('request'))[:80]}"),
        Tool("skill_update", "Propose a change to a skill, staged beside the live version until the user approves it.",
             ChangeArgs, Risk.WRITE_LOCAL, skill_update, preview_fn=lambda a: f"Change skill {a.get('name')}: {str(a.get('change'))[:80]}"),
        Tool("skill_delete", "Delete a skill (it goes to the trash for 30 days).", NameArgs, Risk.DESTRUCTIVE, skill_delete,
             preview_fn=lambda a: f"Delete the skill {a.get('name')}"),
        Tool("skill_restore", "Bring a deleted skill back from the trash.", NameArgs, Risk.WRITE_LOCAL, skill_restore),
        Tool("skill_run", "Try a skill on a sample request as a dry run (nothing is sent or changed) and report what it would do.",
             RunArgs, Risk.WRITE_LOCAL, skill_run),
        Tool("skill_list", "List the skills with status, version and uses.", NoArgs, Risk.READ, skill_list, idempotent=True),
    ]
    names = []
    for t in tools:
        registered = reg.register(t, replace=True)
        if registered is not None:
            names.append(registered.name)
    return names
