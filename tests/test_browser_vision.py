"""BF-V1: `look_at_page` sends a screenshot to Claude, returns text, ledgers the call, and only exists when it can really work."""

import pytest

from kai.browser.tools import register_browser_tools
from kai.browser.vision import PageVision
from kai.tools_registry import ToolRegistry


class Mgr:
    def __init__(self, root):
        self.root, self.headless, self.sessions = root, True, {}

    async def screenshot(self, sid, fmt="png", quality=60):
        return b"\x89PNG fake"

    def default_session(self):
        return "s1"


class Claude:
    def __init__(self):
        self.calls = []

    async def ask_usage(self, kind, prompt, *, image_dir=None):
        self.calls.append((kind, prompt, image_dir))
        return "Search box 'Search Amazon' at the top; cookie banner in the way.", {"in": 900, "out": 40, "cost": 0.02, "model": "m"}


class Ledger:
    def __init__(self):
        self.rows = []

    def record(self, *a, **k):
        self.rows.append((a, k))


@pytest.mark.asyncio
async def test_look_saves_the_shot_asks_claude_in_that_folder_and_ledgers_it(tmp_path):
    c, led = Claude(), Ledger()
    out = await PageVision(c, led, Mgr(tmp_path)).look("s1", "where is the search box?")
    kind, prompt, folder = c.calls[0]
    assert kind == "vision" and "where is the search box?" in prompt and folder == str(tmp_path / "screens")
    assert prompt.split("The file ")[1].split(" ")[0] in [p.name for p in (tmp_path / "screens").iterdir()]
    assert "Search box" in out
    (a, k), = led.rows
    assert a[0] == "claude" and a[2] == "vision" and k["external"] is True and k["feature"] == "browser" and k["cost_usd"] == 0.02


def test_the_tool_exists_only_when_vision_is_wired(tmp_path):
    with_v, without = ToolRegistry(), ToolRegistry()
    register_browser_tools(with_v, Mgr(tmp_path), vision=PageVision(Claude(), Ledger(), Mgr(tmp_path)))
    register_browser_tools(without, Mgr(tmp_path))
    assert with_v.has("look_at_page") and not without.has("look_at_page")   # never a tool that cannot do its job


def test_its_answer_is_untrusted_page_derived_text(tmp_path):
    reg = ToolRegistry()
    register_browser_tools(reg, Mgr(tmp_path), vision=PageVision(Claude(), Ledger(), Mgr(tmp_path)))
    t = reg.get("look_at_page")
    assert t.untrusted_output is True
