"""Screener.in company page -> structured numbers (PS-11 / S-N1).

Plain HTML parsing with lxml (no model, no JS): top ratios, ten years of profit and loss / balance sheet / cash flow, quarterly
results, shareholding, pros and cons, plus the peers table that the site loads by a second request. Tries the consolidated page
first and the standalone one when that is missing. Numbers are read exactly as printed; a cell that is not a number is None."""
import re
from collections.abc import Awaitable, Callable

import lxml.html

from .. import aio, net
from ..errors import ProviderDown

BASE = "https://www.screener.in"
_UA = {"User-Agent": "Mozilla/5.0 (compatible; Kai/1.0)"}
_AJAX = {**_UA, "X-Requested-With": "XMLHttpRequest"}
_NUM = re.compile(r"-?\d[\d,]*\.?\d*")
Get = Callable[..., Awaitable[tuple[int, str]]]


def num(raw) -> float | None:
    """'1,055,780' -> 1055780.0, '14%' -> 14.0, '₹ 703' -> 703.0, '1,020 / 682' -> 1020.0, '' or '—' -> None."""
    if raw is None:
        return None
    s = str(raw).replace("−", "-").replace("\xa0", " ")
    m = _NUM.search(s)
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _label(raw: str) -> str:
    return re.sub(r"\s*\+$", "", " ".join(str(raw).replace("\xa0", " ").split())).strip()


def _table(section) -> tuple[list[str], dict[str, list]]:
    """First data table of a section: (period headers, {row label: [numbers aligned with the periods]})."""
    tabs = section.xpath(".//table") if section is not None else []
    if not tabs:
        return [], {}
    rows = [[c.text_content() for c in tr.xpath("./th|./td")] for tr in tabs[0].xpath(".//tr")]
    if not rows:
        return [], {}
    periods = [" ".join(p.split()) for p in rows[0][1:]]
    out: dict[str, list] = {}
    for r in rows[1:]:
        if len(r) < 2:
            continue
        label = _label(r[0])
        if label and label not in out:
            out[label] = [num(c) for c in r[1:1 + len(periods)]]
    return periods, out


def _split_ttm(periods: list[str], rows: dict[str, list]) -> tuple[list[str], dict[str, list], dict[str, float | None]]:
    if periods and periods[-1].upper() == "TTM":
        return periods[:-1], {k: v[:-1] for k, v in rows.items()}, {k: v[-1] for k, v in rows.items()}
    return periods, rows, {}


def _lis(doc, cls: str) -> list[str]:
    return [" ".join(li.text_content().split()) for li in doc.xpath(f"//div[contains(@class,'{cls}')]//li")]


def parse_company(html: str) -> dict:
    doc = lxml.html.fromstring(html)
    sec = lambda sid: (doc.xpath(f"//section[@id='{sid}']") or [None])[0]  # noqa: E731
    ratios = {" ".join(li.xpath("string(.//span[@class='name'])").split()): " ".join(li.xpath("string(.//span[contains(@class,'value')])").split())
              for li in doc.xpath("//ul[@id='top-ratios']/li")}
    pp, pl = _table(sec("profit-loss"))
    pp, pl, ttm = _split_ttm(pp, pl)
    bp, bs = _table(sec("balance-sheet"))
    cp, cf = _table(sec("cash-flow"))
    qp, qr = _table(sec("quarters"))
    sp, sr = _table(sec("shareholding"))
    about = " ".join(doc.xpath("string(//div[contains(@class,'company-profile')]//div[contains(@class,'sub')]/p)").split())
    m = re.search(r'data-warehouse-id="(\d+)"', html)
    return {
        "name": " ".join(doc.xpath("string(//h1)").split()), "about": about, "ratios": ratios,
        "pros": _lis(doc, "pros"), "cons": _lis(doc, "cons"),
        "kind": "bank" if ("Financing Profit" in pl or "Deposits" in bs) else "company",
        "annual": {"periods": pp, "profit_loss": pl, "balance_sheet": bs, "cash_flow": cf, "ttm": ttm,
                   "bs_periods": bp, "cf_periods": cp},
        "quarters": {"periods": qp, "rows": qr}, "shareholding": {"periods": sp, "rows": sr},
        "warehouse_id": m.group(1) if m else None, "peers": [],
    }


_PEER_KEYS = (("name", "company"), ("cmp", "cmp"), ("pe", "p/e"), ("mcap", "mar cap"), ("div_yld", "div yld"), ("np_qtr", "np qtr"),
              ("qtr_profit_var", "qtr profit var"), ("sales_qtr", "sales qtr"), ("qtr_sales_var", "qtr sales var"), ("roce", "roce"))


def parse_peers(html: str) -> list[dict]:
    tabs = lxml.html.fromstring(html).xpath("//table")
    if not tabs:
        return []
    rows = [[" ".join(c.text_content().split()) for c in tr.xpath("./th|./td")] for tr in tabs[0].xpath(".//tr")]
    head = [h.lower() for h in rows[0]]
    idx = {key: next((i for i, h in enumerate(head) if h.startswith(prefix)), None) for key, prefix in _PEER_KEYS}
    out = []
    for r in rows[1:]:
        if idx["name"] is None or len(r) <= idx["name"] or not r[idx["name"]]:
            continue
        row = {"name": r[idx["name"]]}
        for key, i in idx.items():
            if key != "name":
                row[key] = num(r[i]) if i is not None and i < len(r) else None
        out.append(row)
    return out


async def _default_get(url: str, headers: dict | None = None) -> tuple[int, str]:
    r = await net.client().get(url, headers=headers or _UA, timeout=20, follow_redirects=True)
    return r.status_code, r.text


async def fetch_company(symbol: str, get: Get | None = None) -> dict:
    """Consolidated page, else standalone; then the peers table. Raises ProviderDown (never returns half a page)."""
    get = get or _default_get
    sym = str(symbol).strip().upper()
    html, consolidated = "", True
    for suffix, cons in (("consolidated/", True), ("", False)):
        status, text = await get(f"{BASE}/company/{sym}/{suffix}", headers=_UA)
        if status == 200 and "profit-loss" in text:
            html, consolidated = text, cons
            break
    if not html:
        raise ProviderDown(f"Could not load the financials for {sym} from Screener.in.", "Check the NSE symbol, or try again later.")
    c = await aio.run_blocking(parse_company, html)
    c.update(symbol=sym, consolidated=consolidated)
    if c["warehouse_id"]:
        try:
            status, text = await get(f"{BASE}/api/company/{c['warehouse_id']}/peers/", headers=_AJAX)
            c["peers"] = await aio.run_blocking(parse_peers, text) if status == 200 else []
        except Exception:  # noqa: BLE001 - peers are a bonus; the review says so when they are missing
            c["peers"] = []
    return c
