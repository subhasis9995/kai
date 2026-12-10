from kai.search import web_search


class FakeDDGS:
    def __init__(self, rows=None, boom=False):
        self.rows, self.boom = rows or [], boom

    def text(self, q, max_results=5):
        if self.boom:
            raise RuntimeError("rate limited")
        return self.rows[:max_results]


async def test_normalises_results():
    rows = [{"title": "T", "href": "http://a", "body": "B"}]
    assert await web_search("q", ddgs=FakeDDGS(rows)) == [{"title": "T", "url": "http://a", "snippet": "B"}]


async def test_failure_returns_empty_list():
    assert await web_search("q", ddgs=FakeDDGS(boom=True)) == []


async def test_limit():
    rows = [{"title": str(i), "href": "u", "body": "b"} for i in range(9)]
    assert len(await web_search("q", n=3, ddgs=FakeDDGS(rows))) == 3


async def test_error_mapping_and_timeout():
    import threading
    import time

    from kai.search import search_result
    r = await search_result("q", ddgs=FakeDDGS(boom=True))
    assert not r.ok and r.error.code == "PROVIDER_DOWN"
    assert (await search_result("q", ddgs=FakeDDGS([]))).error.code == "NO_SOURCES"
    gate = threading.Event()

    class Slow:
        def text(self, q, max_results=5):
            gate.wait(2)
            return []
    t0 = time.monotonic()
    r = await search_result("q", ddgs=Slow(), timeout=0.2)
    gate.set()
    assert r.error.code == "TIMEOUT" and time.monotonic() - t0 < 1.5


def test_sync_caller_still_works():
    assert web_search("q", ddgs=FakeDDGS([{"title": "T", "href": "u", "body": "b"}]))[0]["title"] == "T"
