import pytest

from kai.search import register_search_tool
from kai.tools_registry import Risk, ToolRegistry, Untrusted


@pytest.mark.asyncio
async def test_register_search_tool_adds_read_tool(monkeypatch):
    reg = ToolRegistry()
    register_search_tool(reg)
    tool = reg.get("web_search")
    assert tool.risk == Risk.READ
    assert tool.untrusted_output is True


@pytest.mark.asyncio
async def test_web_search_tool_wraps_results_as_untrusted(monkeypatch):
    reg = ToolRegistry()

    async def fake_web_search(query, n=5, ddgs=None):
        return [{"title": "Result", "url": "https://example.com", "snippet": "a snippet"}]

    monkeypatch.setattr("kai.search.web_search", fake_web_search)
    register_search_tool(reg)

    out = await reg.call("web_search", {"query": "test"})
    assert isinstance(out, Untrusted)
    assert out.source == "web"
    assert "Result" in out.text
    assert out.data[0]["url"] == "https://example.com"
