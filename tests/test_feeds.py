import asyncio
import datetime
import json

import httpx

from kai import feeds

NOW = datetime.datetime(2026, 9, 25, 6, 0, tzinfo=datetime.UTC)

RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>X</title>
<item><title>Parliament passes bill</title><link>https://a.com/1?utm_source=rss</link>
<pubDate>Thu, 25 Sep 2026 03:00:00 GMT</pubDate><description>&lt;p&gt;The House &lt;b&gt;passed&lt;/b&gt; it.&lt;/p&gt;</description></item>
<item><title>Old story</title><link>https://a.com/old</link><pubDate>Mon, 21 Sep 2026 03:00:00 GMT</pubDate></item>
<item><title>No date story</title><link>https://a.com/nodate</link></item>
</channel></rss>"""

ATOM = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>arXiv</title>
<entry><title>  Scaling laws for
   agents </title><id>http://arxiv.org/abs/2609.0001v1</id><link href="http://arxiv.org/abs/2609.0001v1"/>
<published>2026-09-24T18:00:00Z</published><summary>We study scaling.</summary></entry></feed>"""

HF = json.dumps([{"paper": {"id": "2609.111", "title": "Tiny Reasoners", "summary": "Small models reason.",
                            "publishedAt": "2026-09-24T10:00:00.000Z", "upvotes": 42}}])
HN = json.dumps({"hits": [{"title": "Show HN: local LLM box", "url": "https://x.dev/p", "objectID": "7", "points": 120,
                           "created_at": "2026-09-25T01:00:00.000Z"},
                          {"title": "Ask HN: tools?", "url": None, "objectID": "8", "points": 3,
                           "created_at": "2026-09-25T02:00:00.000Z"}]})


def client(routes):
    def h(req):
        u = str(req.url)
        for k, v in routes.items():
            if k in u:
                if isinstance(v, int):
                    return httpx.Response(v)
                if isinstance(v, Exception):
                    raise v
                return httpx.Response(200, text=v)
        return httpx.Response(404)
    return httpx.AsyncClient(transport=httpx.MockTransport(h))


def test_parse_rss_strips_html_and_normalises():
    items = feeds.parse_feed(RSS, "The Hindu")
    assert items[0]["title"] == "Parliament passes bill" and items[0]["summary"] == "The House passed it."
    assert items[0]["url"] == "https://a.com/1" and items[0]["source"] == "The Hindu"  # tracking params dropped
    assert items[0]["published"].startswith("2026-09-25T03:00")
    assert items[2]["published"] is None


def test_parse_atom_collapses_whitespace():
    it = feeds.parse_feed(ATOM, "arXiv")[0]
    assert it["title"] == "Scaling laws for agents" and it["url"] == "http://arxiv.org/abs/2609.0001v1"


def test_parse_json_sources():
    assert feeds.parse_hf_papers(HF, "HF")[0]["url"] == "https://huggingface.co/papers/2609.111"
    hn = feeds.parse_hn(HN, "HN")
    assert hn[0]["url"] == "https://x.dev/p" and hn[1]["url"] == "https://news.ycombinator.com/item?id=8"


async def test_garbage_is_typed_failure_not_crash():
    r = await feeds.fetch_source({"name": "bad", "url": "https://bad.example/f", "type": "rss"},
                           client({"bad.example": "<html>not xml"}))
    assert not r.ok and r.error.code == "BAD_OUTPUT"
    r = await feeds.fetch_source({"name": "d", "url": "https://down.example/f", "type": "rss"}, client({"down.example": 503}))
    assert r.error.code == "PROVIDER_DOWN"
    r = await feeds.fetch_source({"name": "t", "url": "https://slow.example/f", "type": "rss"},
                           client({"slow.example": httpx.ReadTimeout("x")}))
    assert r.error.code == "TIMEOUT"


async def test_oversized_feed_rejected():
    big = "<rss><channel>" + "<item><title>x</title></item>" * 200000 + "</channel></rss>"
    r = await feeds.fetch_source({"name": "big", "url": "https://big.example/f", "type": "rss"}, client({"big.example": big}))
    assert not r.ok


async def test_gather_dedupes_filters_old_and_reports_failures():
    dup = RSS.replace("Parliament passes bill", "Parliament passes the bill")
    c = client({"one.example": RSS, "two.example": dup, "dead.example": 500})
    srcs = [{"name": "One", "url": "https://one.example/f", "type": "rss"},
            {"name": "Two", "url": "https://two.example/f", "type": "rss"},
            {"name": "Dead", "url": "https://dead.example/f", "type": "rss"}]
    items, failures = await feeds.gather(srcs, client=c, now=NOW, max_age_hours=36)
    titles = [i["title"] for i in items]
    assert len(titles) == 2 and "Old story" not in titles  # near-duplicate merged, stale dropped
    assert "No date story" in titles and titles[0].startswith("Parliament")
    assert failures == [{"source": "Dead", "code": "PROVIDER_DOWN"}]
    assert {items[0]["source"]} <= {"One", "Two"} and items[0].get("also")  # other outlets listed


W = ['Rainfall breaks records', 'Bank merger announced', 'Cricket squad named', 'Metro line opens', 'Election dates set',
     'Solar tender awarded', 'Rupee gains against dollar', 'Court verdict on land', 'Festival crowd rules', 'Airport expansion plan'] * 2


async def test_per_source_cap():
    many = "<rss><channel>" + "".join(
        f"<item><title>{W[i]}</title><link>https://s/{i}</link>"
        f"<pubDate>Thu, 25 Sep 2026 0{i % 6}:00:00 GMT</pubDate></item>" for i in range(20)) + "</channel></rss>"
    items, _ = await feeds.gather([{"name": "S", "url": "https://s.example/f", "type": "rss"}], client=client({"s.example": many}),
                            now=NOW, per_source=5)
    assert len(items) == 5


def test_default_sources_cover_categories_and_city_template():
    src = feeds.sources_for("local", city="Kolkata", lang="en")
    assert any("Kolkata" in s["url"] for s in src)
    bn = feeds.sources_for("local", city="Kolkata", lang="bn")
    assert any("ceid=IN:bn" in s["url"] for s in bn)
    for cat in ("politics", "business", "tech", "ai"):
        assert feeds.sources_for(cat, city="Kolkata")
    assert feeds.sources_for("local", city="") == []  # no city set = no local feed
    assert {s["type"] for s in feeds.sources_for("ai")} >= {"rss", "arxiv", "hf_papers", "hn"}


async def test_gather_deadline_drops_a_hanging_source_but_keeps_the_rest():
    import time

    async def h(req):
        if "hang.example" in str(req.url):
            await asyncio.sleep(3)
        return httpx.Response(200, text=RSS)

    c = httpx.AsyncClient(transport=httpx.MockTransport(h))
    t0 = time.monotonic()
    items, failures = await feeds.gather([{"name": "Ok", "url": "https://ok.example/f", "type": "rss"},
                                    {"name": "Hang", "url": "https://hang.example/f", "type": "rss"}],
                                   client=c, now=NOW, deadline=0.5)
    assert time.monotonic() - t0 < 2 and items and failures == [{"source": "Hang", "code": "TIMEOUT"}]


def test_parse_feed_extracts_image_from_media_or_body():
    xml = ('<rss xmlns:media="http://search.yahoo.com/mrss/"><channel>'
           '<item><title>A</title><link>https://a.com/1</link><media:thumbnail url="https://img.example/a.jpg"/></item>'
           '<item><title>B</title><link>https://a.com/2</link><description>&lt;img src="https://img.example/b.png"&gt; text</description></item>'
           '<item><title>C</title><link>https://a.com/3</link><description>no image here</description></item>'
           '</channel></rss>')
    a, b, c = feeds.parse_feed(xml, "X")
    assert a["image"] == "https://img.example/a.jpg" and b["image"] == "https://img.example/b.png" and c["image"] == ""


async def test_gather_cancellation_propagates_and_stops_fetches():
    started = asyncio.Event()

    async def h(req):
        started.set()
        await asyncio.sleep(30)
        return httpx.Response(200, text=RSS)

    c = httpx.AsyncClient(transport=httpx.MockTransport(h))
    t = asyncio.create_task(feeds.gather([{"name": "S", "url": "https://s.example/f", "type": "rss"}], client=c, now=NOW))
    await started.wait()
    t.cancel()
    try:
        await t
    except asyncio.CancelledError:
        pass
    assert t.cancelled()


async def test_fetch_source_connect_error_maps_to_provider_down():
    r = await feeds.fetch_source({"name": "c", "url": "https://c.example/f"}, client({"c.example": httpx.ConnectError("x")}))
    assert r.error.code == "PROVIDER_DOWN"
