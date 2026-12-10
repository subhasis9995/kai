"""Article reading for the news brief (P46): full text + main image, safely, then a 2-3 line summary."""
import httpx
import pytest

from kai import articles
from kai.browser.egress import Guard

PAGE = """<html><head><title>Big bridge opens</title>
<meta property="og:image" content="/img/bridge.jpg"><meta property="og:description" content="A new bridge opened today.">
<style>p{color:red}</style><script>track()</script></head>
<body><nav><p>Home News Sport Subscribe now to our newsletter for daily updates</p></nav>
<article><h1>Big bridge opens</h1>
<p>The 4 km bridge across the river opened to traffic on Friday after nine years of construction and delays.</p>
<p>It cuts the journey between the two towns from 90 minutes to 15 minutes, officials said at the ceremony.</p>
<p>Cookie policy: we use cookies to improve your experience on this website today.</p>
<p>Short.</p>
<p>Engineers said the structure can carry 60,000 vehicles a day and is built to last a century.</p></article>
<footer><p>Copyright 2026 Example News. All rights reserved and more words here.</p></footer></body></html>"""


def test_extract_takes_article_paragraphs_and_drops_boilerplate():
    r = articles.extract(PAGE, "https://news.example.com/a/1")
    assert "nine years of construction" in r["text"] and "60,000 vehicles" in r["text"]
    for junk in ("Subscribe now", "Cookie policy", "Copyright", "track()", "color:red", "Short."):
        assert junk not in r["text"]
    assert r["image"] == "https://news.example.com/img/bridge.jpg"      # relative og:image made absolute
    assert r["description"] == "A new bridge opened today."


def test_only_http_images_are_kept():
    page = '<html><head><meta property="og:image" content="javascript:alert(1)"></head><body><p>' + "word " * 30 + "</p></body></html>"
    assert articles.extract(page, "https://x.example.com/")["image"] == ""
    page = '<html><head><meta property="og:image" content="data:image/png;base64,AAAA"></head><body></body></html>'
    assert articles.extract(page, "https://x.example.com/")["image"] == ""


def test_lead_takes_first_sentences_within_budget():
    text = "The bridge opened on Friday. It cuts travel time to 15 minutes. Engineers say it will last a century. A fourth sentence follows."
    out = articles.lead(text, sentences=3, max_chars=300)
    assert out.count(".") == 3 and out.startswith("The bridge opened") and "fourth" not in out
    assert len(articles.lead("word " * 500, sentences=3, max_chars=200)) <= 201
    assert articles.lead("", 3) == ""


def public(host):
    return ["93.184.216.34"]


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)


async def test_fetch_reads_html_and_follows_safe_redirects():
    def h(req):
        if req.url.path == "/old":
            return httpx.Response(301, headers={"location": "https://news.example.com/new"})
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=PAGE)
    r = await articles.fetch_article("https://news.example.com/old", client=client(h), guard=Guard(resolver=public))
    assert "nine years" in r["text"] and r["image"].endswith("bridge.jpg")


async def test_fetch_refuses_private_hosts_and_redirects_to_them():
    g = Guard(resolver=lambda h: ["127.0.0.1"] if h == "evil.example.com" else ["93.184.216.34"])
    with pytest.raises(Exception, match="private"):
        await articles.fetch_article("https://evil.example.com/x", client=client(lambda r: httpx.Response(200, text=PAGE)), guard=g)

    def h(req):
        return httpx.Response(302, headers={"location": "https://evil.example.com/steal"})
    with pytest.raises(Exception, match="private"):
        await articles.fetch_article("https://news.example.com/a", client=client(h), guard=g)


async def test_fetch_skips_non_html_huge_and_error_responses():
    g = Guard(resolver=public)
    assert await articles.fetch_article("https://n.example.com/a.pdf", client=client(lambda r: httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF")), guard=g) is None
    assert await articles.fetch_article("https://n.example.com/x", client=client(lambda r: httpx.Response(404, text="nope")), guard=g) is None
    big = httpx.Response(200, headers={"content-type": "text/html"}, content=b"<p>" + b"a" * (articles.MAX_BYTES + 10))
    assert await articles.fetch_article("https://n.example.com/big", client=client(lambda r: big), guard=g) is None


async def test_redirect_loop_is_bounded():
    g = Guard(resolver=public)
    n = {"c": 0}

    def h(req):
        n["c"] += 1
        return httpx.Response(302, headers={"location": "https://n.example.com/again"})
    assert await articles.fetch_article("https://n.example.com/a", client=client(h), guard=g) is None
    assert n["c"] <= 5


async def test_enrich_runs_in_parallel_and_survives_failures():
    g = Guard(resolver=public)

    def h(req):
        if "bad" in req.url.path:
            return httpx.Response(500)
        return httpx.Response(200, headers={"content-type": "text/html"}, text=PAGE)
    items = [{"title": "a", "url": "https://n.example.com/a"}, {"title": "b", "url": "https://n.example.com/bad"},
             {"title": "c", "url": "https://n.example.com/c", "image": "https://cdn.example.com/feed.jpg"}]
    out = await articles.enrich(items, client=client(h), guard=g)
    assert "nine years" in out[0]["article"] and out[0]["image"].endswith("bridge.jpg")
    assert out[1].get("article", "") == ""                                 # failure: item kept, no text
    assert out[2]["image"] == "https://cdn.example.com/feed.jpg"          # the feed's own image wins over og:image


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 200


async def test_fetch_image_accepts_real_images_only():
    g = Guard(resolver=public)
    ok = await articles.fetch_image("https://cdn.example.com/a.png", client=client(lambda r: httpx.Response(200, headers={"content-type": "image/png"}, content=PNG)), guard=g)
    assert ok == (PNG, "image/png")
    for ctype, body in (("image/svg+xml", b"<svg onload=alert(1)/>"), ("text/html", b"<html>"), ("image/png", b"not really a png")):
        assert await articles.fetch_image("https://cdn.example.com/x", client=client(lambda r, c=ctype, b=body: httpx.Response(200, headers={"content-type": c}, content=b)), guard=g) is None
    big = httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"\xff\xd8\xff" + b"0" * (articles.MAX_IMAGE + 5))
    assert await articles.fetch_image("https://cdn.example.com/big.jpg", client=client(lambda r: big), guard=g) is None


async def test_fetch_image_blocks_private_targets():
    g = Guard(resolver=lambda h: ["10.0.0.5"])
    with pytest.raises(Exception, match="private"):
        await articles.fetch_image("https://intranet.example.com/logo.png", client=client(lambda r: httpx.Response(200, headers={"content-type": "image/png"}, content=PNG)), guard=g)


def test_image_api_serves_caches_and_refuses(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from kai.news_images_api import make_news_images_api
    hits = {"n": 0}

    def handler(req):
        hits["n"] += 1
        return httpx.Response(200, headers={"content-type": "image/png"}, content=PNG)
    app = FastAPI()
    app.include_router(make_news_images_api(tmp_path / "img", client=client(handler), guard=Guard(resolver=public)))
    c = TestClient(app)
    r = c.get("/api/news/image", params={"u": "https://cdn.example.com/a.png"})
    assert r.status_code == 200 and r.content == PNG and r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff" and "max-age" in r.headers["cache-control"]
    c.get("/api/news/image", params={"u": "https://cdn.example.com/a.png"})
    assert hits["n"] == 1                                                   # second request came from the disk cache
    assert c.get("/api/news/image", params={"u": "file:///etc/passwd"}).status_code == 400
    assert c.get("/api/news/image", params={"u": "http://127.0.0.1/x.png"}).status_code in (400, 403)
    assert c.get("/api/news/image").status_code in (400, 422)


async def test_fetch_timeout_is_none_and_cancellation_propagates():
    import asyncio
    g = Guard(resolver=public)
    assert await articles.fetch_article("https://n.example.com/a", guard=g, client=client(lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("slow")))) is None
    started = asyncio.Event()

    async def hang(req):
        started.set()
        await asyncio.sleep(30)
    t = asyncio.create_task(articles.fetch_article("https://n.example.com/a", client=client(hang), guard=g))
    await started.wait()
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t


async def test_enrich_deadline_keeps_story_without_text():
    import asyncio

    async def hang(req):
        await asyncio.sleep(30)
    out = await articles.enrich([{"title": "a", "url": "https://n.example.com/a"}], client=client(hang),
                                guard=Guard(resolver=public), deadline=0.2)
    assert out == [{"title": "a", "url": "https://n.example.com/a"}]
