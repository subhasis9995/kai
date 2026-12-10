"""PCH-01c: questions about the user's own PC reach the host_* tools (never the toolless ladder, never web-only plans)."""
import pytest
from pydantic import BaseModel

from kai.decompose import THINK_TOOLS
from kai.onebrain.brain import Brain
from kai.onebrain.catalog import Catalog
from kai.onebrain.request import Request
from kai.tools_registry import Risk, Tool, ToolRegistry
from kai.understand import Understanding


class A(BaseModel):
    command: str = ""


def _registry():
    reg = ToolRegistry()
    for name, risk in [("host_query", Risk.READ), ("host_shell", Risk.WRITE_LOCAL), ("host_fs_list", Risk.READ),
                       ("host_fs_delete", Risk.DESTRUCTIVE), ("web_search", Risk.READ), ("read_page", Risk.READ),
                       ("recall_memory", Risk.READ)]:
        reg.register(Tool(name, name, A, risk, lambda **k: "ok"))
    return reg


def u(intent="answer", size="direct", live=False):
    async def fn(ask, text, history, candidates=None):
        return Understanding(text, text, intent, size, live, "", "model")
    return fn


async def _nollm(kind, prompt):
    raise AssertionError("no model call expected")


@pytest.mark.parametrize("text,intent", [
    ("find my system RAM, hardware and GPU", "answer"),      # the reported case: a weak model reads it as general knowledge
    ("how much disk space do I have left", "personal"),
    ("empty my recycle bin", "action"),
    ("create a folder called projects on my desktop", "action"),
])
async def test_pc_requests_get_the_host_family(text, intent):
    b = Brain(_nollm, catalog=Catalog.build(_registry()), understand=u(intent))
    d = await b.decide(Request.from_text(text))
    assert d.shape == "loop", d.reason
    assert {"host_query", "host_shell", "host_fs_list", "host_fs_delete"} <= set(d.tools or [])


async def test_multi_part_pc_question_plans_with_read_only_host_tools():
    b = Brain(_nollm, catalog=Catalog.build(_registry()), understand=u("personal", "multi"))
    d = await b.decide(Request.from_text("find my system RAM, hardware and GPU"))
    assert d.shape == "decompose"
    assert "host_query" in d.tools and "host_shell" not in d.tools
    assert "host_query" in THINK_TOOLS


async def test_slash_pc_pins_the_family():
    b = Brain(_nollm, catalog=Catalog.build(_registry()))
    d = await b.decide(Request.from_text("/pc what GPU do I have"))
    assert d.shape == "loop" and "host_shell" in d.tools and "host_query" in d.tools
