"""AI research digest (A-S3): arXiv + Hugging Face papers + Hacker News + lab blogs -> ranked cards.

Only fetched text is summarised. If the LLM fails, plain cards (source abstracts) still ship."""
import hashlib
import inspect
import json
import logging
import re
import time

from . import aio, stories
from .errors import AppError, ProviderDown

log = logging.getLogger("kai.ai_news")

LABS = ("openai", "deepmind", "anthropic", "hugging face blog", "meta ai", "google ai", "mistral", "nvidia")
_KEY = re.compile(r"\b(agent|agents|reasoning|open[- ]source|benchmark|llm|multimodal|small model|fine[- ]tun|rl|rlhf|safety|"
                  r"release|released|launch|model)\b", re.I)
TOP_N, CARD_N = 12, 6


def _score(i) -> float:
    src, s = i["source"].lower(), 0.0
    if any(l in src for l in LABS):
        s += 3.0
    elif "hugging face papers" in src:
        s += 1.5 + min(i.get("score", 0), 200) / 40
    elif "hacker news" in src:
        s += 1.0 + min(i.get("score", 0), 400) / 80
    else:
        s += 0.5
    s += min(len(_KEY.findall(i["title"])), 3) * 0.3
    return s


def rank(items):
    return sorted(items, key=lambda i: (_score(i), i["published"] or ""), reverse=True)


def _cat(src):
    s = src.lower()
    if any(l in s for l in LABS):
        return "lab"
    if "hacker news" in s:
        return "community"
    return "paper"


async def call(fn, /, *args, **kwargs):
    """Call an injected seam (llm.ask, gather, notifier, ...) that may be sync (tests/legacy) or async, and await the
    result when it is awaitable. Sync seams run inline: they must be cheap (the async ones are the real path)."""
    r = fn(*args, **kwargs)
    return await r if inspect.isawaitable(r) else r


class AINews:
    def __init__(self, cards, profile, llm, gather, audit, enrich=None):
        """gather(category, city, lang) -> (items, failures). enrich(items) -> items with 'article' text and 'image'
        (articles.enrich); None keeps feed-snippet-only summaries."""
        self.cards, self.profile, self.llm, self.gather, self.audit, self.enrich = cards, profile, llm, gather, audit, enrich

    @aio.dual
    async def run(self, day) -> int:
        """Build the AI digest cards for `day`. Cancellation propagates; typed errors (ProviderDown) surface to the scheduler."""
        p, t0 = self.profile.get(), time.monotonic()
        items, failures = await call(self.gather, "ai", p.city, p.brief_language)
        ranked = rank(items)[:TOP_N]
        if not ranked:
            if failures:
                self.audit.record("scheduler", "ai_news.run", str(day), "fail", failures[0]["code"])
                raise ProviderDown("No AI news source could be reached.", "It will retry automatically.")
            self.cards.upsert(uid=f"ai:{day}:digest", day=day.isoformat(), kind="info", category="digest",
                              title="AI today", body="No new AI items found in the last day.")
            return 1
        ctx = self.profile.context(today=day, lang=p.brief_language)
        story = [None] * len(ranked)   # per item {text, basis}, written from the article itself when it could be read
        if self.enrich is not None:
            try:
                ranked = await call(self.enrich, ranked)
            except Exception:  # noqa: BLE001 - reading pages must never break the digest
                log.warning("article enrichment failed for AI news", exc_info=True)
            story = await stories.summarise(self.llm.ask, ctx, "AI news", ranked, ref=f"ai-story:{day}", feature="ai_news")
        numbered = "\n".join(f"[{i}] {it['title']} ({it['source']}) - {(story[i - 1]['text'] if story[i - 1] else it['summary'])[:300]}"
                             for i, it in enumerate(ranked, 1))
        summary, gists, tier, tokens = None, {}, "none", 0
        try:
            r = await call(self.llm.ask, "ai_digest", f"{ctx}\n\nItems:\n{numbered}", feature="ai_news", ref=f"ai:{day}")
            tokens = r.in_tokens + r.out_tokens
            m = re.search(r"\{.*\}", r.text, re.S)
            d = json.loads(m.group(0)) if m else {}
            bullets = d.get("summary") or []
            summary = "\n".join(b if b.strip().startswith(("-", "*")) else f"- {b}" for b in bullets) if bullets else None
            gists = {str(k): str(v) for k, v in (d.get("gists") or {}).items()}
            tier = "local"
        except (AppError, ValueError, AttributeError) as e:
            log.warning("ai digest summarisation failed: %s", type(e).__name__)
        top_lines = "\n".join(f"- [{it['title']}]({it['url']}) - {it['source']}" for it in ranked[:8])
        body = (summary or "_Summary unavailable right now, top items only._") + f"\n\n**Top items**\n{top_lines}"
        self.cards.upsert(uid=f"ai:{day}:digest", day=day.isoformat(), kind="ai", category="digest", title="AI today", body=body,
                          sources=[{"n": i, "title": it["title"], "url": it["url"], "source": it["source"],
                                    "summary": story[i - 1]["text"] if story[i - 1] else (gists.get(str(i)) or it["summary"][:280]),
                                    "image": it.get("image", ""), "basis": story[i - 1]["basis"] if story[i - 1] else "feed"}
                                   for i, it in enumerate(ranked, 1)], tier=tier, tokens=tokens)
        n = 1
        for idx, it in enumerate(ranked[:CARD_N], 1):
            gist = gists.get(str(idx)) or ""
            if story[idx - 1]:
                text = story[idx - 1]["text"]
            else:
                text = "\n\n".join(x for x in (gist, it["summary"] if it["summary"] and it["summary"] != gist else "") if x)
            uid = f"ai:{day}:{hashlib.sha1(it['url'].encode()).hexdigest()[:10]}"
            self.cards.upsert(uid=uid, day=day.isoformat(), kind="ai", category=_cat(it["source"]), title=it["title"],
                              body=(text or it["title"]) + f"\n\n[{it['source']}]({it['url']})",
                              sources=[{"n": 1, "title": it["title"], "url": it["url"], "source": it["source"], "summary": text[:600],
                                        "image": it.get("image", ""), "basis": story[idx - 1]["basis"] if story[idx - 1] else "feed"}], tier=tier)
            n += 1
        self.audit.record("scheduler", "ai_news.run", str(day), "ok", None, (time.monotonic() - t0) * 1000, {"cards": n})
        return n
