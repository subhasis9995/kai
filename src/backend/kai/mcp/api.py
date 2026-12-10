"""FastAPI endpoints for managing MCP client connections and server configurations."""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from .. import aio
from .manager import McpManager


class McpServerCreate(BaseModel):
    id: str
    name: str
    transport: str = "stdio"  # "stdio" | "http" | "sse"
    command: list[str] = []
    url: str | None = None
    headers: dict[str, str] = {}
    default_risk: str = "WRITE_EXTERNAL"
    read_only: bool = False
    enabled: bool = True
    timeout: float = 30.0
    allowed_tools: list[str] | None = None


class McpServerUpdate(BaseModel):
    name: str | None = None
    transport: str | None = None
    command: list[str] | None = None
    url: str | None = None
    headers: dict[str, str] | None = None
    default_risk: str | None = None
    read_only: bool | None = None
    enabled: bool | None = None
    timeout: float | None = None
    allowed_tools: list[str] | None = None


def make_mcp_manager_api(mcp_mgr: McpManager, audit=None) -> APIRouter:
    r = APIRouter(prefix="/api/mcp/servers")

    @r.get("")
    async def list_servers():
        return {"servers": await aio.run_blocking(mcp_mgr.list_servers)}

    @r.get("/{server_id}")
    async def get_server(server_id: str):
        return await aio.run_blocking(mcp_mgr.get_server, server_id)

    @r.post("")
    async def add_server(body: McpServerCreate):
        return await mcp_mgr.add_server(body.model_dump())

    @r.put("/{server_id}")
    async def update_server(server_id: str, body: McpServerUpdate):
        updates = {k: v for k, v in body.model_dump().items() if v is not None}
        return await mcp_mgr.update_server(server_id, updates)

    @r.delete("/{server_id}")
    async def remove_server(server_id: str):
        await mcp_mgr.remove_server(server_id)
        return {"ok": True}

    @r.post("/test")
    async def test_server(body: McpServerCreate):
        return await mcp_mgr.test_server(body.model_dump())

    @r.post("/{server_id}/toggle")
    async def toggle_server(server_id: str):
        server = await aio.run_blocking(mcp_mgr.get_server, server_id)
        new_state = not server.get("enabled", True)
        return await mcp_mgr.update_server(server_id, {"enabled": new_state})

    return r
