import logging

from kai.search import search_result, web_search


class Boom:
    def __init__(self, exc):
        self.exc = exc

    def text(self, q, max_results=5):
        raise self.exc


class Empty:
    def text(self, q, max_results=5):
        return []


async def test_search_failure_is_typed_and_logged(caplog):
    with caplog.at_level(logging.WARNING, logger="kai.search"):
        r = await search_result("q", ddgs=Boom(RuntimeError("rate limited")))
    assert not r.ok and r.error.code == "PROVIDER_DOWN" and r.error.retryable
    assert "search failed" in caplog.text


async def test_search_timeout_and_empty_have_reasons():
    assert (await search_result("q", ddgs=Boom(TimeoutError()))).error.code == "TIMEOUT"
    assert (await search_result("q", ddgs=Empty())).error.code == "NO_SOURCES"


async def test_legacy_wrapper_still_returns_list():
    assert await web_search("q", ddgs=Boom(RuntimeError("x"))) == []
