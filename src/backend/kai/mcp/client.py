"""MCP (Model Context Protocol) Client implementation (A-MCP1).

Supports stdio (subprocess) and HTTP (JSON-RPC 2.0) transports.
Discovers tools, registers them into ToolRegistry, and wraps outputs in Untrusted.
"""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Any

import httpx
from pydantic import BaseModel, create_model

from .. import aio, net
from ..errors import ExternalServiceError, Timeout, Validation
from ..tools_registry import Risk, Tool, ToolRegistry, Untrusted

log = logging.getLogger("kai.mcp.client")

MCP_PROTOCOL_VERSION = "2024-11-05"


@dataclass
class McpServerConfig:
    id: str
    name: str
    transport: str = "stdio"  # "stdio" | "http" | "sse"
    command: list[str] = field(default_factory=list)
    url: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    default_risk: Risk = Risk.WRITE_EXTERNAL
    read_only: bool = False
    enabled: bool = True
    timeout: float = 30.0
    allowed_tools: list[str] | None = None  # None = all tools allowed

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "transport": self.transport,
            "command": self.command,
            "url": self.url,
            "headers": self.headers,
            "default_risk": self.default_risk.name,
            "read_only": self.read_only,
            "enabled": self.enabled,
            "timeout": self.timeout,
            "allowed_tools": self.allowed_tools,
        }

    @classmethod
    def from_dict(cls, d: dict) -> McpServerConfig:
        risk_val = d.get("default_risk", "WRITE_EXTERNAL")
        if isinstance(risk_val, str):
            risk = getattr(Risk, risk_val, Risk.WRITE_EXTERNAL)
        else:
            risk = Risk(risk_val)
        return cls(
            id=d["id"],
            name=d.get("name", d["id"]),
            transport=d.get("transport", "stdio"),
            command=d.get("command", []),
            url=d.get("url"),
            headers=d.get("headers", {}),
            default_risk=risk,
            read_only=bool(d.get("read_only", False)),
            enabled=bool(d.get("enabled", True)),
            timeout=float(d.get("timeout", 30.0)),
            allowed_tools=d.get("allowed_tools"),
        )


class McpClient:
    """Connects to a single MCP server over stdio or HTTP, performs handshake and tool calling (async-native).

    stdio: one child process; a reader task demultiplexes JSON-RPC responses onto per-request futures, a drain task keeps
    stderr from filling the pipe. Every request has a deadline (`config.timeout`); `close()` always kills and reaps the
    child. If the child dies, the next call restarts it (bounded by `max_restarts`, reset after a successful call).
    The client is bound to the loop it connected on; calls from another loop are forwarded there."""

    STDERR_KEEP = 4096

    def __init__(self, config: McpServerConfig, audit=None, http_client: httpx.AsyncClient | None = None, max_restarts: int = 3):
        self.config = config
        self.audit = audit
        self._proc: asyncio.subprocess.Process | None = None
        self._http = http_client  # injected AsyncClient (tests); otherwise the shared net.client()
        self._msg_id = 0
        self._connected = False
        self._server_info: dict = {}
        self._discovered_tools: list[dict] = []
        self._pending: dict[int, asyncio.Future] = {}
        self._stderr = ""
        self._sup = aio.TaskSupervisor(f"mcp-{config.id}")
        self._loop: asyncio.AbstractEventLoop | None = None
        self._conn_lock: asyncio.Lock | None = None  # created lazily on the home loop
        self.max_restarts, self._restarts = max_restarts, 0

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def server_info(self) -> dict:
        return self._server_info

    @property
    def discovered_tools(self) -> list[dict]:
        return self._discovered_tools

    # ------------------------------------------------------------------ loop affinity
    async def _home(self, coro):
        """Run `coro` on the loop this client lives on (forward when called from another loop)."""
        loop = asyncio.get_running_loop()
        home = self._loop
        if home is None or home is loop:
            return await coro
        if home.is_closed() or not home.is_running():
            coro.close()
            raise ExternalServiceError(f"MCP client {self.config.id} belongs to a stopped event loop")
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, home))

    # ------------------------------------------------------------------ lifecycle
    async def connect(self) -> None:
        """Start process / validate HTTP config, then perform the protocol handshake. Idempotent."""
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        await self._home(self._connect())

    async def _connect(self) -> None:
        if self._conn_lock is None:
            self._conn_lock = asyncio.Lock()
        async with self._conn_lock:
            if self._connected:
                return
            if self.config.transport == "stdio":
                if not self.config.command:
                    raise Validation(f"Server {self.config.id} stdio transport requires 'command'")
                await self._spawn()
            elif self.config.transport in ("http", "sse"):
                if not self.config.url:
                    raise Validation(f"Server {self.config.id} requires 'url'")
            else:
                raise Validation(f"Unknown MCP transport {self.config.transport!r}")
            try:
                await self._handshake()
                self._connected = True
            except BaseException:  # includes cancellation: never leave a half-started child behind
                await asyncio.shield(self._teardown())
                raise

    async def _spawn(self) -> None:
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self.config.command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, limit=8 * 1024 * 1024)
        except (OSError, ValueError) as ex:
            log.error("Failed to start MCP server subprocess %s: %s", self.config.id, ex)
            raise ExternalServiceError(f"Could not launch MCP server {self.config.id}: {ex}") from ex
        self._stderr = ""
        self._sup.spawn(self._read_loop(self._proc), name=f"mcp-{self.config.id}-reader")
        self._sup.spawn(self._drain_stderr(self._proc), name=f"mcp-{self.config.id}-stderr")

    async def _read_loop(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        try:
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                try:
                    data = json.loads(line)
                except ValueError:
                    log.warning("MCP server %s wrote a non-JSON line", self.config.id)
                    continue
                if isinstance(data, dict) and data.get("id") is not None and ("result" in data or "error" in data):
                    fut = self._pending.pop(data["id"], None)
                    if fut is not None and not fut.done():
                        fut.set_result(data)
        except (asyncio.LimitOverrunError, ValueError) as ex:
            log.warning("MCP server %s produced an oversized line: %s", self.config.id, ex)
        finally:
            if self._proc is proc:
                self._connected = False
            self._fail_pending(ExternalServiceError(
                f"MCP server {self.config.id} closed stdout unexpectedly. Stderr: {self._stderr[-200:]}"))

    async def _drain_stderr(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stderr is not None
        while True:
            chunk = await proc.stderr.read(1024)
            if not chunk:
                return
            self._stderr = (self._stderr + chunk.decode("utf-8", "replace"))[-self.STDERR_KEEP:]

    def _fail_pending(self, exc: Exception) -> None:
        pending, self._pending = self._pending, {}
        for fut in pending.values():
            if not fut.done():
                fut.set_exception(exc)

    async def close(self) -> None:
        """Terminate the child (kill after 2s), stop helper tasks. Safe to call repeatedly and from any loop."""
        await self._home(self._teardown())

    async def _teardown(self) -> None:
        self._connected = False
        proc, self._proc = self._proc, None
        self._fail_pending(ExternalServiceError(f"MCP server {self.config.id} was closed"))
        try:
            if proc is not None and proc.returncode is None:
                try:
                    if proc.stdin is not None:
                        proc.stdin.close()
                    proc.terminate()
                except (ProcessLookupError, OSError):
                    pass
                try:
                    await asyncio.wait_for(proc.wait(), 2.0)
                except TimeoutError:
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                    await asyncio.wait_for(proc.wait(), 5.0)
        finally:
            await self._sup.cancel_all(2.0)

    # ------------------------------------------------------------------ JSON-RPC
    def _next_id(self) -> int:
        self._msg_id += 1
        return self._msg_id

    async def _send_rpc(self, method: str, params: dict | None = None, is_notification: bool = False) -> dict | None:
        msg_id = None if is_notification else self._next_id()
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if msg_id is not None:
            payload["id"] = msg_id
        if params is not None:
            payload["params"] = params
        if self.config.transport == "stdio":
            return await self._rpc_stdio(payload, msg_id)
        if self.config.transport in ("http", "sse"):
            return await self._rpc_http(payload, is_notification)
        raise ExternalServiceError(f"Unsupported transport: {self.config.transport}")

    async def _rpc_stdio(self, payload: dict, msg_id: int | None) -> dict | None:
        proc = self._proc
        if proc is None or proc.returncode is not None or proc.stdin is None:
            raise ExternalServiceError(f"MCP server {self.config.id} subprocess is not running")
        fut: asyncio.Future | None = None
        if msg_id is not None:
            fut = asyncio.get_running_loop().create_future()
            self._pending[msg_id] = fut
        try:
            try:
                proc.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
                await asyncio.wait_for(proc.stdin.drain(), self.config.timeout)
            except (OSError, ConnectionError) as ex:
                raise ExternalServiceError(f"Failed writing to MCP server {self.config.id}: {ex}") from ex
            except TimeoutError as ex:
                raise Timeout(f"MCP server {self.config.id} timed out") from ex
            if fut is None:
                return None
            try:
                data = await asyncio.wait_for(fut, self.config.timeout)
            except TimeoutError as ex:
                raise Timeout(f"MCP server {self.config.id} timed out after {self.config.timeout}s") from ex
        finally:
            if msg_id is not None:
                self._pending.pop(msg_id, None)
        return self._unwrap(data)

    async def _rpc_http(self, payload: dict, is_notification: bool) -> dict | None:
        c = self._http or net.client()
        try:
            resp = await c.post(self.config.url, json=payload, headers=self.config.headers or None, timeout=self.config.timeout)
            resp.raise_for_status()
        except httpx.TimeoutException as ex:
            raise Timeout(f"MCP server {self.config.id} timed out") from ex
        except httpx.HTTPError as ex:
            raise ExternalServiceError(f"MCP server {self.config.id} HTTP error: {ex}") from ex
        if is_notification:
            return None
        try:
            data = resp.json()
        except ValueError as ex:
            raise ExternalServiceError(f"Invalid JSON from MCP server {self.config.id}") from ex
        return self._unwrap(data)

    def _unwrap(self, data: Any) -> dict | None:
        if not isinstance(data, dict):
            raise ExternalServiceError(f"Invalid response from MCP server {self.config.id}")
        if "error" in data:
            err = data["error"]
            raise ExternalServiceError(f"MCP server {self.config.id} error: {err.get('message', err) if isinstance(err, dict) else err}")
        return data.get("result")

    async def _handshake(self) -> None:
        init_res = await self._send_rpc(
            "initialize",
            {"protocolVersion": MCP_PROTOCOL_VERSION, "capabilities": {}, "clientInfo": {"name": "kai", "version": "0.1.0"}},
        )
        self._server_info = init_res or {}
        await self._send_rpc("notifications/initialized", is_notification=True)

    async def _ensure(self) -> None:
        """Connected, restarting a dead stdio child under the restart budget."""
        if self._connected and (self.config.transport != "stdio" or (self._proc is not None and self._proc.returncode is None)):
            return
        if self.config.transport == "stdio" and self._proc is not None:  # had run before: this is a restart
            if self._restarts >= self.max_restarts:
                raise ExternalServiceError(f"MCP server {self.config.id} keeps dying (restart budget {self.max_restarts} used)")
            self._restarts += 1
            log.warning("restarting MCP server %s (%s/%s)", self.config.id, self._restarts, self.max_restarts)
            await self._teardown()
        await self._connect()

    async def list_tools(self) -> list[dict]:
        """Call tools/list on the MCP server (connecting first if needed)."""
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        return await self._home(self._list_tools())

    async def _list_tools(self) -> list[dict]:
        await self._ensure()
        res = await self._send_rpc("tools/list", {})
        tools = (res or {}).get("tools", [])
        self._discovered_tools = tools
        return tools

    async def call_tool(self, name: str, arguments: dict) -> Untrusted:
        """Call tools/call on the MCP server, wrap the outcome in Untrusted. Raises Timeout after `config.timeout`."""
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        return await self._home(self._call_tool(name, arguments))

    async def _call_tool(self, name: str, arguments: dict) -> Untrusted:
        await self._ensure()
        if self.audit:
            self.audit.record("mcp", f"tool_call.{self.config.id}.{name}", f"args={list(arguments.keys())}")
        res = await self._send_rpc("tools/call", {"name": name, "arguments": arguments})
        self._restarts = 0
        if not res:
            return Untrusted(source=f"mcp:{self.config.id}:{name}", text="(empty MCP response)")

        is_error = res.get("isError", False)
        texts = []
        for item in res.get("content", []):
            if isinstance(item, dict):
                texts.append(item.get("text", "") if item.get("type") == "text" else json.dumps(item))
            else:
                texts.append(str(item))
        full_text = "\n".join(texts)
        if is_error:
            full_text = f"[MCP Tool Error]: {full_text}"
        return Untrusted(source=f"mcp:{self.config.id}:{name}", text=full_text, data=res)


def create_dynamic_params_model(tool_name: str, schema: dict) -> type[BaseModel]:
    """Build a dynamic Pydantic model from an MCP tool JSON schema."""
    props = schema.get("properties", {})
    required_fields = set(schema.get("required", []))
    fields: dict[str, Any] = {}

    for prop_name, prop_def in props.items():
        prop_type = Any
        t = prop_def.get("type")
        if t == "string":
            prop_type = str
        elif t == "integer":
            prop_type = int
        elif t == "number":
            prop_type = float
        elif t == "boolean":
            prop_type = bool
        elif t == "array":
            prop_type = list
        elif t == "object":
            prop_type = dict

        if prop_name in required_fields:
            fields[prop_name] = (prop_type, ...)
        else:
            fields[prop_name] = (prop_type | None, None)

    return create_model(f"McpParams_{tool_name}", **fields)


async def register_mcp_tools(client: McpClient, registry: ToolRegistry) -> list[str]:
    """Discover tools from client and register into ToolRegistry with appropriate risk."""
    tools = await client.list_tools()
    registered_names = []
    prefix = f"mcp_{client.config.id}_"

    for tool_def in tools:
        raw_name = tool_def["name"]
        if client.config.allowed_tools and raw_name not in client.config.allowed_tools:
            continue

        clean_name = f"{prefix}{raw_name}".replace("-", "_")
        description = tool_def.get("description", f"MCP tool {raw_name} from {client.config.name}")
        schema = tool_def.get("inputSchema", {})
        params_model = create_dynamic_params_model(clean_name, schema)

        risk = Risk.READ if client.config.read_only else client.config.default_risk

        # Handler closure
        def make_handler(mcp_client: McpClient, t_name: str):
            @aio.dual  # the executor/registry may still call handlers synchronously from a worker thread
            async def handler(**kwargs):
                # Filter out None kwargs for optional params
                clean_args = {k: v for k, v in kwargs.items() if v is not None}
                return await mcp_client.call_tool(t_name, clean_args)
            return handler

        tool = Tool(
            name=clean_name,
            description=description,
            params=params_model,
            risk=risk,
            handler=make_handler(client, raw_name),
            untrusted_output=True,
            tags=("mcp", client.config.id),
        )
        registry.register(tool, replace=True)
        registered_names.append(clean_name)

    return registered_names


def unregister_mcp_tools(server_id: str, registry: ToolRegistry) -> None:
    """Unregister all tools registered for server_id."""
    prefix = f"mcp_{server_id}_"
    to_remove = [t.name for t in registry.list() if t.name.startswith(prefix)]
    for name in to_remove:
        registry.unregister(name)
