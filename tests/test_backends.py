import asyncio
import sys
from pathlib import Path

import httpx
import pytest

from kai.backends import (
    AgentInput,
    AgUiBackend,
    BackendRegistry,
    ClaudeCliBackend,
    LadderAdkBackend,
)
from kai.store import Store


async def test_ladder_adk_backend_mock():
    class FakeLadder:
        def answer_stream(self, query):
            yield {"type": "text", "delta": f"Answer to {query}"}

    ladder = FakeLadder()
    backend = LadderAdkBackend(ladder=ladder)
    assert backend.id == "ladder+adk"

    inp = AgentInput(text="What is 2+2?", session_id="test-session")
    events = [e async for e in backend.run(inp)]
    assert any(e.get("type") == "state" and e.get("status") == "thinking" for e in events)
    assert any(e.get("type") == "text" and "Answer to What is 2+2?" in e.get("delta") for e in events)


def test_ag_ui_bidirectional_translation():
    # AG-UI to Kai
    ag_msg = {"type": "TextMessage", "content": "Hello from AG-UI"}
    ka_msg = AgUiBackend.ag_ui_to_kai(ag_msg)
    assert ka_msg == {"type": "text", "delta": "Hello from AG-UI"}

    ag_action = {"type": "ActionExecution", "actionName": "calculator", "arguments": {"a": 2, "b": 3}}
    ka_action = AgUiBackend.ag_ui_to_kai(ag_action)
    assert ka_action == {"type": "tool_start", "tool": "calculator", "args": {"a": 2, "b": 3}}

    ag_res = {"type": "ActionResponse", "actionName": "calculator", "result": 5}
    ka_res = AgUiBackend.ag_ui_to_kai(ag_res)
    assert ka_res == {"type": "tool_result", "tool": "calculator", "result": "5"}

    # Kai to AG-UI
    k_text = {"type": "text", "delta": "Reply chunk"}
    a_text = AgUiBackend.kai_to_ag_ui(k_text)
    assert a_text == {"type": "TextMessage", "content": "Reply chunk"}

    k_tool = {"type": "tool_start", "tool": "search", "args": {"q": "news"}}
    a_tool = AgUiBackend.kai_to_ag_ui(k_tool)
    assert a_tool == {"type": "ActionExecution", "actionName": "search", "arguments": {"q": "news"}}


async def test_ag_ui_streaming():
    sse_body = (
        'data: {"type": "StateUpdate", "status": "planning"}\n\n'
        'data: {"type": "TextMessage", "content": "Analyzing request..."}\n\n'
        'data: {"type": "RunFinished", "content": "Done"}\n\n'
    )

    def mock_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=sse_body, headers={"content-type": "text/event-stream"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(mock_handler))
    backend = AgUiBackend(url="http://ag-ui.local/stream", http_client=client)

    inp = AgentInput(text="Process data", session_id="sess-1")
    events = [e async for e in backend.run(inp)]
    assert len(events) == 3
    assert events[0] == {"type": "state", "status": "planning"}
    assert events[1] == {"type": "text", "delta": "Analyzing request..."}
    assert events[2] == {"type": "final", "content": "Done"}


async def test_claude_cli_backend_fallback():
    # Calling with nonexistent command yields formatted error event without crashing
    backend = ClaudeCliBackend(command=["nonexistent_claude_exe_xyz"])
    inp = AgentInput(text="Hello Claude", session_id="sess-2")
    events = [e async for e in backend.run(inp)]
    assert any(e.get("type") == "error" for e in events)


def test_backend_registry(tmp_path: Path):
    store = Store(str(tmp_path / "test.db"))
    reg = BackendRegistry(store)

    ladder_b = LadderAdkBackend()
    claude_b = ClaudeCliBackend()
    ag_ui_b = AgUiBackend("http://localhost:3000/stream")

    reg.register(ladder_b)
    reg.register(claude_b)
    reg.register(ag_ui_b)

    # Initial active is ladder+adk
    assert reg.get_active_id() == "ladder+adk"
    assert reg.get_active() == ladder_b

    # List backends
    blist = reg.list()
    assert len(blist) == 3
    assert any(b["id"] == "ladder+adk" and b["active"] is True for b in blist)

    # Switch active backend
    reg.set_active_id("ag-ui-adapter")
    assert reg.get_active_id() == "ag-ui-adapter"
    assert reg.get_active() == ag_ui_b

    # Verify persistence in store
    reg2 = BackendRegistry(store)
    reg2.register(ladder_b)
    reg2.register(ag_ui_b)
    assert reg2.get_active_id() == "ag-ui-adapter"


async def test_ladder_sync_stream_runs_off_loop_and_is_closed_when_consumer_stops():
    import threading
    state = {"threads": set(), "closed": False}

    class FakeLadder:
        def answer_stream(self, query):
            try:
                for i in range(100):
                    state["threads"].add(threading.current_thread().name)
                    yield f"c{i}"
            finally:
                state["closed"] = True

    g = LadderAdkBackend(ladder=FakeLadder()).run(AgentInput(text="q", session_id="s"))
    seen = []
    async for ev in g:
        seen.append(ev)
        if len(seen) == 3:
            break
    await g.aclose()
    assert state["closed"] is True and threading.current_thread().name not in state["threads"]


CLI_SCRIPT = """
import sys, time
mode = sys.argv[1]
if mode == "ok":
    print("line one", flush=True); print("line two", flush=True)
elif mode == "fail":
    sys.stderr.write("bad things"); sys.exit(2)
elif mode == "hang":
    print("started", flush=True); time.sleep(60)
"""


def _cli(tmp_path, mode, timeout=30.0):
    script = tmp_path / "fake_claude.py"
    script.write_text(CLI_SCRIPT, encoding="utf-8")
    return ClaudeCliBackend(command=[sys.executable, str(script)], timeout=timeout), mode


async def test_claude_cli_streams_lines_then_idle(tmp_path):
    b, mode = _cli(tmp_path, "ok")
    b.command.append("ok")
    events = [e async for e in b.run(AgentInput(text="ignored-prompt", session_id="s"))]
    assert [e["delta"].strip() for e in events if e["type"] == "text"] == ["line one", "line two"]
    assert events[-1] == {"type": "state", "status": "idle"}


async def test_claude_cli_nonzero_exit_reports_stderr(tmp_path):
    b, _ = _cli(tmp_path, "fail")
    b.command.append("fail")
    events = [e async for e in b.run(AgentInput(text="x", session_id="s"))]
    err = [e for e in events if e["type"] == "error"]
    assert err and "exited with 2" in err[0]["error"] and "bad things" in err[0]["error"]


def _alive(pid):
    import psutil
    try:
        return psutil.Process(pid).is_running() and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


async def test_claude_cli_timeout_kills_child(tmp_path, monkeypatch):
    import psutil
    b, _ = _cli(tmp_path, "hang", timeout=0.6)
    b.command.append("hang")
    me = psutil.Process()
    before = {c.pid for c in me.children(recursive=True)}
    events = [e async for e in b.run(AgentInput(text="x", session_id="s"))]
    assert any(e["type"] == "error" and "timed out" in e["error"] for e in events)
    assert events[-1] == {"type": "state", "status": "idle"}
    leaked = [c for c in me.children(recursive=True) if c.pid not in before and c.is_running() and c.status() != psutil.STATUS_ZOMBIE]
    assert leaked == []


async def test_claude_cli_consumer_close_kills_child(tmp_path):
    import psutil
    b, _ = _cli(tmp_path, "hang")
    b.command.append("hang")
    me = psutil.Process()
    before = {c.pid for c in me.children(recursive=True)}
    g = b.run(AgentInput(text="x", session_id="s"))
    async for ev in g:
        if ev.get("type") == "text":
            break  # got "started": walk away mid-stream
    await g.aclose()
    leaked = [c for c in me.children(recursive=True) if c.pid not in before and c.is_running() and c.status() != psutil.STATUS_ZOMBIE]
    assert leaked == []


async def test_claude_cli_task_cancellation_kills_child(tmp_path):
    import psutil
    b, _ = _cli(tmp_path, "hang")
    b.command.append("hang")
    me = psutil.Process()
    before = {c.pid for c in me.children(recursive=True)}
    started = asyncio.Event()

    async def consume():
        async for ev in b.run(AgentInput(text="x", session_id="s")):
            if ev.get("type") == "text":
                started.set()
    t = asyncio.create_task(consume())
    await asyncio.wait_for(started.wait(), 10)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    leaked = [c for c in me.children(recursive=True) if c.pid not in before and c.is_running() and c.status() != psutil.STATUS_ZOMBIE]
    assert leaked == []


async def test_ag_ui_http_error_becomes_error_event_and_stream_closes():
    def handler(request):
        return httpx.Response(500, text="boom")
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    events = [e async for e in AgUiBackend(url="http://x.local/s", http_client=client).run(AgentInput(text="q", session_id="s"))]
    assert events and events[-1]["type"] == "error" and "AG-UI adapter error" in events[-1]["error"]
    await client.aclose()


async def test_ag_ui_timeout_becomes_error_event():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    events = [e async for e in AgUiBackend(url="http://x.local/s", http_client=client).run(AgentInput(text="q", session_id="s"))]
    assert events[-1]["type"] == "error"
    await client.aclose()


async def test_ag_ui_uses_shared_net_client_by_default(monkeypatch):
    from kai import net

    def handler(request):
        return httpx.Response(200, text='data: {"type": "Done", "content": "x"}\n')
    c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(net, "client", lambda: c)
    events = [e async for e in AgUiBackend(url="http://x.local/s").run(AgentInput(text="q", session_id="s"))]
    assert events == [{"type": "final", "content": "x"}]
    await c.aclose()
