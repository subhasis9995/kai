"""Morning brief (A-S2): code gathers the data, the LLM only writes prose, and a plain-headlines fallback always ships.

Cards produced per day (idempotent by uid, so 'Refresh now' updates in place and keeps read/star state):
greeting (name, date, weather, thought of the day), one news card per category (local / politics / business / tech),
an optional Claude 'top 5' (opt-in, budget-aware). A failing source shows up as a visible info card, never silence."""
import datetime
import difflib
import logging
import re
import time

from . import aio, articles, stories
from .ai_news import call
from .errors import AppError, ProviderDown
from .log import event

log = logging.getLogger("kai.brief")

THOUGHT_WINDOW_DAYS = 60
FALLBACK_THOUGHTS = [
    "Begin with the smallest useful step; momentum will do the rest.",
    "Calm attention on one thing beats scattered effort on ten.",
    "Progress is quiet: keep showing up and let the days add up.",
    "Ask a better question today than you asked yesterday.",
    "A clear plan, a kind word and a finished task make a good day.",
    "Rest is part of the work, not the opposite of it.",
    "Be curious before being certain.",
    "Do the hard thing first; the rest of the day feels lighter.",
    "Small honest improvements compound into large ones.",
    "Listen well today: half of wisdom is paying attention.",
    "Finish what matters, let go of what does not.",
    "Your energy is limited; spend it where it grows something.",
]
LABELS = {"politics": "India politics", "business": "India business", "tech": "Tech", "goodnews": "Good news"}
NEWS_CATEGORIES = ("local", "politics", "business", "tech", "goodnews")
ALWAYS_ON = ("local", "goodnews")   # local needs a city; good news needs no opt-in
WOW = re.compile(r"\b(cure[sd]?|rescue[sd]?|reunit\w*|breakthrough|record|first[- ]ever|saved|saves|donat\w*|miracle|recover\w*|"
                 r"free|plant\w*|restor\w*|kindness|hero|survivor|schools?|clean|milestone|discover\w*|adopt\w*|volunteer\w*)\b", re.I)
STORY_MAX = 8
GLOOM = re.compile(r"\b(?:election|elections|vote|voting|minister|party|parliament|war|attack|attacks|killed|dead|death|dies|died|crash|fire|collapse[sd]?|accident|arrest\w*|murder\w*|scam|court|trump|modi)\b", re.I)
SCHEMA = "create table if not exists thought(day text primary key, text text not null);"


def greeting_line(name: str, day, lang="en", part="morning") -> str:
    if lang == "bn":
        word = {"morning": "শুভ সকাল", "afternoon": "শুভ অপরাহ্ন", "evening": "শুভ সন্ধ্যা"}[part]
        return f"{word}, {name}!" if name else f"{word}!"
    word = f"Good {part}"
    return f"{word}, {name}!" if name else f"{word}!"


def _norm(t):
    return re.sub(r"[^a-z0-9ঀ-৿ ]", "", t.lower()).strip()


class Briefer:
    def __init__(self, cards, profile, llm, gather, weather, audit, notifier, store, enrich=None):
        """gather(category, city, lang) -> (items, failures); weather(city) -> Result."""
        self.cards, self.profile, self.llm, self.gather, self.weather = cards, profile, llm, gather, weather
        self.audit, self.notifier, self.st = audit, notifier, store
        self.executive = None   # PD-41: `executive.Executive` - Top 3 today + weekly review
        self.enrich = enrich   # fn(items) -> items with 'article' text and 'image'; None keeps the headline-only behaviour
        store.conn.executescript(SCHEMA)

    # ----------------------------------------------------------------- thought
    def _recent_thoughts(self, day):
        lo = (day - datetime.timedelta(days=THOUGHT_WINDOW_DAYS)).isoformat()
        return [r["text"] for r in self.st.conn.execute(
            "select text from thought where day>? and day<? order by day desc", (lo, day.isoformat()))]

    async def thought_of_the_day(self, day, lang="en") -> str:
        row = await self.st.atx(lambda c: c.execute("select text from thought where day=?", (day.isoformat(),)).fetchone())
        if row:
            return row["text"]
        recent = self._recent_thoughts(day)
        seen = [_norm(t) for t in recent]
        ctx = self.profile.context(today=day, lang=lang)
        chosen = None
        for _ in range(3):
            try:
                r = await call(self.llm.ask, "thought", f"{ctx}\n\nRecent thoughts (do not repeat):\n" + "\n".join(f"- {t}" for t in recent[:10]),
                                 feature="brief", ref=f"thought:{day}")
            except AppError as e:
                log.warning("thought generation failed: %s", e.code)
                break
            cand = r.text.strip().strip('"').strip()
            if cand and not any(difflib.SequenceMatcher(None, _norm(cand), s).ratio() > 0.8 for s in seen):
                chosen = cand
                break
        if not chosen:
            pool = [t for t in FALLBACK_THOUGHTS if _norm(t) not in seen] or FALLBACK_THOUGHTS
            chosen = pool[day.toordinal() % len(pool)]
        await self.st.atx(lambda c: c.execute("insert or replace into thought(day,text) values(?,?)", (day.isoformat(), chosen)))
        return chosen

    # ------------------------------------------------------------------ cards
    async def _greeting(self, day, hour, p):
        part = "morning" if hour < 12 else "afternoon" if hour < 17 else "evening"
        title = greeting_line(p.name, day, p.brief_language, part)
        parts = [day.strftime("%A, %d %B %Y")]
        if p.city:
            w = await call(self.weather, p.city)
            if w.ok:
                parts.append(w.value["summary"])
            else:
                log.info("weather unavailable: %s", w.error.code)
        thought = await self.thought_of_the_day(day, p.brief_language)
        parts.append(f"> {thought}")
        dream_ideas = self.cards.list(day=day.isoformat(), kind="idea", category="cognitive")
        if dream_ideas:
            parts.append(f"**Overnight Cognitive Insight:**\n- {dream_ideas[0]['title']}")
        self.cards.upsert(uid=f"greeting:{day}", day=day.isoformat(), kind="greeting", category="greeting", title=title,
                          body="\n\n".join(parts))
        return title, thought

    @staticmethod
    def _wow(it) -> int:
        return len(WOW.findall(f"{it['title']} {it.get('summary', '')}"))

    @classmethod
    def _pick_goodnews(cls, items, n=STORY_MAX, per_source=3):
        """Most uplifting first across ALL candidates (not just the newest), at most `per_source` per outlet so it stays varied."""
        keep = [it for it in items if not GLOOM.search(f"{it['title']} {it.get('summary', '')}")]   # politics and tragedy are not "good news"
        ranked = sorted(keep, key=lambda it: -cls._wow(it))        # stable: newest first among equals
        out, seen = [], {}
        for it in ranked:
            if seen.get(it["source"], 0) < per_source:
                seen[it["source"]] = seen.get(it["source"], 0) + 1
                out.append(it)
            if len(out) == n:
                break
        return out

    @staticmethod
    def _tidy(text: str) -> str:
        """Drop the filler small models add when a detail is missing ("No date is given.", "This affects ...")."""
        return stories.tidy(text)

    async def _story_summaries(self, day, cat, label, top, ctx) -> tuple[list[dict], bool]:
        """[{text, basis}] per story, written from the article itself (stories.summarise). Never empty: the article lead
        or feed snippet is the fallback. The bool says whether any came from the model."""
        if not any(it.get("article") for it in top):
            return [{"text": articles.lead(it.get("summary") or "", 3, 360), "basis": "feed"} for it in top], False
        out = await stories.summarise(self.llm.ask, ctx, label, top, ref=f"story:{day}:{cat}")
        return out, any(o["basis"] == "article" for o in out)

    async def _category(self, day, cat, items, p, ctx):
        top = self._pick_goodnews(items) if cat == "goodnews" else items[: (STORY_MAX if self.enrich else 8)]
        label = f"{p.city} today" if cat == "local" else LABELS[cat]
        stories_, llm_ok = None, False
        if self.enrich is not None:
            try:
                top = await call(self.enrich, top)
            except Exception:  # noqa: BLE001 - reading pages must never break the brief
                log.warning("article enrichment failed for %s", cat, exc_info=True)
            stories_, llm_ok = await self._story_summaries(day, cat, label, top, ctx)
        texts = [x["text"] for x in stories_] if stories_ else None
        numbered = "\n".join(
            f"[{i}] {it['title']}" + (f" - {(texts[i - 1] if texts else it.get('summary', ''))[:300]}" if (texts or it.get("summary")) else "") + f" ({it['source']})"
            for i, it in enumerate(top, 1))
        tier, tokens = "local", 0
        try:
            r = await call(self.llm.ask, "brief", f"{ctx}\n\nSection: {label}\n\nItems:\n{numbered}", feature="brief", ref=f"brief:{day}:{cat}")
            summary, tokens = r.text.strip(), r.in_tokens + r.out_tokens
        except AppError as e:
            log.warning("brief summary for %s failed: %s", cat, e.code)
            if texts:   # the stories already carry real text: show it instead of an apology
                summary = "\n".join(f"- {it['title']}: {texts[i]} [{i + 1}]" for i, it in enumerate(top[:4]))
                tier = "local" if llm_ok else "extract"
            else:
                summary, tier = "_Summary unavailable right now, headlines only._", "none"
        heads = "\n".join(f"- [{it['title']}]({it['url']}) - {it['source']}" + (f" (+{len(it['also'])})" if it.get("also") else "")
                          for it in top)
        sources = [{"n": i, "title": it["title"], "url": it["url"], "source": it["source"], "published": it["published"],
                    "summary": (texts[i - 1] if texts else it.get("summary", ""))[:600], "image": it.get("image", ""),
                    "basis": stories_[i - 1]["basis"] if stories_ else "feed"}
                   for i, it in enumerate(top, 1)]
        self.cards.upsert(uid=f"brief:{day}:{cat}", day=day.isoformat(), kind="news", category=cat, title=label,
                          body=f"{summary}\n\n**Headlines**\n{heads}", sources=sources, tier=tier, tokens=tokens)
        return summary

    def _failure_card(self, day, cat, failures, p):
        label = f"{p.city} today" if cat == "local" else LABELS[cat]
        who = ", ".join(f"{f['source']} ({f['code']})" for f in failures[:4])
        self.cards.upsert(uid=f"brief:{day}:{cat}", day=day.isoformat(), kind="info", category=cat, title=f"{label}: not available",
                          body=f"Could not fetch {label} news right now. Sources: {who}. It will be retried automatically; "
                               "use Refresh to try again.")

    # -------------------------------------------------------------------- job
    @aio.dual
    async def morning_brief(self, day, hour=7):
        """Build the day's cards. Feeds for all sections download concurrently; a failing section is isolated.
        Cancellation propagates. Raises ProviderDown when no section could be fetched."""
        p = self.profile.get()
        lang, t0 = p.brief_language, time.monotonic()
        ctx = self.profile.context(today=day, lang=lang)
        topics = set(p.topics)
        cats = [c for c in NEWS_CATEGORIES if (c in topics or c in ALWAYS_ON) and (c != "local" or p.city.strip())]
        ok, failed, summaries = 0, 0, []
        # Download every section's feeds at the same time (they are network-bound); the local model then writes them one by one.
        fetched = await aio.gather_bounded([call(self.gather, c, p.city, lang) for c in cats], limit=max(1, len(cats)),
                                           return_exceptions=True)
        for cat, res in zip(cats, fetched, strict=True):
            if isinstance(res, AppError):
                items, failures = [], [{"source": cat, "code": res.code}]
            elif isinstance(res, Exception):  # one broken source must not stop the other sections
                log.warning("gather failed for %s", cat, exc_info=res)
                items, failures = [], [{"source": cat, "code": "INTERNAL"}]
            else:
                items, failures = res
            if items:
                summaries.append(f"## {cat}\n" + await self._category(day, cat, items, p, ctx))
                ok += 1
            elif failures:
                self._failure_card(day, cat, failures, p)
                failed += 1
        title, thought = await self._greeting(day, hour, p)
        await self._plan_cards(day)
        if await self.st.a.get_setting("brief.claude_top5", False) and summaries:
            await self._top5(day, "\n\n".join(summaries), ctx)
        ms = (time.monotonic() - t0) * 1000
        if cats and ok == 0 and failed:
            self.audit.record("scheduler", "brief.run", str(day), "fail", "PROVIDER_DOWN", ms, {"failed": failed})
            raise ProviderDown("No news source could be reached.", "Check your internet connection; it will retry.")
        self.audit.record("scheduler", "brief.run", str(day), "ok", None, ms, {"sections": ok, "failed": failed})
        event(log, logging.INFO, "morning brief ready", sections=ok, failed=failed)
        await call(self.notifier.notify, title, thought, kind="greeting", day=str(day))

    async def _plan_cards(self, day):
        """PD-41 / DB-X3: "Top 3 for today" from `Executive.rank`, plus the weekly review on Sundays. Never fails the brief."""
        if self.executive is None:
            return
        try:
            top = await aio.run_blocking(self.executive.top_card)
            if top:
                self.cards.upsert(uid=f"brief:{day}:top3", day=day.isoformat(), kind="info", category="top3", title=top[0], body=top[1])
            if day.weekday() == 6:
                t, body = await aio.run_blocking(self.executive.weekly_review)
                self.cards.upsert(uid=f"brief:{day}:week", day=day.isoformat(), kind="info", category="weekly", title=t, body=body)
        except Exception:  # noqa: BLE001 - planning cards are a bonus
            log.warning("brief: plan cards failed", exc_info=True)

    async def _top5(self, day, sections, ctx):
        try:
            r = await call(self.llm.ask, "top5", f"{ctx}\n\n{sections}", tier="claude", feature="brief", ref=f"top5:{day}")
        except AppError as e:  # budget stop / Claude down must never fail the brief
            self.audit.record("system", "brief.top5", str(day), "skipped", e.code)
            return
        self.cards.upsert(uid=f"brief:{day}:top5", day=day.isoformat(), kind="news", category="top5", title="Top 5 for you today",
                          body=r.text.strip(), tier="claude", tokens=r.in_tokens + r.out_tokens)
