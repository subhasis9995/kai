"""Deterministic analysis of a parsed Screener page (PS-13 / S-N3): the year-wise % table, plain-language indicators, the three
numeric scores, the BUY/HOLD/SELL rules and the exit plan. No model, no network: the same numbers always give the same answer.
Thresholds follow `.claude/skills/stock-analysis/references/framework.md` and `verdict-rubric.md`."""
import math
import statistics

GOOD, WARN, BAD, NEU = "good", "warn", "bad", "neu"
WORD = {GOOD: "good", WARN: "so-so", BAD: "poor", NEU: ""}
IND = {GOOD: "Strong", WARN: "OK", BAD: "Weak"}
WEIGHTS = {"quality": 0.2, "growth": 0.2, "balance": 0.2, "valuation": 0.2, "management": 0.1, "outside": 0.1}
BIG_DEAL_ASSET_JUMP = 30.0     # total assets +30% in a year = merger or acquisition year: changes are not comparable


# ---- small helpers -----------------------------------------------------------------------------------------------

def _pct(a, b):
    return None if a in (None, 0) or b is None else (b / a - 1) * 100


def _cagr(a, b, years):
    return None if not a or a <= 0 or b is None or b <= 0 or years <= 0 else (math.pow(b / a, 1 / years) - 1) * 100


def _by_period(periods, vals):
    return dict(zip(periods, vals, strict=False))


def _growth_cls(x):
    return NEU if x is None else GOOD if x >= 12 else WARN if x >= 5 else BAD


def _cost_cls(x, rev):
    return NEU if x is None or rev is None else GOOD if x < rev else WARN if x <= rev + 1 else BAD


def _debt_cls(x, bench):
    if x is None or bench is None:
        return NEU
    return GOOD if x <= 0 or x < bench - 1 else WARN if abs(x - bench) <= 1 else BAD


def _margin_cls(d):
    return NEU if d is None else GOOD if d >= 1 else WARN if d > -1 else BAD


def _share_cls(d):   # interest paid as % of revenue: falling is good
    return NEU if d is None else GOOD if d <= -1 else WARN if d < 1 else BAD


def _word_of(score):
    return "Strong" if score >= 7 else "OK" if score >= 4 else "Weak"


def _cls_of(word):
    return {"Strong": GOOD, "OK": WARN, "Weak": BAD}[word]


# ---- year-wise table ---------------------------------------------------------------------------------------------

def _rows_for(kind):
    # (label, section, source row, rule, benchmark row key, unit)
    if kind == "bank":
        return [("Revenue (money earned)", "pl", "Revenue", "growth", None), ("Interest paid (cost of money)", "pl", "Interest", "cost", "rev"),
                ("Interest paid as % of revenue", "share", None, "share", None), ("Other costs and bad-loan provisions", "pl", "Expenses", "cost", "rev"),
                ("Net profit", "pl", "Net Profit", "growth", None), ("Profit per share (EPS)", "pl", "EPS in Rs", "growth", None),
                ("Customer deposits", "bs", "Deposits", "growth", None), ("Borrowings", "bs", "Borrowing", "debt", "np")]
    return [("Sales (revenue)", "pl", "Sales", "growth", None), ("Total cost", "pl", "Expenses", "cost", "rev"),
            ("Operating profit", "pl", "Operating Profit", "growth", None), ("Profit margin", "margin", None, "margin", None),
            ("Net profit", "pl", "Net Profit", "growth", None), ("Profit per share (EPS)", "pl", "EPS in Rs", "growth", None),
            ("Debt (borrowings)", "bs", "Borrowings", "debt", "op"), ("Cash from operations", "cf", "Cash from Operating Activity", "growth", None)]


def yoy_table(c: dict, years: int = 6) -> dict:
    a, kind = c["annual"], c["kind"]
    periods = a["periods"][-(years + 1):]
    if len(periods) < 2:
        return {"kind": kind, "periods": [], "rows": []}
    pl, bs, cf = a["profit_loss"], a["balance_sheet"], a["cash_flow"]
    sec = {"pl": (a["periods"], pl), "bs": (a["bs_periods"], bs), "cf": (a["cf_periods"], cf)}

    def series(section, label):
        ps, rows = sec[section]
        m = _by_period(ps, rows.get(label, []))
        return [m.get(p) for p in periods]

    rev = series("pl", "Revenue" if kind == "bank" else "Sales")
    op = series("pl", "Operating Profit") if kind == "company" else [None] * len(periods)
    np_ = series("pl", "Net Profit")
    assets = series("bs", "Total Assets")
    bench_rows = {"rev": rev, "op": op, "np": np_}
    big = [(_pct(assets[i - 1], assets[i]) or 0) > BIG_DEAL_ASSET_JUMP for i in range(1, len(periods))]
    out = []
    for label, section, src, rule, bench in _rows_for(kind):
        if section == "share":
            vals = [None if not r or i is None else i / r * 100 for i, r in zip(series("pl", "Interest"), rev, strict=True)]
        elif section == "margin":
            vals = [None if not r or o is None else o / r * 100 for o, r in zip(op, rev, strict=True)]
        else:
            vals = series(section, src)
        if all(v is None for v in vals):
            continue
        unit = "pt" if rule in ("margin", "share") else "%"
        cells = []
        for i in range(1, len(periods)):
            if unit == "pt":
                x = None if vals[i] is None or vals[i - 1] is None else vals[i] - vals[i - 1]
                cls = _margin_cls(x) if rule == "margin" else _share_cls(x)
            else:
                x = _pct(vals[i - 1], vals[i])
                b = _pct(bench_rows[bench][i - 1], bench_rows[bench][i]) if bench else None
                cls = {"growth": _growth_cls(x), "cost": _cost_cls(x, b), "debt": _debt_cls(x, b)}[rule]
            note = ""
            if big[i - 1]:
                cls, note = NEU, "merger or big-deal year: not comparable"
            cells.append({"period": periods[i], "value": vals[i], "pct": None if x is None else round(x, 2), "cls": cls,
                          "word": WORD[cls] if not note else "big-deal year", "note": note})
        first, last, n = vals[0], vals[-1], len(periods) - 1
        if unit == "pt":
            t = None if first is None or last is None else last - first
            per_year, tcls = None, _margin_cls(t) if rule == "margin" else _share_cls(t)
            total_pct = None if t is None else round(t, 2)
        else:
            t, per_year = _pct(first, last), _cagr(first, last, n)
            b = _cagr(bench_rows[bench][0], bench_rows[bench][-1], n) if bench else None
            tcls = {"growth": _growth_cls(per_year), "cost": _cost_cls(per_year, b), "debt": _debt_cls(per_year, b)}[rule]
            total_pct = None if t is None else round(t, 1)
        if any(big):
            tcls = NEU
        out.append({"label": label, "unit": unit, "rule": rule, "cells": cells,
                    "total": {"pct": total_pct, "per_year": None if per_year is None else round(per_year, 1), "cls": tcls,
                              "word": WORD[tcls] if not any(big) else "incl. merger"}})
    return {"kind": kind, "periods": periods[1:], "rows": out}


# ---- indicators --------------------------------------------------------------------------------------------------

def _last(c, section, label, back=1):
    a = c["annual"]
    ps = a["periods"] if section == "profit_loss" else a["bs_periods"] if section == "balance_sheet" else a["cf_periods"]
    m = _by_period(ps, a[section].get(label, []))
    return m.get(a["periods"][-back]) if len(a["periods"]) >= back else None


def _yoy_last(c, label, section="profit_loss"):
    return _pct(_last(c, section, label, 2), _last(c, section, label, 1))


def usable_peers(c: dict, peers: list[dict]) -> list[dict]:
    """Like-for-like peers only: not the company itself, not a 'Median' summary row, a real P/E, and a market cap of at least a tenth of
    the company's own (a Rs 450 crore shell is not a peer of a Rs 16 lakh crore group). Fewer than three left means no honest comparison."""
    from .screener import num  # noqa: PLC0415
    name, own = (c.get("name") or "").lower(), num(c["ratios"].get("Market Cap"))
    out = []
    for p in peers:
        n = p["name"].lower()
        if n.startswith("median") or (name and n in name) or not p.get("pe") or p["pe"] <= 0:
            continue
        if own and p.get("mcap") and p["mcap"] < own * 0.1:
            continue
        out.append(p)
    return out if len(out) >= 3 else []


def peer_pe_median(c: dict, peers: list[dict]) -> float | None:
    use = usable_peers(c, peers)
    return statistics.median(p["pe"] for p in use) if use else None


def _pe(c):
    from .screener import num  # noqa: PLC0415 - tiny helper, avoids a cycle at import time
    return num(c["ratios"].get("Stock P/E"))


def _valuation_score(c, peers):
    pe, med = _pe(c), peer_pe_median(c, peers)
    if not pe:
        return 5.0, None
    if not med:   # no like-for-like peers: a coarse absolute band, flagged as such by `health`
        return (8.0 if pe < 10 else 7.0 if pe < 15 else 5.5 if pe < 22 else 4.0 if pe < 30 else 3.0), None
    r = pe / med
    return (9 if r < 0.7 else 7.5 if r < 0.9 else 6 if r < 1.1 else 4 if r < 1.3 else 2.5), r


def _bad_loans(c: dict, extra: dict | None):
    """Gross and net NPA %: Screener hides them from anonymous visitors, so they come from the researched `extra` facts first."""
    q = c["quarters"]["rows"]
    pick = lambda key, name: (extra or {}).get(key) if (extra or {}).get(key) is not None else next((v for v in reversed(q.get(name, [])) if v is not None), None)  # noqa: E731
    return pick("gross_npa_pct", "Gross NPA %"), pick("net_npa_pct", "Net NPA %")


def health(c: dict, peers: list[dict], extra: dict | None = None) -> list[dict]:
    from .screener import num  # noqa: PLC0415
    bank = c["kind"] == "bank"
    items = []

    def add(key, label, score_word, text):
        items.append({"key": key, "label": label, "word": score_word, "cls": _cls_of(score_word), "text": text})

    p0 = c["annual"]["periods"][-1] if c["annual"]["periods"] else ""
    s_g = _yoy_last(c, "Revenue" if bank else "Sales")
    if s_g is not None:
        add("sales", "Revenue growth" if bank else "Sales growth", IND[_growth_cls(s_g)] if _growth_cls(s_g) != NEU else "OK",
            f"{'Revenue' if bank else 'Sales'} grew {s_g:.1f}% in the last year ({p0}).")
    core = _yoy_last(c, "Net Profit" if bank else "Operating Profit")
    np_g = _yoy_last(c, "Net Profit")
    if core is not None:
        one_off = "" if bank or np_g is None else f" Net profit grew {np_g:.1f}%, which can include one-time gains."
        add("profit", "Profit growth", IND[_growth_cls(core)] if _growth_cls(core) != NEU else "OK",
            f"{'Net profit' if bank else 'Operating profit'} grew {core:.1f}% in {p0}.{one_off}")
    if bank:
        d_g = _yoy_last(c, "Deposits", "balance_sheet")
        if d_g is not None:
            add("deposits", "Deposit growth", IND[_growth_cls(d_g)] if _growth_cls(d_g) != NEU else "OK", f"Customer deposits grew {d_g:.1f}% in {p0}.")
        gn, nn = _bad_loans(c, extra)
        if gn is not None:
            w = "Strong" if gn < 1.5 else "OK" if gn <= 3 else "Weak"
            add("badloans", "Bad loans", w, f"{gn:.2f}% of loans are bad (gross NPA)" + (f", {nn:.2f}% after provisions." if nn is not None else "."))
    else:
        cfo = [_last(c, "cash_flow", "Cash from Operating Activity", i) for i in (1, 2, 3)]
        npl = [_last(c, "profit_loss", "Net Profit", i) for i in (1, 2, 3)]
        pairs = [(a, b) for a, b in zip(cfo, npl, strict=True) if a is not None and b]
        if pairs:
            r = sum(a for a, _ in pairs) / sum(b for _, b in pairs)
            add("cash", "Cash in hand", "Strong" if r >= 0.8 else "OK" if r >= 0.5 else "Weak",
                f"Real cash earned from the business is about {r:.1f} times the reported profit (last {len(pairs)} years).")
        borrow, eq, res = _last(c, "balance_sheet", "Borrowings"), _last(c, "balance_sheet", "Equity Capital"), _last(c, "balance_sheet", "Reserves")
        if borrow is not None and eq is not None and res is not None and (eq + res) > 0:
            de = borrow / (eq + res)
            op, intr = _last(c, "profit_loss", "Operating Profit"), _last(c, "profit_loss", "Interest")
            cover = op / intr if op and intr else None
            w = "Strong" if de <= 0.5 else "OK" if de <= 1.0 else "Weak"
            add("debt", "Debt", w, f"Debt is about {de * 100:.0f}% of owners' money" + (f"; profit covers the interest {cover:.1f} times." if cover else "."))
    roe, roce = num(c["ratios"].get("ROE")), num(c["ratios"].get("ROCE"))
    if roe is not None:
        if bank:
            w = "Strong" if roe >= 15 else "OK" if roe >= 12 else "Weak"
            add("returns", "Returns on money", w, f"Earns about Rs {roe:.1f} a year on every Rs 100 of owners' money (ROE).")
        else:
            avg = (roe + roce) / 2 if roce is not None else roe
            w = "Strong" if avg >= 15 else "OK" if avg >= 10 else "Weak"
            add("returns", "Returns on money", w, f"Earns about Rs {roe:.0f}-{(roce if roce is not None else roe):.0f} a year on every Rs 100 invested (ROE {roe:.1f}%, ROCE {roce if roce is not None else roe:.1f}%).")
    score, ratio = _valuation_score(c, peers)
    pe = _pe(c)
    if ratio is None:
        add("price", "Price (valuation)", _word_of(score) if pe else "OK",
            f"You pay Rs {pe:.1f} for every Rs 1 of yearly profit. No like-for-like peers were found, so this is judged on the P/E alone (low confidence)." if pe
            else "No valuation data was found.")
    else:
        med = peer_pe_median(c, peers)
        word = "cheaper than" if ratio < 0.9 else "about the same as" if ratio <= 1.1 else "dearer than"
        add("price", "Price (valuation)", _word_of(score), f"You pay Rs {pe:.1f} for every Rs 1 of yearly profit; that is {word} its peers (typical {med:.1f}).")
    return items


# ---- scores, verdict, exit plan ----------------------------------------------------------------------------------

def auto_scores(c: dict, peers: list[dict], extra: dict | None = None) -> dict:
    bank = c["kind"] == "bank"
    rev_l, prof_l = ("Revenue", "Net Profit") if bank else ("Sales", "Operating Profit")
    parts = []
    for label in (rev_l, prof_l):
        last = _yoy_last(c, label)
        n = min(3, len(c["annual"]["periods"]) - 1)
        c3 = _cagr(_last(c, "profit_loss", label, n + 1), _last(c, "profit_loss", label, 1), n) if n > 0 else None
        if last is not None:
            parts.append(0.5 * last + 0.5 * (c3 if c3 is not None else last))
    g = sum(parts) / len(parts) if parts else 0.0
    growth = max(0.0, min(10.0, round(2 + g / 2.5, 1)))
    bal = 7.0
    if bank:
        gn, _ = _bad_loans(c, extra)
        if gn is not None:
            bal += -3 if gn > 3 else -1 if gn > 1.5 else 1 if gn < 1.3 else 0
    else:
        borrow, eq, res = _last(c, "balance_sheet", "Borrowings"), _last(c, "balance_sheet", "Equity Capital"), _last(c, "balance_sheet", "Reserves")
        if borrow is not None and eq is not None and res is not None and (eq + res) > 0:
            de = borrow / (eq + res)
            bal += -3 if de > 1.5 else -2 if de > 1 else -1 if de > 0.5 else 1 if de < 0.3 else 0
        op, intr = _last(c, "profit_loss", "Operating Profit"), _last(c, "profit_loss", "Interest")
        if op and intr:
            cov = op / intr
            bal += -3 if cov < 2 else -1.5 if cov < 4 else 1 if cov > 8 else 0
        cfo, npf = _last(c, "cash_flow", "Cash from Operating Activity"), _last(c, "profit_loss", "Net Profit")
        if cfo is not None and npf:
            r = cfo / npf
            bal += -1.5 if r < 0.5 else 0.5 if r > 0.8 else 0
    return {"growth": growth, "balance": max(0.0, min(10.0, bal)), "valuation": _valuation_score(c, peers)[0]}


def verdict(scores: dict) -> dict:
    s = {k: float(max(0, min(10, scores[k]))) for k in WEIGHTS}
    total = round(sum(s[k] * w for k, w in WEIGHTS.items()), 1)
    notes, v = [], "HOLD"
    if total >= 7.0:
        v = "BUY"
    elif total < 5.0:
        v = "SELL"
    if v == "BUY":
        stops = [(s["valuation"] < 6, "valuation is below 6 (the price is not cheap enough)"), (s["balance"] < 6, "balance sheet is below 6"),
                 (s["management"] < 5, "governance is below 5"), (s["outside"] < 4, "outside forces are below 4")]
        failed = [m for bad, m in stops if bad]
        if failed:
            v, notes = "HOLD", [f"Total {total} would be a BUY, but {m}." for m in failed]
    if s["management"] <= 3:
        v, notes = "SELL", [*notes, "Governance is 3 or below: a serious governance problem overrides the score."]
    elif s["balance"] <= 3:
        v, notes = "SELL", [*notes, "Balance sheet is 3 or below (distress)."]
    elif s["valuation"] <= 3 and s["growth"] < 5:
        v, notes = "SELL", [*notes, "Expensive and not growing: a good company at the wrong price."]
    return {"verdict": v, "score": total, "notes": notes, "scores": s, "weights": WEIGHTS}


def _round_to(x: float, last: float) -> float:
    step = 5 if last >= 200 else 1 if last >= 20 else 0.5
    return round(x / step) * step


def exit_plan(stats: dict) -> dict:
    """Stop-loss below the 52-week low, a buy-below level just under it, and a profit zone near the 2-year high. When that high is far above
    today's price (more than 1.5x) the zone is capped at 1.5x today, so the plan names a recovery that is plausible, not a round trip."""
    last, low, hi = stats["last"], stats["low_52w"], max(stats["high_2y"], stats["high_52w"])
    cap = last * 1.5
    top = min(hi, cap)
    return {"stop_loss": _round_to(min(low * 0.93, last * 0.92), last), "buy_below": _round_to(low * 0.98, last),
            "book_profit_low": _round_to(top * 0.9, last), "book_profit_high": _round_to(top, last)}
