"""News/research feed fetching (A-S2..S4): RSS/Atom + arXiv + Hugging Face papers + Hacker News.

Everything returned is real fetched text with source + time; nothing is invented. Failures are typed per source and
never stop the others."""
import asyncio
import datetime
import difflib
import email.utils
import html
import json
import logging
import re
import time
import xml.etree.ElementTree as ET
from urllib.parse import parse_qsl, quote_plus, urlencode, urlparse, urlunparse

import httpx

from . import aio, net
from .errors import BadOutput, ProviderDown, Result, Timeout

log = logging.getLogger("kai.feeds")
UA = "Mozilla/5.0 (compatible; KaiAssistant/1.0)"
MAX_BYTES = 2_000_000
_TRACK = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "ref", "fbclid", "gclid", "cmpid"}

GN = "https://news.google.com/rss/search?q={q}&hl={hl}&gl=IN&ceid=IN:{ce}"
DEFAULT_FEEDS = {
    "politics": [
        {"name": "The Hindu", "url": "https://www.thehindu.com/news/national/feeder/default.rss", "type": "rss"},
        {"name": "Indian Express", "url": "https://indianexpress.com/section/india/feed/", "type": "rss"},
        {"name": "Times of India", "url": "https://timesofindia.indiatimes.com/rssfeedstopstories.cms", "type": "rss"},
        {"name": "Google News", "url": GN.format(q=quote_plus("India politics"), hl="en-IN", ce="en"), "type": "rss"},
    ],
    "business": [
        {"name": "Economic Times", "url": "https://economictimes.indiatimes.com/rssfeedstopstories.cms", "type": "rss"},
        {"name": "Mint", "url": "https://www.livemint.com/rss/news", "type": "rss"},
        {"name": "The Hindu Business", "url": "https://www.thehindu.com/business/feeder/default.rss", "type": "rss"},
    ],
    "tech": [
        {"name": "Mint Technology", "url": "https://www.livemint.com/rss/technology", "type": "rss"},
        {"name": "TechCrunch", "url": "https://techcrunch.com/feed/", "type": "rss"},
        {"name": "Inc42", "url": "https://inc42.com/feed/", "type": "rss"},
    ],
    "goodnews": [
        {"name": "Positive News", "url": "https://www.positive.news/feed/", "type": "rss"},
        {"name": "The Better India", "url": "https://www.thebetterindia.com/feed/", "type": "rss"},
        {"name": "Optimist Daily", "url": "https://www.optimistdaily.com/feed/", "type": "rss"},
        {"name": "Reasons to be Cheerful", "url": "https://reasonstobecheerful.world/feed/", "type": "rss"},
        {"name": "Upworthy", "url": "https://www.upworthy.com/feeds/feed.rss", "type": "rss"},
        {"name": "GOOD", "url": "https://www.good.is/feed", "type": "rss"},
    ],
    "ai": [
        {"name": "arXiv cs.AI", "url": "http://export.arxiv.org/api/query?search_query=cat:cs.AI&sortBy=submittedDate&max_results=25", "type": "arxiv"},
        {"name": "arXiv cs.CL", "url": "http://export.arxiv.org/api/query?search_query=cat:cs.CL&sortBy=submittedDate&max_results=25", "type": "arxiv"},
        {"name": "Hugging Face Papers", "url": "https://huggingface.co/api/daily_papers", "type": "hf_papers"},
        {"name": "Hacker News", "url": "https://hn.algolia.com/api/v1/search_by_date?tags=story&query=LLM&hitsPerPage=30", "type": "hn"},
        {"name": "OpenAI", "url": "https://openai.com/news/rss.xml", "type": "rss"},
        {"name": "Google DeepMind", "url": "https://deepmind.google/blog/rss.xml", "type": "rss"},
        {"name": "Hugging Face Blog", "url": "https://huggingface.co/blog/feed.xml", "type": "rss"},
    ],
    # PO-60 explorer: where new things show up first. `kind` tells the explorer which idea lens a signal can feed.
    "explore": [
        {"name": "GitHub trending", "url": "https://github.com/trending?since=daily", "type": "gh_trending", "kind": "repo"},
        {"name": "Hugging Face trending models", "url": "https://huggingface.co/api/models?sort=trendingScore&limit=25", "type": "hf_models", "kind": "model"},
        {"name": "Hugging Face trending spaces", "url": "https://huggingface.co/api/spaces?sort=trendingScore&limit=20", "type": "hf_models", "kind": "space"},
        {"name": "Hugging Face Papers", "url": "https://huggingface.co/api/daily_papers", "type": "hf_papers", "kind": "paper"},
        {"name": "arXiv cs.AI", "url": "http://export.arxiv.org/api/query?search_query=cat:cs.AI&sortBy=submittedDate&max_results=25", "type": "arxiv", "kind": "paper"},
        {"name": "Show HN", "url": "https://hn.algolia.com/api/v1/search_by_date?tags=show_hn&numericFilters=points%3E20&hitsPerPage=30", "type": "hn", "kind": "launch"},
        {"name": "Product Hunt", "url": "https://www.producthunt.com/feed", "type": "rss", "kind": "launch"},
        {"name": "Reddit SomebodyMakeThis", "url": "https://www.reddit.com/r/SomebodyMakeThis/top/.rss?t=week", "type": "rss", "kind": "app_gap"},
        {"name": "Reddit AppIdeas", "url": "https://www.reddit.com/r/AppIdeas/top/.rss?t=week", "type": "rss", "kind": "app_gap"},
        {"name": "TechCrunch", "url": "https://techcrunch.com/feed/", "type": "rss", "kind": "news"},
        {"name": "Economic Times", "url": "https://economictimes.indiatimes.com/rssfeedstopstories.cms", "type": "rss", "kind": "news"},
        {"name": "Google News world", "url": GN.format(q=quote_plus("world economy technology"), hl="en-IN", ce="en"), "type": "rss", "kind": "news"},
    ],
}


def sources_for(category: str, city: str = "", lang: str = "en") -> list[dict]:
    if category == "local":
        if not city.strip():
            return []
        hl, ce = ("bn", "bn") if lang == "bn" else ("en-IN", "en")
        return [{"name": f"Google News: {city}", "url": GN.format(q=quote_plus(city.strip()), hl=hl, ce=ce), "type": "rss"}]
    return [dict(s) for s in DEFAULT_FEEDS.get(category, [])]


# ---------------------------------------------------------------------------- parsing
def _clean_url(u: str) -> str:
    try:
        p = urlparse(u.strip())
        q = urlencode([(k, v) for k, v in parse_qsl(p.query) if k.lower() not in _TRACK])
        return urlunparse((p.scheme, p.netloc, p.path, p.params, q, ""))
    except ValueError:
        return u.strip()


def _text(markup: str, limit=400) -> str:
    t = html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(markup or "")))
    return re.sub(r"\s+", " ", t).strip()[:limit]


def _date(s):
    if not s:
        return None
    s = s.strip()
    try:
        d = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            d = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.UTC)
    return d.astimezone(datetime.UTC).isoformat()


def _item(title, url, published, summary, source, **extra):
    return {"title": re.sub(r"\s+", " ", html.unescape(title or "")).strip(), "url": _clean_url(url or ""),
            "published": _date(published), "summary": _text(summary), "source": source, **extra}


_IMG = re.compile(r"<img[^>]+src=[\"']([^\"']+)[\"']", re.I)


def _image(el, strip, raw_html: str) -> str:
    """Best-effort article image: media:content/thumbnail, image enclosure, else first <img> in the body. http(s) only."""
    for c in el.iter():
        t, url = strip(c.tag), c.get("url") or ""
        if t in ("thumbnail", "content") and url and (t == "thumbnail" or "image" in (c.get("type") or c.get("medium") or "image")):
            return url if url.lower().startswith(("http://", "https://")) else ""
        if t == "enclosure" and url and (c.get("type") or "").startswith("image"):
            return url if url.lower().startswith(("http://", "https://")) else ""
    m = _IMG.search(html.unescape(raw_html or ""))
    return m.group(1) if m and m.group(1).lower().startswith(("http://", "https://")) else ""


_IMG = re.compile(r"<img[^>]+src=[\"']([^\"']+)[\"']", re.I)


def _http(u: str) -> str:
    return u if u.lower().startswith(("http://", "https://")) else ""


def _image(el, strip, raw_html: str) -> str:
    """Best-effort article image: media:thumbnail/content, image enclosure, else first <img> in the body. http(s) only."""
    for c in el.iter():
        t, url = strip(c.tag), c.get("url") or ""
        if not url:
            continue
        kind = c.get("type") or c.get("medium") or ("image" if t == "thumbnail" else "")
        if t in ("thumbnail", "content", "enclosure") and kind.startswith("image"):
            return _http(url)
    m = _IMG.search(html.unescape(raw_html or ""))
    return _http(m.group(1)) if m else ""


def parse_feed(xml_text: str, source: str) -> list[dict]:
    root = ET.fromstring(xml_text)
    strip = lambda t: t.split("}", 1)[-1]  # noqa: E731 - drop namespaces
    out = []
    for el in root.iter():
        if strip(el.tag) not in ("item", "entry"):
            continue
        f = {strip(c.tag): c for c in el}
        link = ""
        if "link" in f:
            link = f["link"].get("href") or (f["link"].text or "")
        def get(k, f=f):
            return (f[k].text or "") if k in f else ""
        body = get("description") or get("summary") or get("content") or get("encoded")
        out.append(_item(get("title"), link or get("id"), get("pubDate") or get("published") or get("updated") or get("date"),
                         body, source, image=_image(el, strip, body)))
    return [i for i in out if i["title"] and i["url"]]


def parse_hf_papers(text: str, source: str) -> list[dict]:
    out = []
    for row in json.loads(text):
        p = row.get("paper") or {}
        if p.get("id") and p.get("title"):
            out.append(_item(p["title"], f"https://huggingface.co/papers/{p['id']}", p.get("publishedAt"),
                             p.get("ai_summary") or p.get("summary"), source, score=p.get("upvotes", 0)))
    return out


def parse_hn(text: str, source: str) -> list[dict]:
    out = []
    for h in json.loads(text).get("hits", []):
        if h.get("title"):
            url = h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}"
            out.append(_item(h["title"], url, h.get("created_at"), "", source, score=h.get("points", 0)))
    return out


_GH_REPO = re.compile(r'<h2[^>]*>\s*<a[^>]+href="/([\w.-]+/[\w.-]+)"', re.S)
_GH_DESC = re.compile(r'<p class="col-9[^"]*">(.*?)</p>', re.S)
_GH_STARS = re.compile(r"([\d,]+)\s+stars\s+(today|this week)", re.I)


def parse_gh_trending(text: str, source: str) -> list[dict]:
    """github.com/trending (PO-60): repo, description, stars gained today. Trending is 'now', so published = now."""
    now = datetime.datetime.now(datetime.UTC).isoformat()
    out = []
    for block in text.split('<article class="Box-row')[1:]:
        m = _GH_REPO.search(block)
        if not m:
            continue
        repo = m.group(1)
        d = _GH_DESC.search(block)
        st = _GH_STARS.search(block)
        out.append(_item(repo.replace("/", " / "), f"https://github.com/{repo}", now, d.group(1) if d else "", source,
                         score=int(st.group(1).replace(",", "")) if st else 0, kind="repo"))
    return out


def parse_hf_models(text: str, source: str) -> list[dict]:
    """huggingface.co/api/models|spaces?sort=trendingScore (PO-60): id, likes/trending score, created date."""
    out = []
    space = "spaces" in source.lower()
    for row in json.loads(text):
        rid = row.get("id") or row.get("modelId")
        if not rid:
            continue
        url = f"https://huggingface.co/{'spaces/' if space else ''}{rid}"
        tags = ", ".join((row.get("tags") or [])[:4])
        out.append(_item(rid, url, row.get("createdAt") or row.get("lastModified"), row.get("pipeline_tag") or tags, source,
                         score=row.get("trendingScore") or row.get("likes") or 0, kind="space" if space else "model"))
    return out


_PARSERS = {"rss": parse_feed, "arxiv": parse_feed, "hf_papers": parse_hf_papers, "hn": parse_hn, "gh_trending": parse_gh_trending,
            "hf_models": parse_hf_models}


async def fetch_source(src: dict, client: httpx.AsyncClient | None = None, timeout: float = 15) -> Result:  # noqa: ASYNC109 - explicit per-call deadline is part of the API
    """Fetch one source. Never raises (except cancellation): failures come back as a typed Result."""
    client = client or net.client()
    try:
        r = await client.get(src["url"], timeout=timeout, follow_redirects=True, headers={"User-Agent": UA})
        if r.status_code >= 400:
            return Result.failure(ProviderDown(f"{src['name']} returned HTTP {r.status_code}."))
        if len(r.content) > MAX_BYTES:
            return Result.failure(BadOutput(f"{src['name']} feed is too large."))
        try:
            items = _PARSERS[src.get("type", "rss")](r.text, src["name"])
            if src.get("kind"):
                for it in items:
                    it.setdefault("kind", src["kind"])
        except (ET.ParseError, ValueError, TypeError, KeyError, AttributeError) as ex:
            return Result.failure(BadOutput(f"{src['name']} did not return a readable feed.", cause=ex))
        return Result.success(items)
    except (httpx.TimeoutException, TimeoutError) as ex:
        return Result.failure(Timeout(f"{src['name']} timed out.", cause=ex))
    except httpx.HTTPError as ex:
        return Result.failure(ProviderDown(f"Could not reach {src['name']}.", type(ex).__name__, cause=ex))


# ---------------------------------------------------------------------------- merging
def _norm_title(t):
    return re.sub(r"[^a-z0-9 ]", "", t.lower())


def _similar(a, b):
    return difflib.SequenceMatcher(None, _norm_title(a), _norm_title(b)).ratio() >= 0.85


@aio.dual
async def gather(sources, client=None, now=None, max_age_hours=36, per_source=8, audit=None, deadline=30):
    """Fetch all sources in parallel -> (items newest-first, failures). Dedupes by URL and near-identical title."""
    now = now or datetime.datetime.now(datetime.UTC)
    cutoff = (now - datetime.timedelta(hours=max_age_hours)).isoformat()
    t0 = time.monotonic()
    if not sources:
        return [], []
    async def one(src):
        remaining = max(0.1, deadline - (time.monotonic() - t0))
        try:
            return await asyncio.wait_for(fetch_source(src, client), remaining)
        except TimeoutError:  # deadline hit: treat as a timed-out source
            return Result.failure(Timeout(f"{src['name']} took too long."))
        except Exception as ex:  # noqa: BLE001 - one source never stops the others
            log.warning("feed %s crashed", src["name"], exc_info=True)
            return Result.failure(ProviderDown(f"Could not read {src['name']}.", type(ex).__name__, cause=ex))

    results = await aio.gather_bounded([one(s) for s in sources], limit=8)
    failures, pool = [], []
    for s, r in zip(sources, results, strict=True):
        if not r.ok:
            failures.append({"source": s["name"], "code": r.error.code})
            log.warning("feed %s failed: %s", s["name"], r.error.code)
            continue
        fresh = [i for i in r.value if i["published"] is None or i["published"] >= cutoff]
        fresh.sort(key=lambda i: i["published"] or "", reverse=True)
        pool.extend(fresh[:per_source])
    pool.sort(key=lambda i: (i["published"] is not None, i["published"] or ""), reverse=True)
    out = []
    for it in pool:
        match = next((o for o in out if o["url"] == it["url"] or _similar(o["title"], it["title"])), None)
        if match:
            if it["source"] != match["source"]:
                match.setdefault("also", [])
                if it["source"] not in match["also"]:
                    match["also"].append(it["source"])
            continue
        out.append(it)
    if audit:
        audit.record("system", "feeds.gather", f"{len(sources)} sources", "ok" if not failures else "fail",
                     failures[0]["code"] if failures else None, (time.monotonic() - t0) * 1000,
                     {"items": len(out), "failed": len(failures)})
    return out, failures
