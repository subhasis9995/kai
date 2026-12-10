"""PX-15 / X-B1: browser tools exposed to external MCP clients through a preset, with a Claude Code setup command."""
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.browser.tools import register_browser_tools
from kai.errors import install_handlers
from kai.hands import build_hands
from kai.mcp.server import BROWSER_PRESET_EXCLUDED, McpServer, browser_preset_names, make_mcp_api
from kai.store import Store
from kai.tools_registry import ToolRegistry


class FakeMgr:
    """Stands in for BrowserManager: registration never touches it, `snapshot` is the only call these tests make."""

    sessions: dict = {}

    def default_session(self):
        return "s1"

    def dialog_state(self, sid):
        return {"open": None, "reports": []}

    async def snapshot(self, sid):
        return {"url": "http://127.0.0.1/", "title": "Fixture", "text": "hello page", "scroll": {"y": 0, "h": 800, "vh": 800},
                "elements": [{"ref": "e1", "role": "button", "name": "Go", "type": "", "value": "", "checked": False, "disabled": False, "href": ""}]}


def _registry() -> ToolRegistry:
    reg = ToolRegistry()
    register_browser_tools(reg, FakeMgr())
    return reg


def test_preset_names_cover_browser_tools_but_not_credential_ones():
    names = browser_preset_names(_registry())
    assert "browser_snapshot" in names and "browser_click" in names and "browser_open" in names
    for blocked in ("browser_attach", "browser_fill_secret"):
        assert blocked in BROWSER_PRESET_EXCLUDED
        assert blocked not in names
    assert all(n.startswith("browser_") for n in names)


def test_preset_names_are_sorted_and_stable():
    names = browser_preset_names(_registry())
    assert names == sorted(names)


async def test_external_client_lists_and_calls_snapshot_through_mcp(tmp_path: Path):
    store = Store(str(tmp_path / "t.db"))
    reg = _registry()
    store.set_setting("mcp_server.exposed_tools", browser_preset_names(reg))
    server = McpServer(registry=reg, store=store)

    listed = await server.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    exposed = {t["name"] for t in listed["result"]["tools"]}
    assert "browser_snapshot" in exposed
    assert "browser_attach" not in exposed and "browser_fill_secret" not in exposed and "request_user" not in exposed

    called = await server.handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                      "params": {"name": "browser_snapshot", "arguments": {}}})
    result = called["result"]
    assert not result.get("isError")
    assert "Fixture" in result["content"][0]["text"]

    blocked = await server.handle_rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                       "params": {"name": "browser_fill_secret",
                                                  "arguments": {"ref": "e1", "handle": "x"}}})
    assert blocked["result"]["isError"] is True
    assert "not exposed" in blocked["result"]["content"][0]["text"]


def _client(tmp_path: Path):
    store = Store(str(tmp_path / "t.db"))
    hands = build_hands(store, audit=None)
    register_browser_tools(hands.registry, FakeMgr())
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_mcp_api(hands, store))
    return TestClient(app), store


def test_preset_endpoint_sets_exposed_tools_and_returns_claude_command(tmp_path: Path):
    client, store = _client(tmp_path)
    res = client.post("/api/mcp/preset/browser")
    assert res.status_code == 200
    body = res.json()
    assert "browser_snapshot" in body["exposed_tools"]
    assert "browser_attach" not in body["exposed_tools"]
    cmd = body["claude_mcp_add"]
    assert cmd.startswith("claude mcp add --transport http ")
    assert "/api/mcp" in cmd and body["token"] in cmd
    assert store.get_setting("mcp_server.exposed_tools") == body["exposed_tools"]


def test_preset_endpoint_keeps_previously_exposed_tools(tmp_path: Path):
    client, store = _client(tmp_path)
    store.set_setting("mcp_server.exposed_tools", ["web_search"])
    body = client.post("/api/mcp/preset/browser").json()
    assert "web_search" in body["exposed_tools"] and "browser_open" in body["exposed_tools"]


def test_config_endpoint_includes_setup_command(tmp_path: Path):
    client, _ = _client(tmp_path)
    cfg = client.get("/api/mcp/config").json()
    assert cfg["claude_mcp_add"].startswith("claude mcp add --transport http ")
