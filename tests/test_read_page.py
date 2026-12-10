"""PI-60 / DP-1: `read_page` lets the brain read a page (timetables live on pages, not in 150-char snippets)."""
import pytest

from kai import freshness
from kai.errors import ProviderDown, Result
from kai.search import register_search_tool
from kai.tools_registry import Risk, ToolRegistry, Untrusted

PAGE = ("menu home login\n" * 40) + "12801 Purushottam Express departs Howrah 22:40 arrives Puri 06:30 duration 7h 50m fare Rs 395\n" + ("footer\n" * 40)


def _reg(monkeypatch, result):
    async def fake_fetch(url, **kw):
        fake_fetch.calls.append(url)
        return result
    fake_fetch.calls = []
    monkeypatch.setattr("kai.tools.fetch_page", fake_fetch)
    reg = ToolRegistry()
    register_search_tool(reg)
    return reg, fake_fetch


@pytest.mark.asyncio
async def test_read_page_is_a_read_untrusted_tool(monkeypatch):
    reg, _ = _reg(monkeypatch, Result.success({"url": "u", "text": "x"}))
    t = reg.get("read_page")
    assert t.risk == Risk.READ and t.untrusted_output is True


@pytest.mark.asyncio
async def test_read_page_focuses_on_the_question_and_cites_the_url(monkeypatch):
    big = PAGE * 4
    reg, fake = _reg(monkeypatch, Result.success({"url": "https://trains.example/howrah-puri", "text": big}))
    out = await reg.call("read_page", {"url": "https://trains.example/howrah-puri", "focus": "howrah puri train departs"})
    assert isinstance(out, Untrusted) and out.source == "web"
    assert "Purushottam" in out.text and len(out.text) <= 2900
    assert "https://trains.example/howrah-puri" in out.text           # so freshness.source_url can cite it
    assert freshness.source_url(["ACTION read_page {}", "RESULT " + out.text]) == "https://trains.example/howrah-puri"


@pytest.mark.asyncio
async def test_read_page_failure_is_reported_not_invented(monkeypatch):
    reg, _ = _reg(monkeypatch, Result.failure(ProviderDown("Could not reach the page.")))
    with pytest.raises(ProviderDown):
        await reg.call("read_page", {"url": "https://down.example/x"})


@pytest.mark.asyncio
async def test_read_page_rejects_non_http_urls(monkeypatch):
    reg, fake = _reg(monkeypatch, Result.success({"url": "u", "text": "x"}))
    with pytest.raises(Exception):  # noqa: B017 - schema validation error type is the registry's
        await reg.call("read_page", {"url": "file:///etc/passwd"})
    assert fake.calls == []
