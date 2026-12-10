"""MCP Server implementation (A-MCP2).

Exposes chosen ToolRegistry tools over loopback JSON-RPC 2.0 with token authentication
to external MCP clients (Claude Code, Claude Desktop, OpenBot, etc.).
Tool executions pass through Executor; actions requiring review create pending Review
records in Kai so they surface in the user review UI.
"""
from __future__ import annotations

import json
import logging
import secrets
from typing import Any

from fastapi import APIRouter, Header, Query, Request
from pydantic import BaseModel

from .. import aio
from ..errors import AuthRequired, PolicyDenied, Validation
from ..executor import Executor
from ..policy import Ctx
from ..tools_registry import ToolRegistry, Untrusted
from ..xcall import xcall

log = logging.getLogger("kai.mcp.server")
MCP_PROTOCOL_VERSION = "2024-11-05"
SETTING_TOKEN = "mcp_server.token"
SETTING_ENABLED = "mcp_server.enabled"
SETTING_EXPOSED_TOOLS = "mcp_server.exposed_tools"
# X-B1: tools an external agent must not get through the "browser" preset. Credential-bearing tools stay inside
# Kai (vault handles, the user's own logged-in browser); `request_user` needs Kai's UI to be answered.
BROWSER_PRESET_EXCLUDED = frozenset({"browser_attach", "browser_fill_secret", "browser_evaluate_js", "browser_cookies_get",
                                     "browser_cookies_set"})


# X-D12: an external Claude Code that calls Kai's `delegate` would start Claude Code from Claude Code (a loop that
# spends money). Hidden unless the user lists them explicitly in exposed_tools.
MCP_DEFAULT_EXCLUDED = frozenset({"delegate", "delegate_continue", "delegate_status", "delegate_cancel"})


def _is_exposed(name: str, exposed: list[str] | None) -> bool:
    return name not in MCP_DEFAULT_EXCLUDED if exposed is None else name in exposed


def browser_preset_names(registry: ToolRegistry) -> list[str]:
    """Registered `browser_*` tools safe to hand to an external MCP client, sorted for a stable setting value."""
    return sorted(t.name for t in registry.list()
                  if t.name.startswith("browser_") and t.name not in BROWSER_PRESET_EXCLUDED)


def claude_mcp_add_command(base_url: str, token: str, name: str = "kai") -> str:
    """One-line setup for Claude Code (header form keeps the token out of the URL and out of access logs)."""
    return (f'claude mcp add --transport http {name} {base_url.rstrip("/")}/api/mcp '
            f'--header "Authorization: Bearer {token}"')


def _render_value(val: Any) -> str:
    if isinstance(val, Untrusted):
        return val.text
    if isinstance(val, (dict, list)):
        return json.dumps(val, indent=2, default=str)
    return str(val)


class McpServer:
    """Core protocol handler for MCP requests."""

    def __init__(self, registry: ToolRegistry, executor: Executor | None = None, store=None, audit=None):
        self.registry = registry
        self.executor = executor
        self.store = store
        self.audit = audit

    def get_token(self) -> str:
        if self.store is not None:
            tok = self.store.get_setting(SETTING_TOKEN)
            if not tok:
                tok = secrets.token_hex(24)
                self.store.set_setting(SETTING_TOKEN, tok)
            return tok
        return "local-mcp-token"

    def is_enabled(self) -> bool:
        if self.store is not None:
            return bool(self.store.get_setting(SETTING_ENABLED, True))
        return True

    def get_exposed_tool_names(self) -> list[str] | None:
        if self.store is not None:
            return self.store.get_setting(SETTING_EXPOSED_TOOLS, None)
        return None

    async def handle_rpc(self, req: dict[str, Any]) -> dict[str, Any] | None:
        """Handle a single JSON-RPC 2.0 request."""
        msg_id = req.get("id")
        method = req.get("method")
        params = req.get("params") or {}

        if not method:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32600, "message": "Invalid Request: missing method"},
            }

        try:
            if method == "initialize":
                res = {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "kai", "version": "0.1.0"},
                }
            elif method == "notifications/initialized":
                return None
            elif method == "tools/list":
                res = {"tools": self._handle_tools_list()}
            elif method == "tools/call":
                res = await self._handle_tools_call(params)
            elif method == "ping":
                res = {}
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }

            return {"jsonrpc": "2.0", "id": msg_id, "result": res}
        except Exception as ex:  # noqa: BLE001 - JSON-RPC boundary: every failure becomes an error response
            log.exception("Error handling MCP method %s", method)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32603, "message": f"Internal error: {ex}"},
            }

    def _handle_tools_list(self) -> list[dict[str, Any]]:
        exposed = self.get_exposed_tool_names()
        tools = self.registry.list()
        result = []
        for t in tools:
            # Exclude internal mcp-forwarded tools to prevent circular loops
            if t.name.startswith("mcp_"):
                continue
            if not _is_exposed(t.name, exposed):
                continue

            schema = t.schema()
            # Extract parameters/inputSchema
            input_schema = schema.get("parameters", schema)
            result.append(
                {
                    "name": t.name,
                    "description": t.description or t.name,
                    "inputSchema": input_schema,
                }
            )
        return result

    async def _handle_tools_call(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        arguments = params.get("arguments") or {}

        if not name or not self.registry.has(name):
            return {
                "isError": True,
                "content": [{"type": "text", "text": f"Tool '{name}' not found or not registered."}],
            }

        exposed = self.get_exposed_tool_names()
        if not _is_exposed(name, exposed):
            return {
                "isError": True,
                "content": [{"type": "text", "text": f"Tool '{name}' is not exposed via MCP."}],
            }

        if self.audit:
            self.audit.record("mcp_server", f"tool_call.{name}", f"args={list(arguments.keys())}")

        if self.executor is not None:
            ctx = Ctx(actor="mcp:external", user_text=f"MCP call {name}")
            exec_res = await xcall(self.executor.execute, name, arguments, ctx=ctx)

            if exec_res.status == "ok":
                return {"content": [{"type": "text", "text": _render_value(exec_res.value)}]}
            elif exec_res.status == "review":
                return {
                    "isError": True,
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                f"REVIEW_REQUIRED: Action '{name}' requires user review in Kai "
                                f"(Review ID: {exec_res.review_id}). Please approve the review in the "
                                "Kai web UI to proceed."
                            ),
                        }
                    ],
                    "reviewId": exec_res.review_id,
                }
            elif exec_res.status == "denied":
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": f"POLICY_DENIED: {exec_res.reason}"}],
                }
            else:
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": f"EXECUTION_ERROR: {exec_res.reason}"}],
                }
        else:
            # Fallback to direct registry call if no executor configured
            out = await xcall(self.registry.call, name, arguments)
            return {"content": [{"type": "text", "text": _render_value(out)}]}


class McpConfigUpdate(BaseModel):
    enabled: bool | None = None
    exposed_tools: list[str] | None = None


def make_mcp_api(hands, store, audit=None) -> APIRouter:
    """Create FastAPI router for loopback MCP server endpoint."""
    registry = hands.registry if hasattr(hands, "registry") else hands
    executor = hands.executor if hasattr(hands, "executor") else None
    server = McpServer(registry=registry, executor=executor, store=store, audit=audit)

    r = APIRouter(prefix="/api/mcp")

    def _verify_auth(request: Request, token_query: str | None = None, auth_header: str | None = None):
        # 1. Loopback check
        host = request.client.host if request.client else ""
        if host not in ("127.0.0.1", "::1", "testclient", "localhost"):
            raise PolicyDenied("MCP server is only accessible over loopback (127.0.0.1)")

        # 2. Enabled check
        if not server.is_enabled():
            raise Validation("MCP server is currently disabled in Settings")

        # 3. Token check
        expected_token = server.get_token()
        provided = None
        if auth_header and auth_header.startswith("Bearer "):
            provided = auth_header[7:].strip()
        elif auth_header:
            provided = auth_header.strip()
        elif token_query:
            provided = token_query.strip()
        elif "x-mcp-token" in request.headers:
            provided = request.headers["x-mcp-token"].strip()

        if not provided or not secrets.compare_digest(provided, expected_token):
            raise AuthRequired("Invalid or missing MCP bearer token")

    @r.post("")
    async def handle_mcp_post(
        request: Request,
        token: str | None = Query(None),
        authorization: str | None = Header(None),
    ):
        await aio.run_blocking(_verify_auth, request, token_query=token, auth_header=authorization)
        try:
            body = await request.json()
        except Exception as ex:
            raise Validation(f"Invalid JSON body: {ex}") from ex

        if isinstance(body, list):
            # Batch RPC
            responses = [await server.handle_rpc(item) for item in body]
            return [resp for resp in responses if resp is not None]

        resp = await server.handle_rpc(body)
        return resp or {}

    def _config_body(request: Request):
        host = request.client.host if request.client else ""
        if host not in ("127.0.0.1", "::1", "testclient", "localhost"):
            raise PolicyDenied("Loopback only")

        token = server.get_token()
        enabled = server.is_enabled()
        exposed = server.get_exposed_tool_names()
        tools = [
            {"name": t.name, "description": t.description, "risk": t.risk.name}
            for t in registry.list()
            if not t.name.startswith("mcp_")
        ]
        return {
            "enabled": enabled,
            "token": token,
            "exposed_tools": exposed,
            "available_tools": tools,
            "endpoint": "/api/mcp",
            "claude_mcp_add": claude_mcp_add_command(str(request.base_url), token),
        }

    @r.get("/config")
    async def get_config(request: Request):
        return await aio.run_blocking(_config_body, request)

    def _update_config(update: McpConfigUpdate, request: Request):
        host = request.client.host if request.client else ""
        if host not in ("127.0.0.1", "::1", "testclient", "localhost"):
            raise PolicyDenied("Loopback only")

        if update.enabled is not None:
            store.set_setting(SETTING_ENABLED, bool(update.enabled))
        if update.exposed_tools is not None:
            store.set_setting(SETTING_EXPOSED_TOOLS, update.exposed_tools)
        return _config_body(request)

    @r.post("/config")
    async def update_config(update: McpConfigUpdate, request: Request):
        return await aio.run_blocking(_update_config, update, request)

    def _apply_browser_preset(request: Request):
        host = request.client.host if request.client else ""
        if host not in ("127.0.0.1", "::1", "testclient", "localhost"):
            raise PolicyDenied("Loopback only")

        current = server.get_exposed_tool_names() or []
        store.set_setting(SETTING_EXPOSED_TOOLS, sorted({*current, *browser_preset_names(registry)}))
        return _config_body(request)

    @r.post("/preset/browser")
    async def apply_browser_preset(request: Request):
        return await aio.run_blocking(_apply_browser_preset, request)

    def _regenerate(request: Request):
        host = request.client.host if request.client else ""
        if host not in ("127.0.0.1", "::1", "testclient", "localhost"):
            raise PolicyDenied("Loopback only")

        new_tok = secrets.token_hex(24)
        store.set_setting(SETTING_TOKEN, new_tok)
        return {"token": new_tok}

    @r.post("/token/regenerate")
    async def regenerate_token(request: Request):
        return await aio.run_blocking(_regenerate, request)

    return r
