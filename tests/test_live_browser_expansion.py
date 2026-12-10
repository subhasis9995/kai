"""LIVE acceptance for the Expansion browser work (PX-31). Opt-in: `pytest -m live tests/test_live_browser_expansion.py -s`.

Needs a real headless browser (Edge/Chrome) but NO model and NO money: it drives Kai's own tools against the local
fixture site, the way an external MCP client would. The external Claude Code half (`claude mcp add ...`) stays a manual
check in docs/eval/ACCEPTANCE.md."""
import json

import pytest

from kai.browser.fixtures import FixtureSite
from kai.browser.manager import BrowserManager
from kai.browser.replay import ReplayRecorder

pytestmark = pytest.mark.live
pytest.importorskip("playwright.async_api")


def test_two_parallel_isolated_runs_and_a_replay_that_shows_the_failing_step(tmp_path):
    site = FixtureSite().start()
    m = BrowserManager(tmp_path / "b", allow_hosts=["127.0.0.1"], max_active=2)
    try:
        a = m.open(site.base + "/cookie-set", isolated=True)["id"]
        b = m.open(site.base + "/cookie-get", isolated=True)["id"]
        assert "who=me" not in m.read(b)["text"]  # run B never sees run A's cookie
        rec = ReplayRecorder(m.root / "replays", m)
        rec.start("failed-run", a)
        rec.event("failed-run", {"step": 1, "tool": "browser_open", "status": "ok"})
        rec.event("failed-run", {"step": 2, "tool": "browser_click", "status": "error", "code": "NOT_FOUND",
                                 "target": {"role": "button", "name": "Buy"}})
        rec.stop("failed-run")
        tl = [json.loads(ln) for ln in (m.root / "replays" / "failed-run" / "timeline.jsonl").read_text().splitlines()]
        failing = [s for s in tl if s["status"] != "ok"]
        print(f"\nPX-31 replay: failing step = {failing[0]['step']} {failing[0]['tool']} {failing[0]['code']}")
        assert len(failing) == 1 and failing[0]["step"] == 2
    except Exception as e:  # noqa: BLE001
        if "No usable browser" in str(e):
            pytest.skip(str(e))
        raise
    finally:
        m.close_all()
        site.stop()


def test_external_mcp_client_drives_the_browser_over_real_http(tmp_path):
    """What `claude mcp add --transport http ...` does, minus the paid CLI: a real HTTP server, the real bearer token from
    `/api/mcp/preset/browser`, JSON-RPC initialize / tools/list / tools/call, a real browser, the real policy engine."""
    import socket
    import threading
    import time

    import httpx
    import uvicorn
    from fastapi import FastAPI

    from kai.browser.tools import register_browser_tools
    from kai.errors import install_handlers
    from kai.hands import build_hands
    from kai.mcp.server import make_mcp_api
    from kai.store import Store

    site = FixtureSite().start()
    m = BrowserManager(tmp_path / "b", allow_hosts=["127.0.0.1"])
    st = Store(tmp_path / "d.db")
    hands = build_hands(st, audit=None)
    register_browser_tools(hands.registry, m, hands.vault)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_mcp_api(hands, st))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(50):
            if server.started:
                break
            time.sleep(0.1)
        cfg = httpx.post(f"{base}/api/mcp/preset/browser", timeout=10).json()
        hdr = {"Authorization": f"Bearer {cfg['token']}"}
        assert cfg["claude_mcp_add"].startswith("claude mcp add --transport http")
        rpc = lambda i, method, params=None: httpx.post(f"{base}/api/mcp", headers=hdr, timeout=60,  # noqa: E731
                                                       json={"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}).json()
        assert httpx.post(f"{base}/api/mcp", json={"jsonrpc": "2.0", "id": 0, "method": "tools/list"}, timeout=10).status_code in (401, 403)
        assert rpc(1, "initialize")["result"]["serverInfo"]["name"] == "kai"
        names = {t["name"] for t in rpc(2, "tools/list")["result"]["tools"]}
        assert {"browser_open", "browser_snapshot", "browser_tab_new"} <= names
        assert not {"browser_evaluate_js", "browser_cookies_get", "browser_fill_secret", "browser_attach"} & names
        opened = rpc(3, "tools/call", {"name": "browser_open", "arguments": {"url": site.base + "/price"}})
        if opened["result"].get("isError") and "No usable browser" in opened["result"]["content"][0]["text"]:
            pytest.skip("no usable browser")
        assert not opened["result"].get("isError"), opened
        snap = rpc(4, "tools/call", {"name": "browser_snapshot", "arguments": {"mode": "tree"}})["result"]["content"][0]["text"]
        print(f"\nPX-31 MCP over HTTP: tools={len(names)} snapshot[tree]:\n{snap}")
        assert "Widget" in snap and "Add to cart" in snap
        hidden = rpc(5, "tools/call", {"name": "browser_evaluate_js", "arguments": {"expression": "1"}})["result"]
        assert hidden["isError"] is True and "not exposed" in hidden["content"][0]["text"]
        assert not rpc(6, "tools/call", {"name": "browser_close", "arguments": {}})["result"].get("isError")  # closes on the server's loop
    finally:
        server.should_exit = True
        th.join(timeout=10)
        site.stop()
