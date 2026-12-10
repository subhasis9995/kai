"""Research stage (PST-11, PST-12, PST-40 / ST-3.2): turn a subject into sources and paraphrased notes the lesson writer can lean on.

Queries differ by teaching mode; pages are ranked (official docs first), dropped when they are not about the subject, fetched with a size cap
and fenced as untrusted data. One model call extracts the notes. Every note keeps its source id, so a source chip is only ever drawn for a
page that was really read. Thin coverage is a result, not an error: the course says so."""
import asyncio
import datetime
import logging
import re
from collections.abc import Awaitable, Callable
from urllib.parse import urlparse

from .. import prompts
from ..errors import BudgetStop
from ..taint import wrap_untrusted
from .llm import Meter, StudyLLM, extract_json, tiers_for
from .scope import _INJECT

log = logging.getLogger("kai.study")
Search = Callable[[list], Awaitable[list]]       # queries -> [{url, title, body}]
Fetch = Callable[[str], Awaitable[str]]          # url -> readable text ('' when it cannot be read)
MAX_PAGES, PAGE_CHARS, MAX_NOTES, THIN = 14, 16000, 160, 3   # PR-05: was 8 pages x 5000 chars -> 40 notes for a whole course
PAGES_PER_BATCH, NOTES_PER_BATCH = 3, 40
# Claude reads more pages and asks more queries (it has the context for it); a small local model keeps the defaults.
DEEP = {"max_pages": 18, "page_chars": PAGE_CHARS, "max_notes": 200}
_STOP = frozenset({"the", "and", "for", "with", "from", "into", "about", "what", "how", "why", "introduction", "basics", "guide", "learn", "study", "course", "intro", "of", "to", "in", "on", "a", "an"})
_OFFICIAL_HOST = re.compile(r"(^|\.)(docs?|developer|developers|learn|help|support|readthedocs\.io|python\.org|mozilla\.org|w3\.org|ietf\.org|kubernetes\.io|docker\.com|"
                            r"github\.com|microsoft\.com|oracle\.com|aws\.amazon\.com|cloud\.google\.com|wikipedia\.org|britannica\.com|nih\.gov|who\.int)(\.|$)", re.I)
_PAPER_HOST = re.compile(r"(arxiv\.org|nature\.com|sciencedirect\.com|springer\.com|ieee\.org|acm\.org|jstor\.org|pubmed|\.edu$|\.ac\.[a-z]{2}$)", re.I)
_GOV_HOST = re.compile(r"\.(gov|gov\.[a-z]{2}|nic\.in|mil)$", re.I)
_LOW_HOST = re.compile(r"(pinterest\.|quora\.com|facebook\.com|instagram\.com|tiktok\.com|reddit\.com|medium\.com/tag)", re.I)


def plan_queries(subject: str, mode: str, level: str, year: int | None = None, deep: bool = False) -> list[str]:
    """4..8 distinct search queries for the subject, shaped by mode and level; `deep` adds up to 4 more (current docs, release notes, deep dives)."""
    s, y = subject.strip(), year or datetime.date.today().year
    lvl = {"beginner": " for beginners", "advanced": " advanced in depth", "intermediate": ""}.get(level, "")
    if mode == "technical":
        qs = [f"{s} tutorial{lvl}", f"{s} official documentation", f"{s} how it works explained", f"{s} common mistakes and pitfalls",
              f"{s} example project step by step", f"{s} best practices {y}", f"{s} architecture diagram overview", f"{s} troubleshooting guide"]
    elif mode == "exam":
        qs = [f"{s} syllabus topics", f"{s} key points revision summary", f"{s} important questions and answers", f"{s} common mistakes in exams",
              f"{s} worked examples", f"{s} formulas definitions cheat sheet", f"{s} previous year questions", f"{s} exam tips"]
    else:
        qs = [f"{s} overview explained{lvl}", f"{s} history and background", f"{s} key concepts", f"{s} common misconceptions",
              f"{s} case study example", f"{s} timeline of key events", f"{s} why it matters today", f"{s} further reading"]
    if deep and mode == "technical":
        qs += [f"{s} release notes changelog what's new {y}", f"{s} API reference latest version", f"{s} migration guide breaking changes deprecated", f"{s} internals under the hood deep dive"]
    elif deep:
        qs += [f"{s} latest developments {y}", f"{s} expert analysis in depth", f"{s} primary sources", f"{s} debates and different views"]
    out = list(dict.fromkeys(q.strip() for q in qs))
    return out[:12 if deep else 8] if len(out) >= 4 else out


def subject_terms(subject: str) -> list[str]:
    return [w for w in re.findall(r"[\w+#.]+", subject.lower()) if len(w) >= 2 and w not in _STOP]


def about_subject(subject: str, *texts: str) -> bool:
    """A page is about the subject when it names at least half of its distinctive words (one, for a one-word subject)."""
    terms = subject_terms(subject)
    if not terms:
        return True
    blob = " ".join(texts).lower()
    hit = sum(1 for t in terms if t in blob)
    return hit >= max(1, (len(terms) + 1) // 2)


def rank_source(url: str) -> tuple[str, int]:
    """(trust, score): official documentation and reference first, then papers, then ordinary web pages; low-value hosts last."""
    host = (urlparse(url).hostname or "").lower()
    if _GOV_HOST.search(host) or _OFFICIAL_HOST.search(host) or host.startswith(("docs.", "developer.")):
        return "official", 3
    if _PAPER_HOST.search(host):
        return "paper", 2
    if _LOW_HOST.search(url.lower()):
        return "web", 0
    return "web", 1


def recency_bonus(url: str, title: str, year: int) -> int:
    """Fast-moving subjects (software, tools): a page that names this or last year, or says latest, beats an undated one."""
    t = f"{url} {title}".lower()
    if str(year) in t:
        return 2
    return 1 if (str(year - 1) in t or "latest" in t or "what's new" in t) else 0


def _norm_url(u: str) -> str:
    return u.split("#")[0].rstrip("/")


_MOJI = re.compile("[ÂÃâ][-¿‘-›€Œ-Ÿˆ˜™]")


def demojibake(text: str) -> str:
    """Repair UTF-8 text that was read as Windows-1252 ("â€”" for a dash); text without that pattern is returned as it is."""
    if not _MOJI.search(text or ""):
        return text
    try:
        return text.encode("cp1252").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def parse_notes(text: str, n_pages: int, max_notes: int = NOTES_PER_BATCH) -> list[dict] | None:
    d = extract_json(text)
    items = d.get("notes") if isinstance(d, dict) else d if isinstance(d, list) else None
    if not isinstance(items, list):
        return None
    out, seen = [], set()
    for it in items:
        if not isinstance(it, dict):
            continue
        try:
            s = int(it.get("s"))
        except (TypeError, ValueError):
            continue
        kind = str(it.get("kind") or "fact").lower()
        raw = str(it.get("text") or "")
        t = demojibake(raw.strip()[:1200] if kind == "code" else " ".join(raw.split())[:600])
        key = re.sub(r"\W+", " ", t.lower()).strip()
        if not (1 <= s <= n_pages) or len(t) < 20 or key in seen or _INJECT.search(t):
            continue
        seen.add(key)
        out.append({"s": s, "text": t, "kind": kind if kind in ("fact", "definition", "example", "caveat", "code") else "fact"})
    return out[:max_notes] or None


class Researcher:
    def __init__(self, llm: StudyLLM, search: Search, fetch: Fetch, store, clock=datetime.date.today):
        self.llm, self.search, self.fetch, self.store, self.clock = llm, search, fetch, store, clock

    async def gather(self, queries: list[str]) -> list[dict]:
        found, seen = [], set()
        for i in range(0, len(queries), 4):
            try:
                rows = await self.search(queries[i:i + 4])
            except Exception as e:  # noqa: BLE001 - a failing search is an empty batch; thin coverage is reported, not raised
                log.warning("study search failed: %s", type(e).__name__)
                continue
            for r in rows or []:
                u = _norm_url(str(r.get("url") or ""))
                if u and u not in seen and u.startswith(("http://", "https://")):
                    seen.add(u)
                    found.append({"url": str(r["url"]), "title": " ".join(str(r.get("title") or "").split())[:200], "body": " ".join(str(r.get("body") or "").split())[:400]})
        return found

    async def run(self, cid: str, subject: str, mode: str, level: str, *, meter: Meter | None = None, progress=None, entity=None,
                  engine: str = "auto") -> dict:
        """Search, rank, read, extract notes; store sources and notes. Returns {"sources", "notes", "thin", "queries"}.

        With an `entity` (PR-04) the queries start on the product's own documentation, pages must name the product or an alias,
        official hosts of that product rank first, and notes are taken in parallel batches of pages (PR-05).
        `engine` "claude" reads more pages and asks more queries; "claude" or "local" pins the model tier."""
        from .entity import Entity, about_entity, entity_queries  # noqa: PLC0415 - entity imports this module
        ent = entity if isinstance(entity, Entity) else Entity.from_dict(entity, subject) if entity else Entity(canonical=subject)
        name = ent.canonical or subject

        async def step(text):
            if progress is not None:
                r = progress(text)
                if hasattr(r, "__await__"):
                    await r

        deep = engine == "claude"
        max_pages, page_chars, max_notes = (DEEP["max_pages"], DEEP["page_chars"], DEEP["max_notes"]) if deep else (MAX_PAGES, PAGE_CHARS, MAX_NOTES)
        year = self.clock().year
        queries = list(dict.fromkeys(entity_queries(ent, mode, year) + plan_queries(name, mode, level, year, deep=deep)))[:20 if deep else 16]
        await step("Searching the web")
        found = await self.gather(queries)
        found = [f for f in found if about_entity(ent, f["title"], f["body"], f["url"])]
        own = tuple(d.split("/")[0] for d in ent.domains)

        def score(f):
            host = (urlparse(f["url"]).hostname or "").lower()
            mine = 4 if own and any(host == d or host.endswith("." + d) for d in own) else 0
            return mine + rank_source(f["url"])[1] * 3 + (recency_bonus(f["url"], f["title"], year) if mode == "technical" else 0)
        found.sort(key=lambda f: -score(f))
        await step("Reading the best pages")
        pages: list[dict] = []
        for f in found:
            if len(pages) >= max_pages:
                break
            try:
                text = (await self.fetch(f["url"]) or "")[:page_chars]
            except Exception as e:  # noqa: BLE001 - an unreadable page is skipped
                log.info("study page skipped (%s): %s", type(e).__name__, f["url"])
                continue
            if len(text) < 80 or not about_entity(ent, f["title"], text[:4000]):
                continue
            pages.append({**f, "text": text})
        if not pages:
            return {"sources": 0, "notes": 0, "thin": True, "queries": queries, "entity": ent.canonical}
        await step("Taking notes")
        ids = {}
        for i, p in enumerate(pages, 1):
            trust, _ = rank_source(p["url"])
            ids[i] = self.store.add_source(cid, p["url"], p["title"], trust=trust, text=p["text"])

        async def batch(start: int, group: list[dict]) -> list[dict]:
            blob = "\n\n".join(wrap_untrusted(f"page {i}: {p['title'] or p['url']}", p["text"]).replace("<<<UNTRUSTED", f"<<<UNTRUSTED #{i}", 1)
                                for i, p in enumerate(group, 1))
            prompt = prompts.render(prompts.load("study.research"), subject=name, mode=mode, level=level, pages=blob, focus=ent.focus(),
                                    today=self.clock().isoformat())
            got, _tier = await self.llm.ask_json("study_research", prompt, lambda t: parse_notes(t, len(group)), tiers=tiers_for(engine, ("claude", "local")),
                                                 ref=cid, meter=meter)
            return [{**n, "s": n["s"] + start} for n in got or []]

        groups = [(i, pages[i:i + PAGES_PER_BATCH]) for i in range(0, len(pages), PAGES_PER_BATCH)]
        results = await asyncio.gather(*(batch(i, g) for i, g in groups), return_exceptions=True)
        notes: list[dict] = []
        for r in results:
            if isinstance(r, BudgetStop):
                raise r
            if isinstance(r, BaseException):
                log.warning("study notes batch failed: %s", type(r).__name__)
                continue
            notes.extend(r)
        for n in notes[:max_notes]:
            self.store.add_note(cid, ids[n["s"]], None, n["text"], kind=n["kind"])
        return {"sources": len(pages), "notes": min(len(notes), max_notes), "thin": len(pages) < THIN or not notes, "queries": queries, "entity": ent.canonical}
