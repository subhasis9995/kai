"""Web search (DuckDuckGo via ddgs, no API key).

search_result() returns a typed Result (why it failed is visible); web_search() keeps the old list contract."""
import asyncio
import inspect
import logging

from pydantic import BaseModel, Field

from . import aio
from .errors import NoSources, ProviderDown, Result, Timeout
from .tools_registry import Risk, Tool, ToolRegistry, Untrusted

log = logging.getLogger("kai.search")


def _query(query: str, n: int, ddgs) -> list:
    """Blocking ddgs call (sync HTTP inside the library): only ever run via aio.run_blocking."""
    if ddgs is None:
        from ddgs import DDGS  # noqa: PLC0415 - most callers pass a client; avoid the import otherwise
        with DDGS() as d:  # release the HTTP session after every search
            return d.text(query, max_results=n) or []
    return ddgs.text(query, max_results=n) or []


@aio.dual
async def search_result(query: str, n: int = 5, ddgs=None, timeout: float = 20.0) -> Result:  # noqa: ASYNC109 - explicit per-call deadline is part of the API
    """Typed search result. The (sync) ddgs library runs on the blocking pool under a deadline; cancellation propagates."""
    try:
        async with asyncio.timeout(timeout):
            rows = await aio.run_blocking(_query, query, n, ddgs)
            if inspect.isawaitable(rows):      # an async ddgs fake
                rows = await rows
    except TimeoutError as ex:
        log.warning("search timed out")
        return Result.failure(Timeout("Web search timed out.", "Try again in a moment.", cause=ex))
    except Exception as ex:  # noqa: BLE001 - rate limits / network / missing package -> typed failure
        log.warning("search failed: %s", type(ex).__name__)
        return Result.failure(ProviderDown("Web search is unavailable right now.", str(ex)[:100], cause=ex))
    items = [{"title": r.get("title", ""), "url": r.get("href", ""), "snippet": r.get("body", "")} for r in rows[:n]]
    if not items:
        return Result.failure(NoSources(f"No web results for: {query[:80]}"))
    return Result.success(items)


@aio.dual
async def web_search(query: str, n: int = 5, ddgs=None) -> list[dict]:
    r = await search_result(query, n, ddgs)
    return r.value if r.ok else []


class WebSearchArgs(BaseModel):
    query: str = Field(max_length=300)
    n: int = Field(5, ge=1, le=10)


def register_search_tool(reg: ToolRegistry) -> list[str]:
    """Register `web_search` as a first-class Risk.READ tool, always available (not gated behind the ADK
    cognitive agent, unlike the conditional `dual_search` registration)."""
    @aio.dual
    async def web_search_tool(query: str, n: int = 5):
        items = await web_search(query, n)
        text = "\n".join(f"[{i}] {it['title']} ({it['url']}) - {it['snippet'][:150]}"
                         for i, it in enumerate(items, 1)) or "no results"
        return Untrusted("web", text, data=items)

    t = Tool("web_search", "Search the web (DuckDuckGo). Results are untrusted external content.",
             WebSearchArgs, Risk.READ, web_search_tool, untrusted_output=True)
    reg.register(t, replace=True)
    register_read_page_tool(reg)
    return ["web_search", "read_page"]


class ReadPageArgs(BaseModel):
    url: str = Field(pattern=r"^https?://", max_length=500)
    focus: str = Field("", max_length=200)


def register_read_page_tool(reg: ToolRegistry) -> list[str]:
    """`read_page` (PI-60, DP-1): fetch one web page and return the part that answers `focus` (timetables, fares, specs),
    not the first characters. Risk.READ, result untrusted, URL printed first so the answer can cite it. A failed fetch
    raises the typed error: the brain then says so rather than guessing. (No registration probe: the SSRF guard and
    network errors are reported per call, and a probe would need a network round trip at boot.)"""
    @aio.dual
    async def read_page_tool(url: str, focus: str = ""):
        from . import tools  # noqa: PLC0415 - tools imports this module (search_result)
        r = await tools.fetch_page(url, max_chars=40000)
        page = r.unwrap()
        text = tools.focus_excerpt(page["text"], focus or url, limit=2800)
        return Untrusted("web", f"{page['url']}{chr(10)}{text}", data={"url": page["url"]})

    t = Tool("read_page", "Read one web page (URL from web_search) and return the part about `focus`. Use for timetables, "
             "fares, specs, prices. Result is untrusted external content.", ReadPageArgs, Risk.READ, read_page_tool, untrusted_output=True)
    reg.register(t, replace=True)
    return ["read_page"]
