"""Connector plugin API and catalogue integration (A-EXT3).

Enables adding new third-party / external connectors (e.g. social, bank, health, custom APIs)
with standardized structure: Connector(id, auth, tools, health).
Catalogue picks them up automatically, surfaces them in the Apps screen with status, capabilities,
and test-run support.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .errors import NotFound, Validation
from .tools_registry import Tool, ToolRegistry

log = logging.getLogger("kai.plugins")


@dataclass
class ConnectorAuth:
    """Manages credentials and authentication status for a connector."""
    kind: str = "none"  # "none" | "token" | "oauth" | "basic"
    configured: bool = False
    details: dict[str, Any] = field(default_factory=dict)

    def status(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "configured": self.configured,
            "details": self.details,
        }


@dataclass
class Connector:
    """Standardized connector plugin definition."""
    id: str
    name: str
    description: str
    group: str = "Connectors"
    auth: ConnectorAuth | None = None
    tools: list[Tool] = field(default_factory=list)
    health_fn: Callable[[], dict[str, Any]] | None = None
    test_fn: Callable[[], dict[str, Any]] | None = None
    manage_link: str = "/settings/connectors"
    idea_source: Any | None = None

    def health(self) -> dict[str, Any]:
        if self.health_fn is not None:
            try:
                return self.health_fn()
            except Exception as ex:
                return {"status": "error", "detail": str(ex), "ok": False}
        if self.auth is not None:
            st = self.auth.status()
            if st.get("configured"):
                return {"status": "connected", "detail": "Configured", "ok": True}
            return {"status": "needs_setup", "detail": "Not configured", "ok": False}
        return {"status": "ready", "detail": "Active", "ok": True}

    def test(self) -> dict[str, Any]:
        if self.test_fn is not None:
            try:
                return self.test_fn()
            except Exception as ex:
                return {"ok": False, "detail": f"Test failed: {ex}"}
        h = self.health()
        return {"ok": h.get("ok", True), "detail": h.get("detail", "Ready")}

    def to_catalogue_item(self) -> dict[str, Any]:
        h = self.health()
        caps = [{"tool": t.name, "risk": t.risk.name} for t in self.tools]
        return {
            "id": self.id,
            "name": self.name,
            "group": self.group,
            "description": self.description,
            "status": h.get("status", "ready"),
            "detail": h.get("detail", ""),
            "capabilities": caps,
            "manage_link": self.manage_link,
            "testable": True,
            "has_ideas": self.idea_source is not None,
        }


class ConnectorRegistry:
    """Central registry of installed Connector plugins."""

    def __init__(self, tool_registry: ToolRegistry | None = None, audit=None):
        self.tool_registry = tool_registry
        self.audit = audit
        self._connectors: dict[str, Connector] = {}

    def register(self, connector: Connector) -> None:
        if not connector.id or not connector.id.replace("-", "_").isalnum():
            raise Validation(f"Invalid connector id: {connector.id!r}")
        self._connectors[connector.id] = connector

        # Register tools into ToolRegistry
        if self.tool_registry is not None:
            for tool in connector.tools:
                try:
                    self.tool_registry.register(tool, replace=True)
                except Exception as ex:
                    log.warning("Failed to register tool %s for connector %s: %s", tool.name, connector.id, ex)

        if self.audit:
            self.audit.record("plugins", "connector.register", connector.id)

    def unregister(self, connector_id: str) -> None:
        conn = self._connectors.pop(connector_id, None)
        if conn and self.tool_registry is not None:
            for tool in conn.tools:
                self.tool_registry.unregister(tool.name)
        if self.audit:
            self.audit.record("plugins", "connector.unregister", connector_id)

    def get(self, connector_id: str) -> Connector:
        conn = self._connectors.get(connector_id)
        if not conn:
            raise NotFound(f"Connector '{connector_id}' not found")
        return conn

    def has(self, connector_id: str) -> bool:
        return connector_id in self._connectors

    def list(self) -> list[Connector]:
        return list(self._connectors.values())

    def to_catalogue_items(self) -> list[dict[str, Any]]:
        return [c.to_catalogue_item() for c in self._connectors.values()]

    def idea_sources(self) -> list[Any]:
        return [c.idea_source for c in self._connectors.values() if c.idea_source is not None]
