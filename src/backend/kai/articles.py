"""Read the article behind a news headline: main text + main image, safely (P46).

Feeds only give a headline and a snippet. To summarise a story properly we fetch the page itself. Fetching goes through
the same egress guard as the browser (no private hosts, checked on every redirect hop), reads at most 2 MB of HTML and
never runs any script. Extracted text is untrusted data: it is only ever quoted to the summariser, never obeyed."""
import asyncio
import html
import inspect
import logging
import re
from html.parser import HTMLParser
from urllib.parse import urljoin

import httpx

from . import aio, net
from .browser.egress import Guard

log = logging.getLogger("kai.articles")
UA = "Mozilla/5.0 (compatible; KaiAssistant/1.0)"
MAX_BYTES = 2_000_000
MAX_HOPS = 4
MAX_IMAGE = 3_000_000
IMAGE_MAGIC = {"image/png": (bytes.fromhex("89504e47"),), "image/jpeg": (bytes.fromhex("ffd8ff"),), "image/gif": (b"GIF8",), "image/webp": (b"RIFF",), "image/avif": (bytes.fromhex("000000"),)}
SKIP = {"script", "style", "noscript", "template", "nav", "header", "footer", "aside", "form", "figcaption", "button", "svg"}
BOILER = re.compile(r"cookie|subscribe|newsletter|sign up|advertisement|all rights reserved|copyright|read more|follow us|click here|"
                    r"privacy policy|terms of use|whatsapp|telegram|download the app|arxivlabs", re.I)
SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'‘“])")


def _http(u: str) -> str:
    return u if u.lower().startswith(("http://", "https://")) else ""


class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta, self.skip, self.p, self.buf, self.in_p, self.in_article, self.article, self.other = {}, 0, [], [], False, 0, [], []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta":
            k = (a.get("property") or a.get("name") or "").lower()
            if k and a.get("content") and k not in self.meta:
                self.meta[k] = a["content"]
        if tag in SKIP:
            self.skip += 1
        elif tag in ("article", "main"):
            self.in_article += 1
        elif tag == "p" and not self.skip:
            self.in_p, self.buf = True, []

    def handle_endtag(self, tag):
        if tag in SKIP and self.skip:
            self.skip -= 1
        elif tag in ("article", "main") and self.in_article:
            self.in_article -= 1
        elif tag == "p" and self.in_p:
            self.in_p = False
            t = re.sub(r"\s+", " ", "".join(self.buf)).strip()
            (self.article if self.in_article else self.other).append(t)

    def handle_data(self, data):
        if self.in_p and not self.skip:
            self.buf.append(data)


def _keep(paras: list[str]) -> list[str]:
    seen, out = set(), []
    for t in paras:
        if len(t) >= 40 and not BOILER.search(t) and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def extract(markup: str, base_url: str, max_chars: int = 6000) -> dict:
    p = _Page()
    try:
        p.feed(markup)
        p.close()
    except Exception:  # noqa: BLE001 - malformed markup: use what was parsed so far
        log.debug("html parse stopped early", exc_info=True)
    paras = _keep(p.article) or _keep(p.other)
    img = p.meta.get("og:image") or p.meta.get("twitter:image") or p.meta.get("og:image:url") or ""
    return {"text": "\n\n".join(paras)[:max_chars], "image": _http(urljoin(base_url, html.unescape(img))) if img else "",
            "description": html.unescape(p.meta.get("og:description") or p.meta.get("description") or "").strip()}


def lead(text: str, sentences: int = 3, max_chars: int = 360) -> str:
    """Extractive fallback: the first few sentences, cut on a word boundary."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return ""
    out = " ".join(SENT.split(text)[:sentences])
    if len(out) > max_chars:
        out = out[:max_chars].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return out


async def _check(guard: Guard, url: str) -> None:
    """Egress check on every hop. It may resolve DNS (blocking), so it runs off the loop; an async guard also works."""
    r = await aio.run_blocking(guard.check_url, url)
    if inspect.isawaitable(r):
        await r


@aio.dual
async def fetch_article(url: str, client: httpx.AsyncClient | None = None, guard: Guard | None = None,
                        timeout: float = 8.0) -> dict | None:  # noqa: ASYNC109 - explicit per-call deadline is part of the API
    """{'text','image','description'} or None when the page cannot be used. Raises BlockedUrl for private targets.
    Redirects are followed by hand (every hop guarded). Cancellation propagates."""
    guard = guard or Guard()
    client = client or net.client()
    hdr = {"User-Agent": UA, "Accept": "text/html"}
    try:
        cur = url
        for _ in range(MAX_HOPS + 1):
            await _check(guard, cur)                                   # every hop, not just the first
            r = await client.get(cur, timeout=timeout, follow_redirects=False, headers=hdr)
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                cur = urljoin(cur, r.headers["location"])
                continue
            if r.status_code >= 400 or "html" not in r.headers.get("content-type", "").lower() or len(r.content) > MAX_BYTES:
                return None
            return extract(r.text, cur)
        return None
    except httpx.HTTPError:
        return None


@aio.dual
async def enrich(items: list[dict], client: httpx.AsyncClient | None = None, guard: Guard | None = None,
                 workers: int = 6, deadline: float = 40.0) -> list[dict]:
    """Add 'article' (full text) and fill a missing 'image' for each item, in parallel. Failures leave the item as it was."""
    guard = guard or Guard()

    async def one(it):
        try:
            return await asyncio.wait_for(fetch_article(it["url"], client=client, guard=guard), deadline)
        except TimeoutError:
            log.info("article timed out %s", it.get("url"))
            return None
        except Exception as e:  # noqa: BLE001 - BlockedUrl or anything odd: skip this story's text, keep the story
            log.info("article skipped %s: %s", it.get("url"), type(e).__name__)
            return None

    results = await aio.gather_bounded([one(it) for it in items], limit=max(1, min(workers, len(items) or 1)),
                                       return_exceptions=True)
    out = []
    for it, r in zip(items, results, strict=True):
        n = dict(it)
        if r and not isinstance(r, Exception):
            n["article"] = r["text"] or r["description"]
            n["image"] = it.get("image") or r["image"]
        out.append(n)
    return out


@aio.dual
async def fetch_image(url: str, client: httpx.AsyncClient | None = None, guard: Guard | None = None,
                      timeout: float = 8.0) -> tuple[bytes, str] | None:  # noqa: ASYNC109 - explicit per-call deadline is part of the API
    """(bytes, content-type) for a real raster image, else None. No SVG (it can carry script), size capped, magic bytes checked."""
    guard = guard or Guard()
    client = client or net.client()
    hdr = {"User-Agent": UA, "Accept": "image/*"}
    try:
        cur = url
        for _ in range(MAX_HOPS + 1):
            await _check(guard, cur)
            r = await client.get(cur, timeout=timeout, follow_redirects=False, headers=hdr)
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                cur = urljoin(cur, r.headers["location"])
                continue
            ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
            if r.status_code >= 400 or ctype not in IMAGE_MAGIC or len(r.content) > MAX_IMAGE:
                return None
            if not r.content.startswith(IMAGE_MAGIC[ctype]):
                return None
            return r.content, ctype
        return None
    except httpx.HTTPError:
        return None
