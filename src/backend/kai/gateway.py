"""Task Gateway: normalise message -> Task; allow-list enforced; unknown senders dropped + logged."""
import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, field_validator

from . import aio
from .chat_api import make_chat_api
from .errors import install_handlers
from .output_api import make_output_api
from .runtime import lifespan
from .store import Store


class Incoming(BaseModel):
    channel: str
    sender: str
    message: str

    @field_validator("message")
    @classmethod
    def _nonempty(cls, v):
        if not v.strip():
            raise ValueError("empty message")
        return v


def _append(path: Path, line: str) -> None:
    with open(path, "a", encoding="utf-8") as f:
        f.write(line)


def create_app(store: Store, allowed: set[str], dropped_log: Path, skills=None, approvals=None,
               settings=None, chat=None, models=None, obs=None, extra=()) -> FastAPI:
    app = FastAPI(title="Kai Gateway", lifespan=lifespan)
    app.state.shutdown_hooks, app.state.startup_hooks = [], []
    install_handlers(app)
    for router in extra:
        app.include_router(router)
    if obs is not None:
        app.include_router(obs)
    if skills is not None and approvals is not None:
        if chat is not None:
            app.include_router(make_chat_api(store, chat))
        app.include_router(make_output_api(store, approvals))
        if models is not None:
            app.include_router(models)

    @app.get("/", include_in_schema=False)
    async def root():
        return RedirectResponse("/app/today", status_code=307)

    @app.post("/tasks", status_code=202)
    async def submit(inc: Incoming):
        key = f"{inc.channel}:{inc.sender}"
        if key not in allowed:
            await aio.run_blocking(_append, dropped_log, f"{datetime.datetime.now().isoformat()} dropped {key}" + chr(10))
            raise HTTPException(403, "sender not allowed")
        return {"id": await store.a.create_task(inc.channel, inc.sender, inc.message)}

    @app.get("/tasks")
    async def list_tasks(channel: str | None = None, status: str | None = None):
        q, args = "select * from task where 1=1", []
        for col, val in (("channel", channel), ("status", status)):
            if val:
                q += f" and {col}=?"
                args.append(val)
        return await store.atx(lambda c: [dict(r) for r in c.execute(q + " order by id desc", args)])

    @app.get("/tasks/{tid}")
    async def get_task(tid: int):
        t = await store.a.get_task(tid)
        if not t:
            raise HTTPException(404)
        return t

    @app.get("/tasks/{tid}/trace")
    async def trace(tid: int):
        return await store.a.get_trace(tid)

    return app
