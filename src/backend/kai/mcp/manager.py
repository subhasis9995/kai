"""MCP Manager (A-MCP1).

Coordinates multiple MCP server connections, saves configs into Store settings,
manages lifecycles, and keeps ToolRegistry synchronized.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

from .. import aio
from ..errors import NotFound, Validation
from ..tools_registry import ToolRegistry
from .client import (
    McpClient,
    McpServerConfig,
    register_mcp_tools,
    unregister_mcp_tools,
)

log = logging.getLogger("kai.mcp.manager")
SETTING_KEY = "mcp_servers"


class McpManager:
    """Manages active MCP servers and synchronizes tools with ToolRegistry."""

    def __init__(self, store, registry: ToolRegistry, audit=None):
        self.store = store
        self.registry = registry
        self.audit = audit
        self._clients: dict[str, McpClient] = {}
        self._last_errors: dict[str, str] = {}
        self._lock = threading.Lock()

    def load_configs(self) -> list[McpServerConfig]:
        raw = self.store.get_setting(SETTING_KEY, [])
        configs = []
        for item in raw:
            try:
                configs.append(McpServerConfig.from_dict(item))
            except Exception as ex:
                log.warning("Failed to parse MCP server config %s: %s", item, ex)
        return configs

    def save_configs(self, configs: list[McpServerConfig]) -> None:
        self.store.set_setting(SETTING_KEY, [c.to_dict() for c in configs])

    @aio.dual  # services.py still starts/stops us from sync code
    async def start(self) -> None:
        """Start and register all enabled servers on startup (concurrently; one failing server never blocks the rest)."""
        configs = [c for c in self.load_configs() if c.enabled]
        await aio.gather_bounded([self._start_client_safe(c) for c in configs], limit=4)

    @aio.dual
    async def stop(self) -> None:
        """Disconnect all servers (kill + reap children) and unregister tools."""
        with self._lock:
            items = list(self._clients.items())
            self._clients.clear()
            self._last_errors.clear()
        await self._close_all(items)

    async def _close_all(self, items: list[tuple[str, McpClient]]) -> None:
        for server_id, client in items:
            try:
                unregister_mcp_tools(server_id, self.registry)
            except Exception as ex:  # noqa: BLE001 - keep closing the others
                log.warning("Error unregistering MCP tools %s: %s", server_id, ex)
            try:
                await client.close()
            except Exception as ex:  # noqa: BLE001
                log.warning("Error stopping MCP client %s: %s", server_id, ex)

    async def _start_client_safe(self, cfg: McpServerConfig) -> bool:
        client = McpClient(cfg, audit=self.audit)
        try:
            await client.connect()
            await register_mcp_tools(client, self.registry)
            with self._lock:
                self._clients[cfg.id] = client
                self._last_errors.pop(cfg.id, None)
            if self.audit:
                self.audit.record("mcp", f"server_connected.{cfg.id}", f"transport={cfg.transport}")
            return True
        except Exception as ex:  # noqa: BLE001 - recorded as last_error; the server simply stays disconnected
            log.error("Failed to connect MCP server %s: %s", cfg.id, ex)
            with self._lock:
                self._last_errors[cfg.id] = str(ex)
            await asyncio.shield(client.close())
            return False

    def list_servers(self) -> list[dict[str, Any]]:
        """List all configured servers along with connection status and discovered tools."""
        configs = self.load_configs()
        results = []
        with self._lock:
            for cfg in configs:
                client = self._clients.get(cfg.id)
                connected = client.is_connected if client else False
                tools = [t.get("name") for t in client.discovered_tools] if (client and client.discovered_tools) else []
                info = cfg.to_dict()
                info["connected"] = connected
                info["tools"] = tools
                info["tool_count"] = len(tools)
                info["last_error"] = self._last_errors.get(cfg.id)
                results.append(info)
        return results

    def get_server(self, server_id: str) -> dict[str, Any]:
        servers = self.list_servers()
        for s in servers:
            if s["id"] == server_id:
                return s
        raise NotFound(f"MCP server {server_id} not found")

    async def add_server(self, config: McpServerConfig | dict) -> dict[str, Any]:
        cfg = McpServerConfig.from_dict(config) if isinstance(config, dict) else config
        if not cfg.id or not cfg.id.strip():
            raise Validation("Server ID is required")
        # Sanitize id
        cfg.id = cfg.id.strip().lower().replace(" ", "_")
        configs = self.load_configs()
        if any(c.id == cfg.id for c in configs):
            raise Validation(f"MCP server with ID '{cfg.id}' already exists")

        configs.append(cfg)
        self.save_configs(configs)

        if cfg.enabled:
            await self._start_client_safe(cfg)

        return self.get_server(cfg.id)

    async def update_server(self, server_id: str, updates: dict) -> dict[str, Any]:
        configs = self.load_configs()
        found = False
        target_cfg: McpServerConfig | None = None
        for i, c in enumerate(configs):
            if c.id == server_id:
                d = c.to_dict()
                d.update(updates)
                d["id"] = server_id  # id is immutable
                target_cfg = McpServerConfig.from_dict(d)
                configs[i] = target_cfg
                found = True
                break

        if not found or target_cfg is None:
            raise NotFound(f"MCP server {server_id} not found")

        self.save_configs(configs)

        # Disconnect existing client if any
        with self._lock:
            existing = self._clients.pop(server_id, None)
        if existing:
            await self._close_all([(server_id, existing)])

        if target_cfg.enabled:
            await self._start_client_safe(target_cfg)

        return self.get_server(server_id)

    async def remove_server(self, server_id: str) -> bool:
        configs = self.load_configs()
        new_configs = [c for c in configs if c.id != server_id]
        if len(new_configs) == len(configs):
            raise NotFound(f"MCP server {server_id} not found")

        self.save_configs(new_configs)

        with self._lock:
            client = self._clients.pop(server_id, None)
            self._last_errors.pop(server_id, None)
        if client:
            await self._close_all([(server_id, client)])

        return True

    async def test_server(self, config: McpServerConfig | dict) -> dict[str, Any]:
        """Test connection to a server config without saving it."""
        cfg = McpServerConfig.from_dict(config) if isinstance(config, dict) else config
        client = McpClient(cfg)
        try:
            await client.connect()
            tools = await client.list_tools()
            return {
                "ok": True,
                "server_info": client.server_info,
                "tools": tools,
                "tool_count": len(tools),
            }
        except Exception as ex:  # noqa: BLE001 - a connectivity test reports failure, it never raises
            return {
                "ok": False,
                "error": str(ex),
            }
        finally:
            await asyncio.shield(client.close())
