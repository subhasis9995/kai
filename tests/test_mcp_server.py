from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from kai.errors import install_handlers
from kai.hands import build_hands
from kai.mcp.server import McpServer, make_mcp_api
from kai.store import Store
from kai.tools_registry import Risk, Tool, ToolRegistry
from kai.xcall import xcall


class EchoArgs(BaseModel):
    text: str


class WriteFileArgs(BaseModel):
    path: str
    content: str


async def test_mcp_server_rpc_handshake():
    reg = ToolRegistry()
    server = McpServer(registry=reg)

    # Initialize
    res = await server.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert res["id"] == 1
    assert res["result"]["protocolVersion"] == "2024-11-05"
    assert res["result"]["serverInfo"]["name"] == "kai"

    # Notification
    notif = await server.handle_rpc({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert notif is None

    # Ping
    ping_res = await server.handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert ping_res["result"] == {}


async def test_mcp_server_tools_list_and_read_call():
    reg = ToolRegistry()
    reg.register(
        Tool(
            name="echo",
            description="Echo back input text",
            params=EchoArgs,
            risk=Risk.READ,
            handler=lambda text: f"Echo: {text}",
        )
    )

    server = McpServer(registry=reg)

    # tools/list
    list_res = await server.handle_rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    tools = list_res["result"]["tools"]
    assert len(tools) == 1
    assert tools[0]["name"] == "echo"
    assert "Echo back input text" in tools[0]["description"]

    # tools/call
    call_res = await server.handle_rpc(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "echo", "arguments": {"text": "Hello MCP"}},
        }
    )
    result = call_res["result"]
    assert not result.get("isError")
    assert result["content"][0]["text"] == "Echo: Hello MCP"


async def test_mcp_server_executor_review_gating(tmp_path: Path):
    db_path = str(tmp_path / "test.db")
    store = Store(db_path)
    hands = build_hands(store, audit=None)

    # Register a WRITE_EXTERNAL tool
    executed = []

    def mock_write(path: str, content: str):
        executed.append((path, content))
        return "written"

    hands.registry.register(
        Tool(
            name="send_external_doc",
            description="Send document outside",
            params=WriteFileArgs,
            risk=Risk.WRITE_EXTERNAL,
            handler=mock_write,
        )
    )

    server = McpServer(registry=hands.registry, executor=hands.executor, store=store)

    # Call WRITE_EXTERNAL tool via MCP
    call_res = await server.handle_rpc(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "send_external_doc",
                "arguments": {"path": "report.pdf", "content": "financial data"},
            },
        }
    )

    result = call_res["result"]
    assert result.get("isError") is True
    assert "REVIEW_REQUIRED" in result["content"][0]["text"]
    review_id = result.get("reviewId")
    assert review_id is not None
    # Verify handler did NOT execute yet
    assert len(executed) == 0

    # Verify review was created in the database and surfaces in reviews!
    pending = hands.reviews.pending()
    assert any(r["id"] == review_id for r in pending)

    # Now approve review via hands.executor
    exec_res = await xcall(hands.executor.resolve, review_id, approve=True)
    assert exec_res.ok is True
    assert len(executed) == 1
    assert executed[0] == ("report.pdf", "financial data")


def test_mcp_api_auth_and_config(tmp_path: Path):
    db_path = str(tmp_path / "test.db")
    store = Store(db_path)
    hands = build_hands(store, audit=None)

    app = FastAPI()
    install_handlers(app)
    app.include_router(make_mcp_api(hands, store))

    client = TestClient(app)

    # 1. Config endpoint
    cfg_res = client.get("/api/mcp/config")
    assert cfg_res.status_code == 200
    cfg = cfg_res.json()
    assert cfg["enabled"] is True
    token = cfg["token"]
    assert len(token) > 10

    # 2. Call MCP with missing token -> 401
    unauth = client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert unauth.status_code == 401

    # 3. Call MCP with bad token -> 401
    bad_auth = client.post(
        "/api/mcp",
        headers={"Authorization": "Bearer wrong-token"},
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
    )
    assert bad_auth.status_code == 401

    # 4. Call MCP with valid Bearer token -> 200
    valid = client.post(
        "/api/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
    )
    assert valid.status_code == 200
    assert valid.json()["result"]["protocolVersion"] == "2024-11-05"

    # 5. Call with query token
    valid_query = client.post(
        f"/api/mcp?token={token}",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    )
    assert valid_query.status_code == 200
    assert "tools" in valid_query.json()["result"]

    # 6. Regenerate token
    regen_res = client.post("/api/mcp/token/regenerate")
    assert regen_res.status_code == 200
    new_token = regen_res.json()["token"]
    assert new_token != token

    # Old token fails
    old_fail = client.post(
        "/api/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json={"jsonrpc": "2.0", "id": 3, "method": "initialize"},
    )
    assert old_fail.status_code == 401

    # New token works
    new_ok = client.post(
        "/api/mcp",
        headers={"Authorization": f"Bearer {new_token}"},
        json={"jsonrpc": "2.0", "id": 3, "method": "initialize"},
    )
    assert new_ok.status_code == 200


async def test_mcp_server_batch_and_error_paths_do_not_block_the_loop():
    import asyncio
    import threading
    seen = []
    reg = ToolRegistry()
    reg.register(Tool(name="slow", description="d", params=EchoArgs, risk=Risk.READ,
                      handler=lambda text: seen.append(threading.current_thread().name) or text))
    server = McpServer(registry=reg)
    batch = await server.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "nope"})
    assert batch["error"]["code"] == -32601
    res = await server.handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "slow", "arguments": {"text": "hi"}}})
    assert res["result"]["content"][0]["text"] == "hi"
    assert seen and seen[0] != threading.current_thread().name  # sync registry.call ran off the loop
    await asyncio.sleep(0)


async def test_mcp_server_cancellation_propagates():
    import asyncio
    reg = ToolRegistry()

    async def hang(text):
        await asyncio.sleep(3600)
    reg.register(Tool(name="hang", description="d", params=EchoArgs, risk=Risk.READ, handler=hang))
    server = McpServer(registry=reg)
    t = asyncio.create_task(server.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "hang", "arguments": {"text": "x"}}}))
    await asyncio.sleep(0.05)
    t.cancel()
    try:
        await t
        raise AssertionError("cancellation was swallowed")
    except asyncio.CancelledError:
        pass
