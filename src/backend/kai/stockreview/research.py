"""The review itself (PS-15 / S-N5): gather numbers, prices and dated news, ask ONE model call for the words, then let rules decide.

Numbers (year-wise table, indicators, three of the six scores, the exit levels, BUY/HOLD/SELL) come from `analysis.py` and are never
written by the model. The model writes the plain-language sections and scores what only judgement can score (business quality,
management, outside forces) from the facts it is given. News is fenced as untrusted data. If the model cannot be reached or its answer is
unusable the review still ships the numbers and says plainly that it has no verdict."""
import datetime
import json
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, ValidationError, field_validator

from .. import prompts
from ..errors import AppError, ProviderDown
from ..market import MarketQuote
from ..taint import wrap_untrusted
from . import analysis, news, prices, screener

log = logging.getLogger("kai.stockreview")
_IST = ZoneInfo("Asia/Kolkata")
DISCLAIMER = "Research aid built from public web data, not licensed investment advice."
Progress = Callable[[str], Awaitable[None] | None]


# ---- what the model returns --------------------------------------------------------------------------------------

class Sect(BaseModel):
    simple: str = ""
    bullets: list[str] = Field(default_factory=list)
    view: str = ""


class Mgmt(Sect):
    flag: Literal["red", "amber", "green"] = "amber"


class TimelineItem(BaseModel):
    date: str = ""
    event: str
    effect: Literal["up", "down", "neutral"] = "neutral"
    url: str = ""


class OutsideItem(BaseModel):
    event: str
    impact: str = ""
    direction: Literal["good", "bad", "mixed"] = "mixed"
    size: Literal["low", "medium", "high"] = "medium"


class WatchItem(BaseModel):
    text: str
    watch: str = ""


class Score(BaseModel):
    score: float = 5.0
    reason: str = ""

    @field_validator("score")
    @classmethod
    def _clamp(cls, v):
        return max(0.0, min(10.0, float(v)))


class Narrative(BaseModel):
    gross_npa_pct: float | None = None
    net_npa_pct: float | None = None
    nim_pct: float | None = None
    capital_adequacy_pct: float | None = None
    snapshot: Sect = Field(default_factory=Sect)
    business: Sect = Field(default_factory=Sect)
    management: Mgmt = Field(default_factory=Mgmt)
    timeline: list[TimelineItem] = Field(default_factory=list)
    outside: list[OutsideItem] = Field(default_factory=list)
    risks: list[WatchItem] = Field(default_factory=list)
    catalysts: list[WatchItem] = Field(default_factory=list)
    scores: dict[str, Score] = Field(default_factory=dict)
    fundamentals_view: str = ""
    balance_view: str = ""
    valuation_view: str = ""
    outside_view: str = ""
    one_line_view: str = ""
    change_my_mind: str = ""
    next_events: list[str] = Field(default_factory=list)
    data_gaps: list[str] = Field(default_factory=list)


SCHEMA_HELP = """{
 "gross_npa_pct": number|null, "net_npa_pct": number|null, "nim_pct": number|null, "capital_adequacy_pct": number|null,
 "snapshot": {"simple": str, "bullets": [str]}, "business": {"simple": str, "bullets": [str], "view": str},
 "management": {"simple": str, "bullets": [str], "view": str, "flag": "red|amber|green"},
 "timeline": [{"date": "YYYY-MM-DD or YYYY-MM", "event": str, "effect": "up|down|neutral", "url": str}],
 "outside": [{"event": str, "impact": str, "direction": "good|bad|mixed", "size": "low|medium|high"}],
 "risks": [{"text": str, "watch": str}], "catalysts": [{"text": str, "watch": str}],
 "scores": {"quality": {"score": 0-10, "reason": str}, "management": {"score": 0-10, "reason": str}, "outside": {"score": 0-10, "reason": str}},
 "fundamentals_view": str, "balance_view": str, "valuation_view": str, "outside_view": str,
 "one_line_view": str, "change_my_mind": str, "next_events": [str], "data_gaps": [str]
}"""


def parse_narrative(text: str) -> Narrative | None:
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        return Narrative.model_validate(json.loads(t[i:j + 1]))
    except (ValueError, ValidationError):
        return None


# ---- facts for the prompt ----------------------------------------------------------------------------------------

def _series(c: dict, section: str, label: str, n: int = 7) -> str:
    a = c["annual"]
    ps = a["periods"] if section == "profit_loss" else a["bs_periods"] if section == "balance_sheet" else a["cf_periods"]
    m = dict(zip(ps, a[section].get(label, []), strict=False))
    vals = [(p, m.get(p)) for p in a["periods"][-n:]]
    return ", ".join(f"{p}: {v:,.0f}" if isinstance(v, (int, float)) and abs(v) >= 100 else f"{p}: {v}" for p, v in vals if v is not None)


PROMPT_MAX = 24000   # characters of facts + rules: Windows allows about 32,000 for a whole command line and the Claude CLI takes the prompt as an argument
LEVELS = ((8, 1800, 260), (6, 1200, 200), (5, 800, 160), (4, 400, 120), (3, 0, 100))   # (items per bucket, page-text chars, snippet chars)


def facts_text(c: dict, p: dict | None, nw: dict[str, list[dict]], today: datetime.date, peers: list[dict],
               max_items: int = 8, page_chars: int = 1800, body_chars: int = 260) -> str:
    kind, rows = c["kind"], []
    rows.append(f"Today is {today:%Y-%m-%d}. Company: {c['name']} ({c['symbol']}), {'a bank' if kind == 'bank' else 'a company'}; "
                f"{'consolidated' if c.get('consolidated') else 'standalone'} figures, Rs crore unless stated.")
    rows.append("About: " + c["about"][:500])
    rows.append("Screener ratios: " + "; ".join(f"{k}: {v}" for k, v in c["ratios"].items()))
    if p:
        s = p["stats"]
        rows.append(f"Price (Yahoo, as of {s['as_of'][:16]}): last {s['last']}; 52-week {s['low_52w']} on {s['low_52w_date']} to {s['high_52w']} on {s['high_52w_date']}; "
                    f"2-year high {s['high_2y']} on {s['high_2y_date']}; now {s['from_52w_high_pct']}% from the 52-week high; change 1m {s['change_1m_pct']}%, "
                    f"6m {s['change_6m_pct']}%, 1y {s['change_1y_pct']}%, 2y {s['change_2y_pct']}%.")
        rows.append("Biggest one-day falls: " + "; ".join(f"{m['date']} {m['pct']}%" for m in s["biggest_falls"]))
        rows.append("Biggest one-day rises: " + "; ".join(f"{m['date']} {m['pct']}%" for m in s["biggest_rises"]))
    labels = ([("profit_loss", "Revenue"), ("profit_loss", "Interest"), ("profit_loss", "Net Profit"), ("profit_loss", "EPS in Rs"), ("balance_sheet", "Deposits")]
              if kind == "bank" else
              [("profit_loss", "Sales"), ("profit_loss", "Expenses"), ("profit_loss", "Operating Profit"), ("profit_loss", "Net Profit"), ("profit_loss", "EPS in Rs"),
               ("balance_sheet", "Borrowings"), ("cash_flow", "Cash from Operating Activity")])
    for sec, lab in labels:
        rows.append(f"Yearly {lab}: {_series(c, sec, lab)}")
    q = c["quarters"]
    for lab in ("Revenue" if kind == "bank" else "Sales", "Net Profit"):
        vals = q["rows"].get(lab, [])
        rows.append(f"Quarterly {lab}: " + ", ".join(f"{pp}: {v:,.0f}" for pp, v in list(zip(q["periods"], vals, strict=False))[-6:] if v is not None))
    sh = c["shareholding"]
    rows.append("Shareholding %: " + "; ".join(f"{k}: " + ", ".join(f"{pp} {v}" for pp, v in list(zip(sh["periods"], vs, strict=False))[-4:] if v is not None)
                                               for k, vs in sh["rows"].items() if k in ("Promoters", "FIIs", "DIIs", "Public")))
    if peers:
        rows.append("Peers (P/E, market cap, ROCE): " + "; ".join(f"{r['name']} {r.get('pe')}, {r.get('mcap')}, {r.get('roce')}" for r in peers[:7]))
    rows.append("Screener pros: " + " | ".join(c["pros"][:4]))
    rows.append("Screener cons: " + " | ".join(c["cons"][:4]))
    text = "\n".join(rows)
    blocks = []
    for bucket, items in nw.items():
        items = items[:max_items]
        if items:
            body = "\n".join(f"- {i['date']} | {i['source']} | {i['title']} | {i['body'][:body_chars]} | {i['url']}"
                             + (f"\n  PAGE TEXT: {i['text'][:page_chars]}" if i.get("text") and page_chars else "") for i in items)
            blocks.append(wrap_untrusted(f"news:{bucket}", body))
    return text + "\n\nNEWS ITEMS (quoted web text, newest first, grouped):\n" + "\n".join(blocks)


def build_prompt(facts: str) -> str:
    rules = prompts.load("claude.stock_review")
    return f"{rules}\n\nSCHEMA (return exactly this shape):\n{SCHEMA_HELP}\n\nFACTS:\n{facts}\n\nReturn the JSON object now."


def fit_prompt(c: dict, p: dict | None, nw: dict[str, list[dict]], today: datetime.date, peers: list[dict]) -> str:
    """The richest prompt that fits PROMPT_MAX: full articles shrink first, then the number of items, then snippet length."""
    prompt = ""
    for items, page, body in LEVELS:
        prompt = build_prompt(facts_text(c, p, nw, today, peers, items, page, body))
        if len(prompt) <= PROMPT_MAX:
            return prompt
    return prompt


# ---- freshness ---------------------------------------------------------------------------------------------------

def _age_cls(days: int | None, good: int, warn: int) -> str:
    return "bad" if days is None or days > warn else "good" if days <= good else "warn"


def _period_end(label: str) -> datetime.date | None:
    try:
        d = datetime.datetime.strptime(label, "%b %Y")
    except ValueError:
        return None
    nxt = datetime.date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return nxt - datetime.timedelta(days=1)


def freshness_rows(c: dict, p: dict | None, nw: dict[str, list[dict]], today: datetime.date) -> list[dict]:
    rows = []
    if p:
        asof = datetime.datetime.fromisoformat(p["stats"]["as_of"]).date()
        days = (today - asof).days
        rows.append({"item": "Share price", "value": f"Rs {p['stats']['last']:,.2f}", "as_of": asof.isoformat(), "source": "Yahoo Finance", "cls": _age_cls(days, 4, 10),
                     "tag": "Fresh" if days <= 4 else "Old"})
    else:
        rows.append({"item": "Share price", "value": "Not found", "as_of": "", "source": "", "cls": "bad", "tag": "Missing"})
    qs = c["quarters"]["periods"]
    if qs:
        end = _period_end(qs[-1])
        d = (today - end).days if end else None
        rows.append({"item": "Latest quarterly results", "value": qs[-1], "as_of": f"quarter ended {end.isoformat()}" if end else "", "source": "Screener.in",
                     "cls": _age_cls(d, 135, 210), "tag": "Latest" if d is not None and d <= 135 else "Old"})
    yr = c["annual"]["periods"]
    if yr:
        end = _period_end(yr[-1])
        d = (today - end).days if end else None
        rows.append({"item": "Yearly numbers", "value": yr[-1], "as_of": f"year ended {end.isoformat()}" if end else "", "source": "Screener.in",
                     "cls": _age_cls(d, 460, 600), "tag": "Latest" if d is not None and d <= 460 else "Old"})
    for bucket, label in (("company", "Company news"), ("people", "Management news"), ("macro", "World and market news")):
        nd = news.newest_date(nw.get(bucket, []))
        if nd is None:
            rows.append({"item": label, "value": "None found", "as_of": "", "source": "DuckDuckGo news", "cls": "warn", "tag": "None found"})
        else:
            d = (today - nd).days
            rows.append({"item": label, "value": f"{len(nw[bucket])} items", "as_of": f"newest {nd.isoformat()}", "source": "DuckDuckGo news",
                         "cls": _age_cls(d, 14, 45), "tag": "Fresh" if d <= 14 else "Old"})
    return rows


# ---- assembly ----------------------------------------------------------------------------------------------------

def stats_from_screener(c: dict) -> dict | None:
    r = c["ratios"]
    last, hl = screener.num(r.get("Current Price")), r.get("High / Low", "")
    nums = [screener.num(x) for x in re.findall(r"[\d,]+\.?\d*", hl)]
    if not last or len(nums) < 2:
        return None
    hi, lo = max(nums[:2]), min(nums[:2])
    return {"last": last, "low_52w": lo, "high_52w": hi, "high_2y": hi}


def _word(score: float) -> str:
    return analysis._word_of(score)  # noqa: SLF001


def _checked_timeline(items: list[TimelineItem], nw: dict[str, list[dict]], p: dict | None, today: datetime.date) -> list[TimelineItem]:
    """Keep only dated events we can stand behind: not in the future, and either tied to a news URL we really fetched or to one of the
    biggest price moves. Search-engine dates and model slips are the usual way a review gets a wrong 'fact'."""
    urls = {i["url"] for b in nw.values() for i in b}
    moves = {m["date"][:7] for k in ("biggest_falls", "biggest_rises") for m in (p["stats"][k] if p else [])}
    out = []
    for t in items:
        try:
            d = datetime.date.fromisoformat((t.date + "-01")[:10] if len(t.date) == 7 else t.date[:10])
        except ValueError:
            continue
        if d > today:
            continue
        if t.url and t.url not in urls:
            continue
        if not t.url and t.date[:7] not in moves:
            continue
        out.append(t)
    return sorted(out, key=lambda t: t.date)


def build_report(query: str, c: dict, p: dict | None, nw: dict[str, list[dict]], narr: Narrative | None, written_by: str | None,
                 today: datetime.date, now: datetime.datetime | None = None) -> dict:
    peers = c.get("peers") or []
    extra = None
    if narr:
        extra = {"gross_npa_pct": narr.gross_npa_pct, "net_npa_pct": narr.net_npa_pct, "nim_pct": narr.nim_pct, "capital_adequacy_pct": narr.capital_adequacy_pct}
    gaps = list(narr.data_gaps) if narr else []
    if not peers:
        gaps.append("Peer comparison table was not found.")
    gaps.append("The company's own 5-year average P/E was not computed (valuation is compared with peers).")
    if c["kind"] == "bank" and (not extra or extra.get("gross_npa_pct") is None):
        gaps.append("Bad-loan (NPA) figures were not found in the news; check the bank's latest results release.")
    if not c.get("consolidated"):
        gaps.append("Only standalone (not group) figures were available.")
    if p is None:
        gaps.append("Price history could not be loaded; price levels use the Screener quote and 52-week range.")
    for bucket in ("company", "people", "macro"):
        if not nw.get(bucket):
            gaps.append(f"No recent {bucket} news was found.")
    stats = p["stats"] if p else stats_from_screener(c)
    if narr:
        narr.timeline = _checked_timeline(narr.timeline, nw, p, today)
    health = analysis.health(c, peers, extra)
    auto = analysis.auto_scores(c, peers, extra)
    scores = verdict = exit_plan = None
    if narr and all(k in narr.scores for k in ("quality", "management", "outside")):
        scores = {**auto, **{k: narr.scores[k].score for k in ("quality", "management", "outside")}}
        verdict = analysis.verdict(scores)
        for key, label in (("management", "Management and governance"), ("outside", "World events")):
            sc = narr.scores[key]
            health.append({"key": key, "label": label, "word": _word(sc.score), "cls": analysis._cls_of(_word(sc.score)), "text": sc.reason})  # noqa: SLF001
    if stats:
        exit_plan = analysis.exit_plan(stats)
    fresh = freshness_rows(c, p, nw, today)
    if verdict and any(r["cls"] == "bad" for r in fresh):
        verdict["provisional"] = True
    sources = []
    seen = set()
    for items in nw.values():
        for i in items:
            if i["url"] not in seen:
                seen.add(i["url"])
                sources.append({"title": i["title"], "url": i["url"], "date": i["date"], "source": i["source"]})
    now = now or datetime.datetime.now(_IST)
    return {"query": query, "symbol": c["symbol"], "name": c["name"], "kind": c["kind"], "as_of": today.isoformat(), "generated_at": now.isoformat(),
            "written_by": written_by, "price": stats, "ratios": c["ratios"], "freshness": fresh, "health": health, "yoy": analysis.yoy_table(c),
            "peers": analysis.usable_peers(c, peers)[:8], "peer_pe_median": analysis.peer_pe_median(c, peers), "narrative": narr.model_dump() if narr else None,
            "scores": scores, "verdict": verdict, "exit": exit_plan, "gaps": list(dict.fromkeys(gaps)), "sources": sources[:30], "disclaimer": DISCLAIMER,
            "latest_quarter": c["quarters"]["periods"][-1] if c["quarters"]["periods"] else ""}


# ---- the run -----------------------------------------------------------------------------------------------------

class StockResearch:
    def __init__(self, llm, *, fetch_company=None, fetch_prices=None, gather_news=None, market: MarketQuote | None = None,
                 clock: Callable[[], datetime.datetime] | None = None):
        self.llm = llm   # gateway: async ask(kind, prompt, tier=, ref=, feature=) -> Reply with .text
        self.fetch_company = fetch_company or screener.fetch_company
        self.fetch_prices = fetch_prices or prices.fetch_prices
        self.gather_news = gather_news or news.gather_news
        self.market = market or MarketQuote()
        self.clock = clock or (lambda: datetime.datetime.now(_IST))

    async def _step(self, progress: Progress | None, text: str):
        if progress is not None:
            r = progress(text)
            if hasattr(r, "__await__"):
                await r

    async def _ask(self, prompt: str, ref: str) -> tuple[Narrative | None, str | None, list[str]]:
        notes: list[str] = []
        for tier in ("claude", "local"):
            for attempt in (1, 2):
                try:
                    reply = await self.llm.ask("stock_review", prompt if attempt == 1 else prompt + "\n\nYour last answer was not valid JSON. Return only the JSON object.",
                                               tier=tier, ref=ref, feature="stocks")
                except AppError as e:
                    notes.append(f"{tier} model unavailable: {e.message}")
                    break
                narr = parse_narrative(reply.text)
                if narr is not None:
                    return narr, tier, notes
                notes.append(f"{tier} model returned an unusable answer (try {attempt}).")
        return None, None, notes

    async def run(self, query: str, progress: Progress | None = None, ref: str = "") -> dict:
        today = self.clock().date()
        await self._step(progress, "Finding the company")
        sym_hit = await self.market.resolve(query)
        yahoo_sym = sym_hit["symbol"]
        nse = re.sub(r"\.(NS|BO)$", "", yahoo_sym, flags=re.I)
        await self._step(progress, "Reading the financials and prices")
        try:
            c = await self.fetch_company(nse)
        except ProviderDown:
            alt = re.sub(r"[^A-Za-z0-9&-]", "", query).upper()
            if not alt or alt == nse.upper():
                raise
            c = await self.fetch_company(alt)
        p = None
        try:
            p = await self.fetch_prices(query, self.market, symbol=yahoo_sym)
        except AppError as e:
            log.warning("price history failed: %s", e.message)
        await self._step(progress, "Reading the news")
        nw = await self.gather_news(c["name"], c["kind"], today)
        await self._step(progress, "Writing the review")
        narr, tier, notes = await self._ask(fit_prompt(c, p, nw, today, analysis.usable_peers(c, c.get("peers") or [])), ref)
        report = build_report(query, c, p, nw, narr, tier, today, self.clock())
        report["model_notes"] = notes
        if narr is None:
            report["gaps"].append("The written analysis could not be produced, so there is no verdict. The numbers above are still correct.")
        elif tier == "local":
            report["gaps"].append("Written by the local model because Claude was not available; read the wording with extra care.")
        return report
