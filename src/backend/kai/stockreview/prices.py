"""Two years of daily prices from Yahoo's chart endpoint (PS-12 / S-N2): levels, changes and the biggest one-day moves with their
dates, so the review can line price shocks up with news. Yahoo adjusts old prices for splits and bonus issues, so this series is
comparable across time (Screener's current price is the cross-check)."""
import datetime
from zoneinfo import ZoneInfo

from ..errors import NoSources
from ..market import MarketQuote

_IST = ZoneInfo("Asia/Kolkata")


def _pct(a: float, b: float) -> float:
    return round((b / a - 1) * 100, 2) if a else 0.0


def chart_stats(data: dict, today: datetime.date | None = None) -> dict:
    res = ((data.get("chart") or {}).get("result") or [None])[0]
    if not res or not res.get("timestamp"):
        raise NoSources("No price history is available for this share.", "Check the symbol or try again later.")
    meta = res.get("meta") or {}
    q = (res.get("indicators", {}).get("quote") or [{}])[0]
    pts = [(datetime.datetime.fromtimestamp(t, datetime.UTC).astimezone(_IST).date(), c) for t, c in zip(res["timestamp"], q.get("close") or [], strict=False)
           if c is not None]
    if len(pts) < 2:
        raise NoSources("Not enough price history for this share.")
    today = today or datetime.datetime.now(_IST).date()
    last_price = meta.get("regularMarketPrice") or pts[-1][1]
    ts = meta.get("regularMarketTime")
    as_of = datetime.datetime.fromtimestamp(ts, datetime.UTC).astimezone(_IST) if ts else datetime.datetime.combine(pts[-1][0], datetime.time(15, 30), _IST)

    def window(days):
        lo = today - datetime.timedelta(days=days)
        return [(d, c) for d, c in pts if d >= lo] or pts

    def ago(days):
        lo = today - datetime.timedelta(days=days)
        older = [c for d, c in pts if d <= lo]
        return older[-1] if older else pts[0][1]

    w52, w2y = window(365), pts
    hi52, lo52 = max(w52, key=lambda x: x[1]), min(w52, key=lambda x: x[1])
    hi2, lo2 = max(w2y, key=lambda x: x[1]), min(w2y, key=lambda x: x[1])
    moves = [{"date": pts[i][0].isoformat(), "pct": _pct(pts[i - 1][1], pts[i][1]), "close": pts[i][1]} for i in range(1, len(pts))]
    return {
        "last": round(float(last_price), 2), "as_of": as_of.isoformat(), "currency": meta.get("currency") or "INR",
        "previous_close": meta.get("chartPreviousClose") or meta.get("previousClose"),
        "high_52w": round(hi52[1], 2), "high_52w_date": hi52[0].isoformat(), "low_52w": round(lo52[1], 2), "low_52w_date": lo52[0].isoformat(),
        "high_2y": round(hi2[1], 2), "high_2y_date": hi2[0].isoformat(), "low_2y": round(lo2[1], 2), "low_2y_date": lo2[0].isoformat(),
        "from_52w_high_pct": _pct(hi52[1], last_price), "drawdown_from_2y_high_pct": _pct(hi2[1], last_price),
        "change_1m_pct": _pct(ago(30), last_price), "change_6m_pct": _pct(ago(182), last_price), "change_1y_pct": _pct(ago(365), last_price),
        "change_2y_pct": _pct(pts[0][1], last_price), "first_date": pts[0][0].isoformat(), "days": len(pts),
        "biggest_falls": sorted(moves, key=lambda m: m["pct"])[:5], "biggest_rises": sorted(moves, key=lambda m: -m["pct"])[:5],
    }


async def fetch_prices(query: str, mq: MarketQuote | None = None, symbol: str | None = None) -> dict:
    mq = mq or MarketQuote()
    hit = {"symbol": symbol} if symbol else await mq.resolve(query)
    sym = hit["symbol"]
    data = await mq._try(f"/v8/finance/chart/{sym}", {"interval": "1d", "range": "2y"})  # noqa: SLF001 - same two-host retry as the quote tool
    meta = ((data.get("chart") or {}).get("result") or [{}])[0].get("meta") or {}
    return {"symbol": sym, "name": meta.get("longName") or meta.get("shortName") or hit.get("shortname") or sym, "stats": chart_stats(data)}
