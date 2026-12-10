"""Dated news for a review (PS-14 / S-N4): DuckDuckGo news search (it returns each item's publish date), grouped into the buckets a
review needs. A failing or rate-limited search gives an empty bucket (the review reports the gap); it never raises. All text here is
web content: it goes into the model prompt as fenced data and is escaped on output, never executed."""
import asyncio
import datetime
import logging
import re

from .. import aio

log = logging.getLogger("kai.stockreview.news")
BODY_CHARS = 260


def _search(query: str, n: int, timelimit: str | None, ddgs) -> list:
    """Blocking ddgs call: only ever run through aio.run_blocking."""
    if ddgs is None:
        from ddgs import DDGS  # noqa: PLC0415 - optional heavy import, avoided when a client is passed
        with DDGS() as d:
            return d.news(query, region="in-en", timelimit=timelimit, max_results=n) or []
    return ddgs.news(query, region="in-en", timelimit=timelimit, max_results=n) or []


async def search_news(query: str, n: int = 6, timelimit: str | None = "y", ddgs=None, timeout: float = 25.0) -> list[dict]:  # noqa: ASYNC109 - per-call deadline is part of the API
    try:
        async with asyncio.timeout(timeout):
            rows = await aio.run_blocking(_search, query, n, timelimit, ddgs)
    except Exception as e:  # noqa: BLE001 - rate limit, network, timeout: the bucket is simply empty
        log.warning("news search failed (%s): %s", type(e).__name__, query[:60])
        return []
    out = [{"date": str(r.get("date") or "")[:10], "title": " ".join(str(r.get("title") or "").split()),
            "body": " ".join(str(r.get("body") or "").split())[:BODY_CHARS], "url": str(r.get("url") or ""), "source": str(r.get("source") or "")}
           for r in rows if r.get("title") and r.get("url")]
    return sorted(out, key=lambda x: x["date"], reverse=True)


def _queries(name: str, kind: str, year: int) -> dict[str, list[tuple[str, str | None]]]:
    q = {
        "company": [(f"{name} share news", "y"), (f"{name} stock falls OR jumps {year}", "y"), (f"{name} stock {year - 1}", None)],
        "people": [(f"{name} CEO OR MD OR chairman OR CFO OR CTO", "y"), (f"{name} management appointment resignation {year}", "y")],
        "results": [(f"{name} quarterly results profit {year}", "y"), (f"{name} results {year - 1} profit", None)],
        "regulatory": [(f"{name} SEBI OR RBI OR court OR probe OR penalty", "y")],
        "macro": [(f"India stock market crude oil rupee RBI repo rate war {year}", "w"), ("Sensex Nifty FII selling this week", "w"),
                  (f"{name} impact war OR tariff OR crude OR rupee OR policy", "m")],
        "bank": [],
    }
    if kind == "bank":
        q["bank"] = [(f"{name} gross NPA net NPA NIM results", "y"), (f"{name} deposits advances credit deposit ratio", "y")]
    return q


TEXT_CHARS, ENRICH = 1800, {"bank": 2, "results": 2}   # pages read in full for these buckets: results releases carry the NPA, margin and profit figures


async def _default_fetch(url: str) -> str:
    from ..tools import fetch_page  # noqa: PLC0415 - the page reader pulls in the HTML stack only when a review runs
    r = await fetch_page(url, max_chars=TEXT_CHARS, timeout=12)
    return r.value["text"] if r.ok else ""


_GENERIC = frozenset({"ltd", "limited", "industries", "india", "indian", "bank", "corp", "corporation", "company", "co", "services", "finance", "technologies",
                      "enterprises", "the", "and", "of", "pvt", "private", "holdings", "group"})


def _mentions(item: dict, name: str) -> bool:
    """A news item belongs to the company when its title or snippet names it (every distinctive word of the name, e.g. 'tata motors')."""
    words = [w for w in re.findall(r"[a-z0-9&]+", name.lower()) if len(w) >= 2 and w not in _GENERIC] or re.findall(r"[a-z0-9&]+", name.lower())
    text = (item["title"] + " " + item["body"]).lower()
    return all(w in text for w in words)


_ROLES = re.compile(r"\b(ceo|cfo|cto|coo|md|managing director|chairman|chairperson|director|board|appoint\w*|resign\w*|succession|promoter|founder)\b", re.I)


def _belongs(item: dict, bucket: str, name: str) -> bool:
    """People news often names the leader, not the company ('Mukesh Ambani steps back'), so that bucket also accepts a role word."""
    return _mentions(item, name) or (bucket == "people" and bool(_ROLES.search(item["title"] + " " + item["body"])))


def _not_future(item: dict, today: datetime.date) -> bool:
    """Search engines sometimes mis-date an article far into the future; an item dated after tomorrow cannot be trusted."""
    try:
        return datetime.date.fromisoformat(item["date"]) <= today + datetime.timedelta(days=1)
    except ValueError:
        return True


async def gather_news(name: str, kind: str, today: datetime.date, ddgs=None, per_bucket: int = 8, fetch=None) -> dict[str, list[dict]]:
    plan = _queries(name, kind, today.year)
    jobs = {b: [search_news(q, 6, tl, ddgs) for q, tl in qs] for b, qs in plan.items()}
    flat = [(b, t) for b, ts in jobs.items() for t in ts]
    results = await asyncio.gather(*[t for _, t in flat])
    out: dict[str, list[dict]] = {b: [] for b in plan}
    seen: dict[str, set] = {b: set() for b in plan}
    for (b, _), rows in zip(flat, results, strict=True):
        for r in rows:
            key = r["url"].split("#")[0].rstrip("/")
            if key not in seen[b]:
                seen[b].add(key)
                out[b].append(r)
    out = {b: sorted((i for i in v if _not_future(i, today) and (b == "macro" or _belongs(i, b, name))), key=lambda x: x["date"], reverse=True)[:per_bucket]
           for b, v in out.items()}
    fetch = fetch or _default_fetch
    pages = [(i, fetch(i["url"])) for b, k in ENRICH.items() for i in out.get(b, [])[:k]]
    texts = await asyncio.gather(*[c for _, c in pages], return_exceptions=True)
    for (item, _), t in zip(pages, texts, strict=True):
        if isinstance(t, str) and t.strip():
            item["text"] = " ".join(t.split())[:TEXT_CHARS]
    return out


def newest_date(items: list[dict]) -> datetime.date | None:
    ds = []
    for i in items:
        try:
            ds.append(datetime.date.fromisoformat(i.get("date") or ""))
        except ValueError:
            continue
    return max(ds) if ds else None
