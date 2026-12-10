import asyncio
import json
import sys
import textwrap
from pathlib import Path

import pytest

from kai.mcp.client import (
    McpClient,
    McpServerConfig,
    create_dynamic_params_model,
    register_mcp_tools,
    unregister_mcp_tools,
)
from kai.mcp.manager import McpManager
from kai.store import Store
from kai.tools_registry import Risk, ToolRegistry, Untrusted

FAKE_MCP_SERVER_CODE = textwrap.dedent("""
import sys
import json

while True:
    line = sys.stdin.readline()
    if not line:
        break
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    mid = req.get("id")
    method = req.get("method")
    if method == "initialize":
        res = {"protocolVersion": "2024-11-05", "serverInfo": {"name": "fake-server", "version": "1.0"}}
    elif method == "notifications/initialized":
        continue
    elif method == "tools/list":
        res = {
            "tools": [
                {
                    "name": "echo",
                    "description": "Echo input message",
                    "inputSchema": {
                        "type": "object",
                        "properties": {"message": {"type": "string"}},
                        "required": ["message"],
                    },
                },
                {
                    "name": "add",
                    "description": "Add two numbers",
                    "inputSchema": {
                        "type": "object",
                        "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
                        "required": ["a", "b"],
                    },
                },
                {
                    "name": "fail",
                    "description": "Failing tool",
                    "inputSchema": {"type": "object", "properties": {}},
                },
            ]
        }
    elif method == "tools/call":
        params = req.get("params", {})
        tname = params.get("name")
        args = params.get("arguments", {})
        if tname == "echo":
            res = {"content": [{"type": "text", "text": f"Echo: {args.get('message')}"}]}
        elif tname == "add":
            res = {"content": [{"type": "text", "text": str(args.get("a", 0) + args.get("b", 0))}]}
        elif tname == "fail":
            res = {"isError": True, "content": [{"type": "text", "text": "Deliberate failure"}]}
        else:
            res = {"isError": True, "content": [{"type": "text", "text": f"Unknown tool {tname}"}]}
    else:
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}) + "\\n")
        sys.stdout.flush()
        continue

    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\\n")
    sys.stdout.flush()
""")


@pytest.fixture
def fake_server_script(tmp_path: Path) -> Path:
    script = tmp_path / "fake_mcp_server.py"
    script.write_text(FAKE_MCP_SERVER_CODE, encoding="utf-8")
    return script


def _alive(pid: int) -> bool:
    import psutil
    try:
        return psutil.Process(pid).is_running() and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


async def test_mcp_client_stdio_handshake_and_call(fake_server_script: Path):
    cfg = McpServerConfig(
        id="fake",
        name="Fake MCP",
        transport="stdio",
        command=[sys.executable, str(fake_server_script)],
        read_only=False,
        default_risk=Risk.WRITE_EXTERNAL,
    )
    client = McpClient(cfg)
    try:
        await client.connect()
        assert client.is_connected
        assert client.server_info.get("protocolVersion") == "2024-11-05"

        tools = await client.list_tools()
        names = [t["name"] for t in tools]
        assert "echo" in names
        assert "add" in names
        assert "fail" in names

        res_echo = await client.call_tool("echo", {"message": "hello world"})
        assert isinstance(res_echo, Untrusted)
        assert res_echo.text == "Echo: hello world"
        assert res_echo.source == "mcp:fake:echo"

        res_add = await client.call_tool("add", {"a": 20, "b": 22})
        assert isinstance(res_add, Untrusted)
        assert res_add.text == "42"

        res_fail = await client.call_tool("fail", {})
        assert isinstance(res_fail, Untrusted)
        assert "[MCP Tool Error]" in res_fail.text
        assert "Deliberate failure" in res_fail.text
    finally:
        pid = client._proc.pid if client._proc else None
        await client.close()
        assert not client.is_connected
        assert pid is None or not _alive(pid)  # child killed AND reaped
        assert client._sup.running == []  # reader/drain tasks gone


async def test_mcp_concurrent_calls_are_demultiplexed(fake_server_script: Path):
    client = McpClient(McpServerConfig(id="c", name="c", command=[sys.executable, str(fake_server_script)]))
    try:
        await client.connect()
        res = await asyncio.gather(*[client.call_tool("add", {"a": i, "b": 1}) for i in range(10)])
        assert [r.text for r in res] == [str(i + 1) for i in range(10)]
    finally:
        await client.close()


async def test_mcp_tool_registration_and_allowlist(fake_server_script: Path):
    reg = ToolRegistry()
    cfg = McpServerConfig(
        id="math_srv",
        name="Math Srv",
        transport="stdio",
        command=[sys.executable, str(fake_server_script)],
        read_only=True,
        allowed_tools=["add"],  # allowlist only add
    )
    client = McpClient(cfg)
    try:
        names = await register_mcp_tools(client, reg)
        assert names == ["mcp_math_srv_add"]
        assert not reg.has("mcp_math_srv_echo")

        tool = reg.get("mcp_math_srv_add")
        assert tool is not None
        assert tool.risk == Risk.READ  # read_only flag forced READ risk
        assert tool.untrusted_output is True

        # Call through registry from a plain thread (how the executor still calls handlers): dual bridge
        out = await asyncio.to_thread(reg.call, "mcp_math_srv_add", {"a": 15, "b": 27})
        assert isinstance(out, Untrusted)
        assert out.text == "42"

        unregister_mcp_tools("math_srv", reg)
        assert not reg.has("mcp_math_srv_add")
    finally:
        await client.close()


def test_mcp_dynamic_model():
    schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "limit": {"type": "integer"},
            "exact": {"type": "boolean"},
        },
        "required": ["query"],
    }
    model = create_dynamic_params_model("test_tool", schema)
    inst = model(query="search terms", limit=5)
    assert inst.query == "search terms"
    assert inst.limit == 5
    assert inst.exact is None

    with pytest.raises(Exception):
        model(limit=5)


async def test_mcp_manager_crud(tmp_path: Path, fake_server_script: Path):
    store = Store(str(tmp_path / "test.db"))
    reg = ToolRegistry()
    mgr = McpManager(store, reg)

    cfg_data = {
        "id": "test_mcp",
        "name": "Test Server",
        "transport": "stdio",
        "command": [sys.executable, str(fake_server_script)],
        "read_only": False,
        "default_risk": "WRITE_EXTERNAL",
        "enabled": True,
    }
    await mgr.add_server(cfg_data)

    servers = mgr.list_servers()
    assert len(servers) == 1
    assert servers[0]["id"] == "test_mcp"
    assert servers[0]["connected"] is True
    assert servers[0]["tool_count"] == 3
    assert reg.has("mcp_test_mcp_echo")
    pid = mgr._clients["test_mcp"]._proc.pid

    test_res = await mgr.test_server(cfg_data)
    assert test_res["ok"] is True
    assert test_res["tool_count"] == 3

    await mgr.update_server("test_mcp", {"enabled": False})
    servers = mgr.list_servers()
    assert servers[0]["connected"] is False
    assert not reg.has("mcp_test_mcp_echo")
    assert not _alive(pid)  # disabling reaped the child

    await mgr.update_server("test_mcp", {"enabled": True})
    assert reg.has("mcp_test_mcp_echo")

    await mgr.remove_server("test_mcp")
    assert len(mgr.list_servers()) == 0
    assert not reg.has("mcp_test_mcp_echo")

    await mgr.stop()


async def test_mcp_manager_stop_kills_every_child(tmp_path: Path, fake_server_script: Path):
    store = Store(str(tmp_path / "test.db"))
    mgr = McpManager(store, ToolRegistry())
    for i in range(2):
        await mgr.add_server({"id": f"s{i}", "name": f"s{i}", "command": [sys.executable, str(fake_server_script)]})
    pids = [c._proc.pid for c in mgr._clients.values()]
    assert len(pids) == 2 and all(_alive(p) for p in pids)
    await mgr.stop()
    assert not any(_alive(p) for p in pids) and mgr._clients == {}


def test_mcp_manager_stop_is_callable_from_sync_code(tmp_path: Path, fake_server_script: Path):
    """services.py shutdown/start still call the manager from plain threads (aio.dual bridge)."""
    store = Store(str(tmp_path / "test.db"))
    mgr = McpManager(store, ToolRegistry())
    store.set_setting("mcp_servers", [{"id": "d", "name": "d", "command": [sys.executable, str(fake_server_script)], "enabled": True}])
    mgr.start()
    assert mgr.list_servers()[0]["connected"] is True
    pid = mgr._clients["d"]._proc.pid
    mgr.stop()
    assert not _alive(pid)


async def test_mcp_client_http_transport():
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        data = json.loads(request.content.decode("utf-8"))
        method = data.get("method")
        mid = data.get("id")

        if method == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": mid,
                                             "result": {"protocolVersion": "2024-11-05", "serverInfo": {"name": "http-mcp"}}})
        elif method == "notifications/initialized":
            return httpx.Response(204)
        elif method == "tools/list":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": mid, "result": {"tools": [
                {"name": "ping", "description": "Ping test", "inputSchema": {"type": "object", "properties": {}}}]}})
        elif method == "tools/call":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": "pong"}]}})
        return httpx.Response(404)

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    cfg = McpServerConfig(id="remote", name="Remote MCP", transport="http", url="http://mock-mcp.local/rpc")
    client = McpClient(cfg, http_client=http_client)
    try:
        await client.connect()
        assert client.is_connected
        tools = await client.list_tools()
        assert len(tools) == 1
        assert tools[0]["name"] == "ping"

        res = await client.call_tool("ping", {})
        assert isinstance(res, Untrusted)
        assert res.text == "pong"
    finally:
        await client.close()
        await http_client.aclose()


async def test_mcp_client_http_timeout():
    import httpx

    from kai.errors import Timeout

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("mock request timed out")

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler))
    cfg = McpServerConfig(id="timeout_srv", name="Timeout MCP", transport="http", url="http://timeout.local/rpc")
    client = McpClient(cfg, http_client=http_client)
    with pytest.raises(Timeout) as ei:
        await client.connect()
    assert ei.value.retryable is True
    assert not client.is_connected
    await http_client.aclose()


async def test_mcp_client_http_error_is_external_service_error():
    import httpx

    from kai.errors import ExternalServiceError

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    client = McpClient(McpServerConfig(id="e", name="e", transport="http", url="http://e.local/rpc"), http_client=http_client)
    with pytest.raises(ExternalServiceError):
        await client.connect()
    await http_client.aclose()


HANG_SERVER = textwrap.dedent("""
import sys, json, time
for line in sys.stdin:
    req = json.loads(line)
    if req.get("method") == "initialize":
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {}}) + "\\n"); sys.stdout.flush()
    elif req.get("method") == "tools/call":
        time.sleep(60)   # never answers
""")

DIE_ONCE_SERVER = textwrap.dedent("""
import sys, json, os
marker = sys.argv[1]
for line in sys.stdin:
    req = json.loads(line)
    m = req.get("method")
    if m == "initialize":
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {}}) + "\\n"); sys.stdout.flush()
    elif m == "tools/call":
        if not os.path.exists(marker):
            open(marker, "w").close()
            os._exit(3)     # crash mid-call the first time
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"content": [{"type": "text", "text": "alive"}]}}) + "\\n"); sys.stdout.flush()
""")


async def test_mcp_request_timeout_raises_timeout_and_close_still_reaps(tmp_path: Path):
    from kai.errors import Timeout
    script = tmp_path / "hang.py"
    script.write_text(HANG_SERVER, encoding="utf-8")
    # `timeout` bounds BOTH the connect handshake and the (deliberately hung) tool call below - 0.5s was
    # flaky under real process-spawn jitter (interpreter startup + a stdin/stdout round trip sometimes
    # exceeds it even with nothing wrong), so this uses the same order of magnitude as every other
    # subprocess-spawning test in this file (10-30s), not a hair-trigger deadline for the wrong thing.
    client = McpClient(McpServerConfig(id="h", name="h", command=[sys.executable, str(script)], timeout=5))
    await client.connect()
    pid = client._proc.pid
    with pytest.raises(Timeout):
        await client.call_tool("x", {})
    assert client._pending == {}  # the abandoned request did not leak a future
    await client.close()
    assert not _alive(pid)


async def test_mcp_cancelled_call_leaves_no_pending_and_child_is_reaped_on_close(tmp_path: Path):
    script = tmp_path / "hang.py"
    script.write_text(HANG_SERVER, encoding="utf-8")
    client = McpClient(McpServerConfig(id="h", name="h", command=[sys.executable, str(script)], timeout=30))
    await client.connect()
    pid = client._proc.pid
    t = asyncio.create_task(client.call_tool("x", {}))
    await asyncio.sleep(0.3)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    assert client._pending == {}
    await client.close()
    assert not _alive(pid) and client._sup.running == []


async def test_mcp_dead_child_fails_pending_then_restarts_under_budget(tmp_path: Path):
    from kai.errors import ExternalServiceError
    script = tmp_path / "die.py"
    script.write_text(DIE_ONCE_SERVER, encoding="utf-8")
    marker = tmp_path / "marker"
    client = McpClient(McpServerConfig(id="d", name="d", command=[sys.executable, str(script), str(marker)], timeout=10))
    try:
        await client.connect()
        with pytest.raises(ExternalServiceError):
            await client.call_tool("x", {})  # child dies mid-call: reader fails the pending future immediately
        res = await client.call_tool("x", {})  # next call restarts the child
        assert res.text == "alive" and client._restarts == 0  # budget reset after a success
    finally:
        await client.close()


async def test_mcp_restart_budget_is_bounded(tmp_path: Path):
    from kai.errors import ExternalServiceError
    script = tmp_path / "crash.py"
    script.write_text("import sys, json, os\nfor line in sys.stdin:\n    r = json.loads(line)\n    if r.get('method') == 'initialize':\n"
                      "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': r['id'], 'result': {}}) + '\\n'); sys.stdout.flush()\n"
                      "    elif r.get('method') == 'tools/call':\n        os._exit(1)\n", encoding="utf-8")
    client = McpClient(McpServerConfig(id="k", name="k", command=[sys.executable, str(script)], timeout=10), max_restarts=2)
    try:
        await client.connect()
        msgs = []
        for _ in range(5):
            with pytest.raises(ExternalServiceError) as ei:
                await client.call_tool("x", {})
            msgs.append(str(ei.value))
        assert any("restart budget" in m for m in msgs)
    finally:
        await client.close()


async def test_mcp_launch_failure_is_typed(tmp_path: Path):
    from kai.errors import ExternalServiceError
    client = McpClient(McpServerConfig(id="n", name="n", command=[str(tmp_path / "does-not-exist")]))
    with pytest.raises(ExternalServiceError):
        await client.connect()
    assert not client.is_connected and client._sup.running == []


async def test_mcp_client_used_from_another_loop_is_forwarded_home(fake_server_script: Path):
    """A client connected on one loop (e.g. the legacy sync bridge) is usable from another loop."""
    import threading
    client = McpClient(McpServerConfig(id="x", name="x", command=[sys.executable, str(fake_server_script)]))
    ready, done, loops = threading.Event(), threading.Event(), {}

    def home():
        async def main():
            loops["l"] = asyncio.get_running_loop()
            await client.connect()
            ready.set()
            while not done.is_set():
                await asyncio.sleep(0.02)
            await client.close()
        asyncio.run(main())

    t = threading.Thread(target=home)
    t.start()
    await asyncio.to_thread(ready.wait, 10)
    try:
        res = await client.call_tool("add", {"a": 1, "b": 2})
        assert res.text == "3"
    finally:
        done.set()
        await asyncio.to_thread(t.join, 10)
    assert not t.is_alive()
