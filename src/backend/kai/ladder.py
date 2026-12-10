"""Answer ladder (A-L): local -> web -> Claude. Never a bare "I can't": the ladder is exhausted first and the
reply says which tier answered, which sources were used and what it cost.

  1. LOCAL answers with a self-assessment (confidence, needs_web, needs_expert).
  2. WEB (time-sensitive / unsure / complex): date-aware queries -> parallel search + page reads -> cited answer,
     with at most one reflect-on-gaps follow-up search.
  3. CLAUDE (still unsure, complex, or "think harder"): metered; if the budget blocks it, the best lower answer is
     returned with a note.
"""
import inspect
import json
import logging
import re
from dataclasses import dataclass, field

from . import aio, freshness, prompts
from .errors import AppError
from .llm import aw
from .xcall import xcall

log = logging.getLogger("kai.ladder")

MIN_LOCAL_CONF = 0.75
MIN_WEB_CONF = 0.6
MAX_EVIDENCE = 8  # sources fed to a model: keeps local prompts fast and Claude tokens low

_TIME = re.compile(
    r"\b(today|tonight|tomorrow|yesterday|right now|latest|current|currently|recent|recently|news|price|prices|rate|"
    r"score|scores|match|weather|forecast|live (?:score|scores|match|updates?|stream|streaming|blog|coverage|status)|"
    r"breaking|update|updates|schedule|release|launch|trending|"
    r"stock|share price|sensex|nifty|gold|petrol|diesel|202\d)\b|আজ|আজকের|এখন|দাম|খবর|আবহাওয়া|সর্বশেষ", re.I)
_COMPLEX = re.compile(
    r"\b(plan|itinerary|trip|travel|tour|compare|comparison|versus|vs\.?|difference between|which is better|"
    r"pros and cons|should i buy|recommend|budget|analy[sz]e|strategy|step[- ]by[- ]step)\b", re.I)
_STYLE = (("trip", re.compile(r"\b(trip|itinerary|tour|travel plan|vacation|holiday)\b", re.I)),
          ("compare", re.compile(r"\b(compare|comparison|versus|vs\.?|which is better|difference between|pros and cons)\b", re.I)))
_HARDER = re.compile(r"\b(think harder|think deeply|deep dive|be thorough|ask claude|use claude)\b[:,]?\s*", re.I)


@dataclass
class Classification:
    time_sensitive: bool
    complex: bool
    harder: bool
    style: str | None = None


def classify(text: str) -> Classification:
    style = next((n for n, rx in _STYLE if rx.search(text)), None)
    return Classification(bool(_TIME.search(text)) or freshness.is_travel(text), bool(_COMPLEX.search(text)),
                          bool(_HARDER.search(text)), style)


@dataclass
class Answer:
    text: str
    tier: str  # local | web | claude | none
    sources: list = field(default_factory=list)
    steps: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    ext_tokens: int = 0
    local_tokens: int = 0
    confidence: float = 0.0
    style: str | None = None


_LISTY = re.compile(
    r"\b(trains?|flights?|buses|bus|hotels?|restaurants?|places|options|schedules?|timings?|timetable|fares?|prices|"
    r"list|top \d+|best \w+s|routes|plans|courses|colleges|phones|laptops|cars|movies|books|tools|apps)\b|ট্রেন|তালিকা", re.I)
_FACTS = re.compile(r"\d{1,2}:\d{2}|\b\d+\s?(?:h|hr|hrs|hours?|min|mins|minutes?|km)\b|[₹$€£]\s?\d|\b\d{4,5}\b", re.I)
SPECIFIC = ("\n\nYour previous answer was too general. From the evidence, list each item with its details (name, number, "
            "times, duration, price, ...) in a markdown table, one row per item. Do not give booking advice instead. "
            "Answer about exactly the places and names in the question, not similar ones.")


_ROUTE = re.compile(r"\b(?:from\s+)?([a-z][\w.-]{2,})\s+(?:to|-|→)\s+([a-z][\w.-]{2,})\b", re.I)
_NOT_PLACE = frozenset("how what want need going have able used back up down listen talk come get add send move switch reply write say "
                        "explain compare relate refer belong apply happen next close due".split())


def off_route(question: str, answer: str) -> bool:
    """"howrah to puri trains" answered about Purulia: both ends of an "A to B" question must appear as whole words."""
    m = _ROUTE.search(question or "")
    if not m or {m.group(1).lower(), m.group(2).lower()} & _NOT_PLACE:
        return False
    low = (answer or "").lower()
    return not all(re.search(rf"\b{re.escape(w.lower())}\b", low) for w in m.groups())


def _clock(cell: str) -> str:
    """A cell's leading clock time ("06:10 (+6h50m)" -> "06:10"), else the cell itself: a copied time with a note added is still copied."""
    m = re.match(r"\s*(\d{1,2}:\d{2})\b", cell)
    return m.group(1) if m else cell


def table_sane(answer: str, max_rows: int = 12) -> bool:
    """A model-made table must look like data, not a dump: at most `max_rows` rows, no repeated row key, no clock
    time past 23:59 (a small model wrote "28:35")."""
    rows = [ln for ln in (answer or "").splitlines() if ln.strip().startswith("|") and not re.match(r"^\s*\|[\s:|-]+\|\s*$", ln)]
    if len(rows) <= 1:
        return True
    body = rows[1:]
    if len(body) > max_rows:
        return False
    keys = [" ".join(ln.strip().strip("|").split("|")[:2]).strip().lower() for ln in body]
    if len(set(keys)) < len(keys):
        return False
    cells = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in body]
    width = min(len(r) for r in cells)
    for a in range(width):   # one column copied into another (arrival = departure in every row) is made up
        for b in range(a + 1, width):
            same = [_clock(r[a]) == _clock(r[b]) for r in cells if r[a] not in ("", "-") and re.search(r"\d", r[a])]
            if len(same) >= 2 and all(same):
                return False
    return not any(int(h) > 23 or int(m) > 59 for h, m in re.findall(r"\b(\d{1,2}):(\d{2})\b", "\n".join(body)))


def vague(question: str, answer: str, evidence: str) -> bool:
    """A list-type question ("howrah to puri trains") answered without a list or table, while the evidence holds
    concrete facts (times, durations, fares, numbers). `evidence=""` skips the evidence test (used after a retry)."""
    if off_route(question, answer) or not table_sane(answer):
        return True
    if not _LISTY.search(question or ""):
        return False
    lines = (answer or "").splitlines()
    rows = sum(1 for ln in lines if ln.strip().startswith("|")) - 1
    bullets = sum(1 for ln in lines if re.match(r"^\s*(?:[-*•]|\d+[.)])\s+\S", ln))
    if rows >= 3 or bullets >= 3:
        return False
    return evidence == "" or len(_FACTS.findall(evidence)) >= 8


def _json(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
        return d if isinstance(d, dict) else None
    except ValueError:
        return None


def _num(v, default=0.0):
    try:
        return max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return default


class Ladder:
    def __init__(self, llm, profile, evidence, min_local=MIN_LOCAL_CONF, min_web=MIN_WEB_CONF, memory=None, style=None):
        """llm: GatewayLLM-like (.ask); profile: ProfileStore; evidence: fn(queries) -> Result[list of dicts]."""
        self.llm, self.profile, self.evidence = llm, profile, evidence
        self.min_local, self.min_web = min_local, min_web
        self.memory, self.style = memory, style  # memory: MemoryStore | None; style: fn(for_claude) -> str

    # ------------------------------------------------------------------ helpers
    async def _ask(self, ans, kind, prompt, tier=None, ref=""):
        r = await aw(self.llm.ask(kind, prompt, tier=tier, ref=ref, feature="ladder"))
        if r.tier == "claude":
            ans.ext_tokens += r.in_tokens + r.out_tokens
        else:
            ans.local_tokens += r.in_tokens + r.out_tokens
        return r.text

    @staticmethod
    def _evidence_text(items):
        return "\n\n".join(f"[{i}] {it['title']} ({it['url']})\n{(it.get('text') or it.get('snippet') or '')[:2800]}"
                           for i, it in enumerate(items, 1))

    @staticmethod
    def _sources(items):
        return [{"n": i, "title": it["title"], "url": it["url"], "engine": it.get("engine", "web")} for i, it in enumerate(items, 1)]

    async def _evidence(self, queries):
        """Call the evidence fn: async/dual fns are awaited, plain sync ones (network + page reads) run off the loop."""
        fn = self.evidence
        if inspect.iscoroutinefunction(fn) or getattr(fn, "__dual__", False):
            return await fn(queries)
        return await aw(await aio.run_blocking(fn, queries))

    # ---------------------------------------------------------------------- run
    @aio.dual_stream
    async def run(self, question, history="", force_web=False, force_expert=False, ref=""):
        """Yield {"type":"status","text"} progress events, then one {"type":"answer","answer":Answer}."""
        cls = classify(question)
        question = _HARDER.sub("", question).strip() or question
        force_expert = force_expert or cls.harder
        base = await xcall(self.profile.context, user_text=question)
        ctx, ctx_claude = base, base
        try:
            if self.memory is not None:
                ml = await self.memory.acontext(question) if hasattr(self.memory, "acontext") else await aio.run_blocking(self.memory.context, question)
                mc = await self.memory.acontext(question, for_claude=True) if hasattr(self.memory, "acontext") else await aio.run_blocking(self.memory.context, question, for_claude=True)
                ctx = f"{base}\n\n{ml}" if ml else base
                ctx_claude = f"{base}\n\n{mc}" if mc else base
            if self.style is not None:
                sl, sc = await aw(self.style(False)), await aw(self.style(True))
                ctx = f"{ctx}\n\n{sl}" if sl else ctx
                ctx_claude = f"{ctx_claude}\n\n{sc}" if sc else ctx_claude
        except Exception:  # noqa: BLE001 - personalisation must never block an answer
            log.warning("memory/style context failed", exc_info=True)
        conv = f"Conversation so far:\n{history}\n\n" if history else ""
        ans = Answer("", "none", style=cls.style)
        guide = ("\n\n" + prompts.load(f"style_{cls.style}")) if cls.style else ""

        yield {"type": "status", "text": "Thinking…"}
        local_text, conf, need_web, need_expert, local_down = "", 0.0, True, False, False
        try:
            raw = await self._ask(ans, "assess", f"{ctx}\n\n{conv}Question: {question}", ref=ref)
            d = _json(raw)
            if d and str(d.get("answer", "")).strip():
                local_text, conf = str(d["answer"]).strip(), _num(d.get("confidence"))
                need_web, need_expert = bool(d.get("needs_web")), bool(d.get("needs_expert"))
            else:  # model ignored the JSON contract: keep its text as a weak draft
                local_text, conf = (raw or "").strip()[:1500], 0.3
        except AppError as e:
            local_down = True
            ans.steps.append(f"local model unavailable ({e.code})")
            ans.notes.append("The local model was unavailable.")
        ans.steps.append(f"local answer confidence {conf:.2f}" if not local_down else "local skipped")

        web = force_web or cls.time_sensitive or cls.complex or need_web or need_expert or conf < self.min_local
        if not web and not force_expert:
            ans.text, ans.tier, ans.confidence = local_text, "local", conf
            yield {"type": "answer", "answer": ans}
            return

        # ---- web tier
        web_text, web_conf, items = "", 0.0, []
        yield {"type": "status", "text": "Searching the web…"}
        queries = [question]
        try:
            q = _json(await self._ask(ans, "query_writer", f"{ctx}\n\n{conv}Question: {question}", ref=ref)) or {}
            qs = [str(x).strip() for x in q.get("queries", []) if str(x).strip()][:3]
            # the user's own words always run too: a rewritten query once turned "puri" into "Purulia"
            queries = [question] + [x for x in qs if x.lower() != question.lower()][:2] if qs else queries
        except AppError:
            ans.steps.append("query writer skipped")
        found = await self._evidence(queries)
        if not found.ok:
            ans.notes.append(f"Web search failed ({found.error.code}): {found.error.message}")
            ans.steps.append("web search failed")
        else:
            items = list(found.value)[:MAX_EVIDENCE]
            ans.steps.append(f"searched {len(queries)} queries, {len(items)} sources")
            yield {"type": "status", "text": f"Reading {len(items)} sources…"}
            web_text, web_conf, gaps = await self._web_answer(ans, ctx, question + guide, items, ref)
            if web_text and vague(question, web_text, self._evidence_text(items)):
                # a list question answered with generalities while the pages hold the specifics: ask once more, then escalate
                yield {"type": "status", "text": "Pulling out the details…"}
                ans.steps.append("answer too general; asked again for the specifics")
                again, conf2, gaps2 = await self._web_answer(ans, ctx, question + guide + SPECIFIC, items, ref)
                if again and not vague(question, again, ""):
                    web_text, web_conf, gaps = again, conf2, gaps2
                else:
                    web_conf = min(web_conf, self.min_web - 0.01)   # still general: let the next tier try
                    ans.steps.append("still general after a retry")
            if web_text and web_conf < self.min_web and gaps:
                yield {"type": "status", "text": "Checking for missing details…"}
                more = await self._evidence(gaps)
                if more.ok:
                    seen = {i["url"] for i in items}
                    items = (items + [i for i in more.value if i["url"] not in seen])[:MAX_EVIDENCE + 2]
                    ans.steps.append(f"follow-up search added {len(items)} total sources")
                    web_text, web_conf, _ = await self._web_answer(ans, ctx, question + guide, items, ref) or (web_text, web_conf, [])
                    if web_text and vague(question, web_text, ""):   # the follow-up answer gets the same check
                        web_conf = min(web_conf, self.min_web - 0.01)
            if web_text:
                ans.sources = self._sources(items)

        # ---- decide whether Claude is needed
        best_text, best_tier, best_conf = (web_text, "web", web_conf) if web_text else (local_text, "local", conf)
        need_claude = force_expert or cls.complex or need_expert or best_conf < (self.min_web if web_text else self.min_local)
        if not need_claude and best_text:
            ans.text, ans.tier, ans.confidence = best_text, best_tier, best_conf
            yield {"type": "answer", "answer": ans}
            return

        yield {"type": "status", "text": "Asking Claude…"}
        ev = f"Evidence:\n{self._evidence_text(items)}\n\n" if items else ""
        draft = f"Draft answer so far (may be wrong):\n{best_text}\n\n" if best_text else ""
        try:
            text = await self._ask(ans, "expert", f"{ctx_claude}\n\n{conv}{ev}{draft}Question: {question}{guide}", tier="claude", ref=ref)
            ans.text, ans.tier, ans.confidence = text, "claude", 0.9
            ans.steps.append("Claude answered")
            if items:
                ans.sources = self._sources(items)
        except AppError as e:
            ans.steps.append(f"Claude unavailable ({e.code})")
            if e.code == "BUDGET_STOP":
                ans.notes.append("Claude was skipped: your external token budget is reached (raise it in Usage).")
            else:
                ans.notes.append(f"Claude was unavailable ({e.code}).")
            if best_text:
                ans.text, ans.tier, ans.confidence = best_text, best_tier, best_conf
            else:
                ans.text, ans.tier = self._honest(ans), "none"
        yield {"type": "answer", "answer": ans}

    async def _web_answer(self, ans, ctx, question, items, ref):
        try:
            raw = await self._ask(ans, "web_answer", f"{ctx}\n\nQuestion: {question}\n\nEvidence:\n{self._evidence_text(items)}", ref=ref)
        except AppError as e:
            ans.steps.append(f"web answer failed ({e.code})")
            return "", 0.0, []
        d = _json(raw)
        if not d or not str(d.get("answer", "")).strip():
            return raw.strip(), 0.5, []
        gaps = [str(g).strip() for g in d.get("gaps", []) if str(g).strip()][:2]
        return str(d["answer"]).strip(), _num(d.get("confidence")), gaps

    @staticmethod
    def _honest(ans):
        tried = "; ".join(ans.steps) or "nothing ran"
        why = " ".join(ans.notes)
        return (f"I could not get a reliable answer this time. What I tried: {tried}. {why} "
                "Try again in a moment, rephrase, or raise the external token budget if Claude was blocked.").strip()
