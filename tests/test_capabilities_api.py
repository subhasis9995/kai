"""C-T3 / C-U8: GET /api/health/capabilities reports why a tool was not registered."""
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.errors import install_handlers
from kai.health_api import make_health_api
from kai.tools_registry import ToolRegistry


def mk(hands):
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_health_api(hands))
    return TestClient(app)


def test_reports_empty_when_nothing_degraded():
    reg = ToolRegistry()
    c = mk(SimpleNamespace(registry=reg))
    assert c.get("/api/health/capabilities").json() == {"degraded": {}}


def test_reports_degraded_reasons():
    reg = ToolRegistry()
    reg.register(_mk_tool("image_generate"), probe=lambda: False, degraded_reason="no image backend configured")
    c = mk(SimpleNamespace(registry=reg))
    assert c.get("/api/health/capabilities").json() == {"degraded": {"image_generate": "no image backend configured"}}


def test_handles_hands_being_none():
    c = mk(None)
    assert c.get("/api/health/capabilities").json() == {"degraded": {}}


def _mk_tool(name):
    from pydantic import BaseModel

    from kai.tools_registry import Risk, Tool

    class Empty(BaseModel):
        pass

    return Tool(name, "test tool", Empty, Risk.WRITE_LOCAL, lambda: "ok")
