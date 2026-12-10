"""Answer-ladder tools (A-L4): plain functions returning typed Results. Safe fetch, parallel search, weather.

ADK's google_search is Gemini-only and is not used; these work with any local model."""
import asyncio
import html.parser
import inspect
import ipaddress
import logging
import re
import socket
import time
from urllib.parse import urlparse

import httpx

from . import aio, net
from .errors import BadOutput, NoSources, NotFound, ProviderDown, Result, Timeout, Validation
from .search import search_result

log = logging.getLogger("kai.tools")
UA = "Mozilla/5.0 (compatible; KaiAssistant/1.0)"
_SKIP = {"script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg", "iframe"}
_BLOCK = {"p", "h1", "h2", "h3", "h4", "li", "br", "div", "tr", "article", "section", "blockquote"}


class _Text(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self.skip += 1
        elif tag in _BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in _SKIP and self.skip:
            self.skip -= 1
        elif tag in _BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def extract_text(markup: str) -> str:
    """Readable text from HTML (trafilatura if installed, else a small stdlib extractor)."""
    try:
        import trafilatura  # noqa: PLC0415 - optional dependency, fall back to the stdlib extractor below
        t = trafilatura.extract(markup)
        if t:
            return t.strip()
    except Exception:  # noqa: BLE001 - optional dependency, fall back
        log.debug("trafilatura unavailable or failed", exc_info=True)
    p = _Text()
    try:
        p.feed(markup)
    except Exception:  # noqa: BLE001 - malformed html: keep what we have
        log.debug("html parse stopped early", exc_info=True)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in "".join(p.out).splitlines()]
    return "\n".join(ln for ln in lines if len(ln) > 2)


_FACT = re.compile(r"\d{1,2}:\d{2}|\b\d+\s?(?:h|hr|hrs|hours?|m|min|mins|minutes?|km|kg|%)\b|[₹$€£]\s?\d|\b\d{3,}\b", re.I)
_STOP = frozenset("the a an to of in on for and or is are was what which who how me my i you it from with at by be".split())


def focus_excerpt(text: str, terms: list[str] | str, limit: int = 2800) -> str:
    """The parts of a page that answer the question, not its first `limit` characters (menus, cookie banners).
    Lines are grouped into ~400-char blocks (short table cells joined with ' | ' so rows stay together); the opening
    block is always kept, then the blocks with the most question words and facts (times, durations, prices, numbers),
    in page order."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    words = {w for t in ([terms] if isinstance(terms, str) else terms) for w in re.findall(r"\w{3,}", (t or "").lower())} - _STOP
    blocks, cur = [], []
    for ln in (x.strip() for x in text.splitlines()):
        if not ln:
            continue
        cur.append(ln)
        if sum(len(x) + 3 for x in cur) >= 400:
            blocks.append(" | ".join(cur))
            cur = []
    if cur:
        blocks.append(" | ".join(cur))

    def score(b: str) -> float:
        low = b.lower()
        return 2 * sum(1 for w in words if w in low) + len(_FACT.findall(b)) / max(1, len(b) / 400)
    keep = {0}
    used = len(blocks[0])
    for i in sorted(range(1, len(blocks)), key=lambda i: -score(blocks[i])):
        if used + len(blocks[i]) + 2 > limit:
            continue
        if score(blocks[i]) <= 0:
            break
        keep.add(i)
        used += len(blocks[i]) + 2
    return "\n".join(blocks[i] for i in sorted(keep))[:limit]


def _safe_url(url: str):
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise Validation("Only http(s) links can be opened.")
    host = u.hostname
    if host.lower() in ("localhost",) or host.endswith(".local"):
        raise Validation("Local addresses are not allowed.")
    try:
        ips = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            ips = [ipaddress.ip_address(i[4][0]) for i in socket.getaddrinfo(host, None)]
        except OSError:
            ips = []  # DNS failure surfaces later as a typed fetch error
    if any(ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved for ip in ips):
        raise Validation("Private network addresses are not allowed.")
    return u


async def _safe_url_async(url: str):
    """SSRF guard without blocking the loop (DNS resolution runs on the blocking pool)."""
    return await aio.run_blocking(_safe_url, url)


async def _maybe(v):
    return await v if inspect.isawaitable(v) else v


def _audit(audit, action, target, outcome, code, t0, **meta):
    if audit:
        audit.record("system", action, target, outcome, code, (time.monotonic() - t0) * 1000, meta)


@aio.dual
async def fetch_page(url: str, client: httpx.AsyncClient | None = None, max_chars=6000, timeout=12, audit=None) -> Result:  # noqa: ASYNC109 - explicit per-call deadline is part of the API
    """Safe fetch of one page as a typed Result. Never raises except on cancellation."""
    t0 = time.monotonic()
    try:
        u = await _safe_url_async(url)
    except Validation as e:
        _audit(audit, "web.fetch", "blocked", "denied", e.code, t0)
        return Result.failure(e)
    host = u.hostname
    client = client or net.client()
    try:
        r = await client.get(url, timeout=timeout, follow_redirects=True, headers={"User-Agent": UA})
        if r.status_code >= 400:
            raise ProviderDown(f"Page returned HTTP {r.status_code}.")
        ctype = r.headers.get("content-type", "")
        if "html" not in ctype and "text" not in ctype and "xml" not in ctype:
            raise BadOutput("Not a readable web page.")
        body = r.text
        if "charset" not in ctype.lower():       # undeclared: web pages are UTF-8 far more often than latin-1 (which turns dashes into "â€”")
            try:
                body = r.content.decode("utf-8")
            except UnicodeDecodeError:
                pass
        text = (await aio.run_blocking(extract_text, body))[:max_chars]
        if not text:
            raise BadOutput("Page had no readable text.")
        _audit(audit, "web.fetch", host, "ok", None, t0, chars=len(text))
        return Result.success({"url": url, "text": text})
    except (httpx.TimeoutException, TimeoutError) as ex:
        err = Timeout("Page took too long to load.", cause=ex)
    except httpx.HTTPError as ex:
        err = ProviderDown("Could not reach the page.", type(ex).__name__, cause=ex)
    except (ProviderDown, BadOutput) as ex:
        err = ex
    _audit(audit, "web.fetch", host, "fail", err.code, t0)
    return Result.failure(err)


def _merge(results) -> list:
    seen, items = set(), []
    for r in results:
        for it in (r.value if r.ok else []):
            key = it["url"].split("#")[0].rstrip("/")
            if key and key not in seen:
                seen.add(key)
                items.append(it)
    return items


@aio.dual
async def multi_search(queries, n=5, ddgs=None, audit=None, dual=None) -> Result:
    """Run queries in parallel, merge, de-duplicate by URL (order: query order). Partial failure is tolerated."""
    t0 = time.monotonic()
    qs = [q for q in dict.fromkeys(q.strip() for q in queries) if q][:4]
    if not qs:
        return Result.failure(Validation("No search query."))

    if dual is not None:
        dual_results = await aio.gather_bounded([_maybe(dual.search(q)) for q in qs], limit=len(qs), return_exceptions=True)
        seen, items = set(), []
        for dr in dual_results:
            if isinstance(dr, Exception):
                log.warning("dual search failed: %s", type(dr).__name__)
            elif dr.ok:
                for it in dr.sources:
                    key = it["url"].split("#")[0].rstrip("/")
                    if key and key not in seen:
                        seen.add(key)
                        items.append(it)
        if items:
            _audit(audit, "web.search", f"{len(qs)} dual queries", "ok", None, t0, results=len(items))
            return Result.success(items[: n * 2])

    results = await aio.gather_bounded([search_result(q, n, ddgs) for q in qs], limit=len(qs))
    items = _merge(results)
    if items:
        _audit(audit, "web.search", f"{len(qs)} queries", "ok", None, t0, results=len(items))
        return Result.success(items[: n * 2])
    err = next((r.error for r in results if not r.ok and r.error.code != "NO_SOURCES"), None) or NoSources("No web results.")
    _audit(audit, "web.search", f"{len(qs)} queries", "fail", err.code, t0)
    return Result.failure(err)


@aio.dual
async def gather_evidence(queries, client=None, ddgs=None, fetch_top=5, audit=None, max_chars=2800, deadline=20, dual=None) -> Result:
    """Search then read the top pages in parallel under an overall `deadline` (seconds). Pages that fail or are still
    loading at the deadline keep their search snippet, so one slow site can never stall an answer. Each page is cut
    to the `max_chars` that best match the queries (`focus_excerpt`), not to its opening characters: on listing
    pages (trains, flights, products) the data sits below menus and banners."""
    found = await multi_search(queries, ddgs=ddgs, audit=audit, dual=dual)
    if not found.ok:
        return found
    items = [dict(x, text=x["snippet"]) for x in found.value]
    top = items[:fetch_top]

    async def read(it):
        pg = await fetch_page(it["url"], client, 120_000, 12, audit)
        if pg.ok:
            it["text"] = focus_excerpt(pg.value["text"], [*queries, it.get("title", "")], max_chars)

    try:
        async with asyncio.timeout(deadline):
            await aio.gather_bounded([read(it) for it in top], limit=max(1, len(top)), return_exceptions=True)
    except TimeoutError:
        log.warning("evidence deadline hit; slow page(s) skipped")
    return Result.success(items)


_WMO = {0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "fog", 51: "light drizzle",
        53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain", 71: "light snow",
        73: "snow", 75: "heavy snow", 80: "rain showers", 81: "rain showers", 82: "violent rain showers",
        95: "thunderstorm", 96: "thunderstorm with hail", 99: "thunderstorm with hail"}


@aio.dual
async def weather(city: str, client: httpx.AsyncClient | None = None, audit=None) -> Result:
    """Current weather + today's range via Open-Meteo (no API key)."""
    t0 = time.monotonic()
    if not (city or "").strip():
        return Result.failure(Validation("Set your city in Settings > Profile to get the weather."))
    client = client or net.client()
    try:
        g = (await client.get("https://geocoding-api.open-meteo.com/v1/search", params={"name": city.strip(), "count": 1}, timeout=10)).json()
        if not g.get("results"):
            return Result.failure(NotFound(f"Could not find a place called {city!r}."))
        p = g["results"][0]
        f = (await client.get("https://api.open-meteo.com/v1/forecast", timeout=10, params={
            "latitude": p["latitude"], "longitude": p["longitude"], "timezone": "auto", "forecast_days": 1,
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max"})).json()
        c, d = f["current"], f["daily"]
        desc = _WMO.get(c.get("weather_code"), "unsettled")
        out = {"city": p["name"], "temp_c": c["temperature_2m"], "feels_c": c.get("apparent_temperature"),
               "humidity": c.get("relative_humidity_2m"), "wind_kmh": c.get("wind_speed_10m"), "desc": desc,
               "max_c": d["temperature_2m_max"][0], "min_c": d["temperature_2m_min"][0],
               "rain_pct": d["precipitation_probability_max"][0]}
        out["summary"] = (f"{p['name']}: {desc}, {out['temp_c']:.0f}°C (feels {out['feels_c']:.0f}°C), "
                          f"high {out['max_c']:.0f}° / low {out['min_c']:.0f}°, rain chance {out['rain_pct']}%")
        _audit(audit, "web.weather", "open-meteo", "ok", None, t0)
        return Result.success(out)
    except (httpx.TimeoutException, TimeoutError) as ex:
        err = Timeout("Weather service timed out.", cause=ex)
    except (httpx.HTTPError, KeyError, ValueError, IndexError, TypeError) as ex:
        err = ProviderDown("Weather is unavailable right now.", type(ex).__name__, cause=ex)
    _audit(audit, "web.weather", "open-meteo", "fail", err.code, t0)
    return Result.failure(err)
