import httpx
import pytest

from kai import tools
from kai.audit import Audit
from kai.store import Store

HTML = """<html><head><title>T</title><style>.x{}</style><script>evil()</script></head><body>
<nav>menu menu</nav><article><h1>Big News</h1><p>First paragraph with enough words to count as content here.</p>
<p>Second paragraph, also quite long, to be kept by the extractor for sure.</p></article>
<footer>copyright</footer></body></html>"""


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_extract_text_strips_noise():
    t = tools.extract_text(HTML)
    assert "Big News" in t and "First paragraph" in t
    assert "evil()" not in t and "menu menu" not in t and "copyright" not in t


async def test_fetch_page_ok_and_truncates():
    c = client(lambda r: httpx.Response(200, text=HTML, headers={"content-type": "text/html"}))
    r = await tools.fetch_page("https://example.com/a", client=c, max_chars=60)
    assert r.ok and len(r.value["text"]) <= 60 and r.value["url"] == "https://example.com/a"


@pytest.mark.parametrize("url", ["file:///etc/passwd", "http://localhost:8787/x", "http://127.0.0.1/x",
                                 "http://192.168.1.5/x", "http://169.254.169.254/latest", "ftp://x.com/a", "javascript:1"])
async def test_fetch_page_blocks_unsafe_urls(url):
    r = await tools.fetch_page(url, client=client(lambda r: httpx.Response(200, text="x")))
    assert not r.ok and r.error.code == "VALIDATION"


async def test_fetch_page_http_errors_are_typed():
    r = await tools.fetch_page("https://e.com", client=client(lambda r: httpx.Response(503)))
    assert not r.ok and r.error.code == "PROVIDER_DOWN"

    def boom(req):
        raise httpx.ReadTimeout("slow")
    assert (await tools.fetch_page("https://e.com", client=client(boom))).error.code == "TIMEOUT"
    r = await tools.fetch_page("https://e.com", client=client(lambda r: httpx.Response(200, content=b"\x00\x01", headers={"content-type": "application/pdf"})))
    assert not r.ok and r.error.code == "BAD_OUTPUT"


class FakeDDGS:
    def __init__(self, table):
        self.table = table

    def text(self, q, max_results=5):
        if self.table.get(q) == "boom":
            raise RuntimeError("limited")
        return self.table.get(q, [])


def row(t, u):
    return {"title": t, "href": u, "body": t + " body"}


async def test_multi_search_parallel_dedup_and_partial_failure():
    d = FakeDDGS({"a": [row("A1", "http://x/1"), row("A2", "http://x/2")], "b": [row("B1", "http://x/2"), row("B2", "http://x/3")], "c": "boom"})
    r = await tools.multi_search(["a", "b", "c"], n=5, ddgs=d)
    assert r.ok and [x["url"] for x in r.value] == ["http://x/1", "http://x/2", "http://x/3"]


async def test_multi_search_all_fail_is_typed():
    r = await tools.multi_search(["c"], ddgs=FakeDDGS({"c": "boom"}))
    assert not r.ok and r.error.code == "PROVIDER_DOWN"
    assert (await tools.multi_search(["zz"], ddgs=FakeDDGS({}))).error.code == "NO_SOURCES"


async def test_gather_evidence_fetches_top_pages_and_survives_failures():
    d = FakeDDGS({"q": [row("A", "https://a.com/1"), row("B", "https://b.com/2"), row("C", "https://c.com/3")]})

    def h(req):
        return httpx.Response(500) if "b.com" in str(req.url) else httpx.Response(200, text=HTML, headers={"content-type": "text/html"})

    ev = await tools.gather_evidence(["q"], client=client(h), ddgs=d, fetch_top=3)
    assert ev.ok and len(ev.value) == 3
    assert "First paragraph" in ev.value[0]["text"] and ev.value[1]["text"] == ev.value[1]["snippet"]


WEATHER_GEO = {"results": [{"name": "Kolkata", "latitude": 22.57, "longitude": 88.36, "country": "India"}]}
WEATHER_FC = {"current": {"temperature_2m": 31.2, "apparent_temperature": 36.0, "relative_humidity_2m": 78,
                          "weather_code": 61, "wind_speed_10m": 9.4},
              "daily": {"temperature_2m_max": [33.0], "temperature_2m_min": [27.0], "precipitation_probability_max": [80]}}


async def test_weather_ok_and_typed_failures():
    def h(req):
        u = str(req.url)
        return httpx.Response(200, json=WEATHER_GEO if "geocoding" in u else WEATHER_FC)
    w = await tools.weather("Kolkata", client=client(h))
    assert w.ok and w.value["temp_c"] == 31.2 and "rain" in w.value["summary"].lower() and w.value["max_c"] == 33.0
    r = await tools.weather("Nowhereville", client=client(lambda r: httpx.Response(200, json={})))
    assert not r.ok and r.error.code == "NOT_FOUND"
    assert not (await tools.weather("", client=client(h))).ok


async def test_audited_wrapper_records_names_not_values(tmp_path):
    au = Audit(Store(tmp_path / "d.db"))
    c = client(lambda r: httpx.Response(200, text=HTML, headers={"content-type": "text/html"}))
    await tools.fetch_page("https://example.com/secret-path?token=abc", client=c, audit=au)
    a = au.query(action="web.fetch")[0]
    assert a["target"] == "example.com" and "secret-path" not in str(a) and a["outcome"] == "ok"


async def test_gather_evidence_deadline_keeps_snippets_for_slow_pages():
    import asyncio
    d = FakeDDGS({"q": [row("Fast", "https://fast.com/1"), row("Slow", "https://slow.com/2")]})

    async def h(req):
        if "slow.com" in str(req.url):
            await asyncio.sleep(3)
        return httpx.Response(200, text=HTML, headers={"content-type": "text/html"})

    import time
    t0 = time.monotonic()
    ev = await tools.gather_evidence(["q"], client=client(h), ddgs=d, fetch_top=2, deadline=0.5)
    assert time.monotonic() - t0 < 2
    assert ev.ok and "First paragraph" in ev.value[0]["text"] and ev.value[1]["text"] == ev.value[1]["snippet"]


async def test_multi_search_uses_async_dual_and_falls_back_when_it_fails():
    class Dual:
        async def search(self, q):
            raise RuntimeError("down")
    d = FakeDDGS({"a": [row("A1", "http://x/1")]})
    r = await tools.multi_search(["a"], ddgs=d, dual=Dual())
    assert r.ok and r.value[0]["url"] == "http://x/1"


async def test_fetch_page_cancellation_propagates():
    import asyncio
    started = asyncio.Event()

    async def hang(req):
        started.set()
        await asyncio.sleep(30)
    t = asyncio.create_task(tools.fetch_page("https://example.com/a", client=client(hang)))
    await started.wait()
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t


async def test_weather_timeout_is_typed():
    def boom(req):
        raise httpx.ReadTimeout("x")
    assert (await tools.weather("Kolkata", client=client(boom))).error.code == "TIMEOUT"
