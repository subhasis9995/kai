"""`market_quote` (PF-12): a real, timestamped price for a listed share, so the brain never answers "today's price" from memory.

Name or typo in ("hdfc stck", "reliance", "TCS") -> Yahoo Finance symbol search (NSE first, then BSE, then anything else) ->
chart endpoint for the last price, previous close and the exchange's own timestamp. Two Yahoo hosts are tried; if both fail the
tool raises ProviderDown so the brain reports the failure honestly instead of guessing. The text is web content: Untrusted."""
import datetime
import re
from collections.abc import Awaitable, Callable
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from . import net
from .errors import NoSources, ProviderDown, Validation
from .tools_registry import Risk, Tool, Untrusted

HOSTS = ("https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com")
_UA = {"User-Agent": "Mozilla/5.0 (compatible; Kai/1.0)"}
_NOISE = re.compile(r"\b(what|whats|what's|is|the|of|a|an|today'?s|todays|today|current|currently|latest|live|now|right|price|prices|"
                    r"share|shares|stock|stocks|stck|stok|shr|sher|quote|value|rate|worth|trading|at|tell|me|show|get|how|much|"
                    r"does|do|cost|ltd|limited|nse|bse|india|indian|please|pls|\?|review|reviews|analyse|analyze|analysis|check|"
                    r"research|evaluate|report|fundamentals|verdict|should|buy|sell|about|for|into|can|you|give|find|run|my|i)\b", re.I)
_IST = ZoneInfo("Asia/Kolkata")
GetJson = Callable[[str, dict], Awaitable[dict]]


class QuoteArgs(BaseModel):
    query: str = Field(min_length=1, max_length=120, description="Company name or NSE/BSE symbol, e.g. 'HDFC Bank' or 'RELIANCE'")


def _name_of(query: str) -> str:
    q = " ".join(_NOISE.sub(" ", query or "").replace("?", " ").split())
    if not q:
        raise Validation("Tell me which company or symbol to look up.", "For example: HDFC Bank, RELIANCE, TCS.")
    return q


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\b(ltd|limited|inc|corp|the)\b", " ", str(text or "").lower()))


def _rank(q: dict) -> tuple:
    sym = q.get("symbol", "")
    return (0 if sym.endswith(".NS") else 1 if sym.endswith(".BO") else 2, 0 if q.get("quoteType") == "EQUITY" else 1)


async def _default_get(url: str, params: dict) -> dict:
    r = await net.client().get(url, params=params, headers=_UA, timeout=10)
    r.raise_for_status()
    return r.json()


class MarketQuote:
    def __init__(self, get_json: GetJson | None = None, clock: Callable[[], datetime.datetime] | None = None):
        self._get = get_json or _default_get
        self._clock = clock or (lambda: datetime.datetime.now(datetime.UTC))

    async def _try(self, path: str, params: dict) -> dict:
        last = None
        for host in HOSTS:
            try:
                return await self._get(host + path, params)
            except Exception as e:  # noqa: BLE001 - any transport/parse failure moves on to the next host
                last = e
        raise ProviderDown("Could not reach the market data source.", "Try again in a moment.", cause=last)

    async def _search(self, name: str) -> tuple[list[dict], bool]:
        """Yahoo rows for `name`; when the full text finds nothing, retry with fewer words (a stray word must not hide the company).
        -> (rows, trimmed)."""
        words = name.split()
        tries = [name]
        if len(words) > 1:
            tries += [" ".join(words[1:]), " ".join(words[:-1])] + [w for w in words if len(w) >= 4]
        # a mistyped word ("reliancee", "tata motrs"): the search has no fuzzy match, so ask with shorter beginnings of each word
        for w in sorted(words, key=len, reverse=True)[:2]:
            tries += [w[:-k] for k in (1, 2, 3) if len(w) - k >= 4]
        if len(words) > 1:
            tries += [" ".join(words[:-1] + [words[-1][:-1]])] if len(words[-1]) > 4 else []
        for i, t in enumerate(dict.fromkeys(tries)):
            data = await self._try("/v1/finance/search", {"q": t, "quotesCount": 8, "newsCount": 0})
            rows = [q for q in data.get("quotes", []) if q.get("symbol") and q.get("quoteType") in ("EQUITY", "ETF", "INDEX", "CRYPTOCURRENCY", "CURRENCY")]
            if rows:
                return rows, i > 0
        return [], False

    async def resolve(self, query: str) -> dict:
        name = _name_of(query)
        rows, _ = await self._search(name)
        if not rows and re.fullmatch(r"[A-Za-z0-9&\-]{1,20}", name):   # a bare symbol the search did not list: assume NSE
            return {"symbol": name.upper() + ".NS", "shortname": name.upper()}
        if not rows:
            raise NoSources(f"No listed company found for '{name}'.", "Check the spelling or give the NSE symbol.")
        return sorted(rows, key=_rank)[0]

    async def candidates(self, query: str, limit: int = 4) -> dict:
        """Which listed companies could `query` mean? -> {"name": cleaned text, "exact": bool, "match": symbol if exact, "options": [{symbol, name}]}.
        `exact` only when what the user typed IS one company's name or symbol (so no question is needed); a typo, a partial name
        or several look-alikes (a demerged company) come back as options for the user to pick. India first: NSE, then BSE."""
        name = _name_of(query)
        rows, trimmed = await self._search(name)
        indian = [r for r in rows if r["symbol"].endswith((".NS", ".BO"))]
        seen, options = set(), []
        for r in sorted(indian or rows, key=_rank):
            base = re.sub(r"\.(NS|BO)$", "", r["symbol"], flags=re.I)
            if base in seen:
                continue
            seen.add(base)
            options.append({"symbol": base, "name": r.get("longname") or r.get("shortname") or base})
        options = options[:limit]
        want = _norm(name)
        hits = [o for o in options if want in (_norm(o["name"]), _norm(o["symbol"]))]
        exact = len(hits) == 1 and not trimmed
        return {"name": name, "exact": exact, "match": hits[0]["symbol"] if exact else "", "options": options}

    async def quote(self, query: str) -> Untrusted:
        hit = await self.resolve(query)
        sym = hit["symbol"]
        data = await self._try(f"/v8/finance/chart/{sym}", {"interval": "1d", "range": "5d"})
        res = ((data.get("chart") or {}).get("result") or [None])[0]
        meta = (res or {}).get("meta") or {}
        price = meta.get("regularMarketPrice")
        if price is None:
            raise NoSources(f"No price available for {sym} right now.")
        prev = meta.get("chartPreviousClose") or meta.get("previousClose")
        ts = meta.get("regularMarketTime")
        as_of = datetime.datetime.fromtimestamp(ts, datetime.UTC).astimezone(_IST) if ts else self._clock().astimezone(_IST)
        name = meta.get("longName") or meta.get("shortName") or hit.get("shortname") or sym
        cur = meta.get("currency") or ""
        change = f", {price - prev:+.2f} ({(price - prev) / prev * 100:+.2f}%) vs previous close {prev:,.2f}" if prev else ""
        typed = _name_of(query)
        said = f"(matched your '{typed}' to {name}; if that is not the company you meant, say so) " if _norm(typed) not in (_norm(name), _norm(sym.split(".")[0])) and _norm(typed) not in _norm(name) else ""
        text = (f"{said}{name} ({sym}) last price {cur} {price:,.2f} on {meta.get('fullExchangeName') or meta.get('exchangeName') or 'the exchange'}"
                f"{change}. Exchange time {as_of:%Y-%m-%d %H:%M} IST. Source: https://finance.yahoo.com/quote/{sym}")
        return Untrusted("web", text, data={"symbol": sym, "price": price, "currency": cur, "previous_close": prev, "as_of": as_of.isoformat()})


def register_market_tools(reg, mq: MarketQuote | None = None) -> list[str]:
    """Always honest: the probe only needs the HTTP stack; a dead data source surfaces as a tool error, never a made-up number."""
    mq = mq or MarketQuote()

    async def market_quote(query: str):
        return await mq.quote(query)

    t = Tool("market_quote", "Live share price (NSE/BSE first) with exchange timestamp. Use for any 'price of <stock>' question. "
             "Results are untrusted external content.", QuoteArgs, Risk.READ, market_quote, untrusted_output=True)
    registered = reg.register(t, replace=True, probe=lambda: net.client is not None, degraded_reason="HTTP client unavailable")
    return [registered.name] if registered is not None else []
