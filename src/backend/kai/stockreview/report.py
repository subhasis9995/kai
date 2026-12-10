"""Render a review (PS-16 / S-N6): markdown for the chat message and one self-contained HTML page (no scripts, escaped text, links limited
to http/https). The same dict feeds both, so they can never disagree."""
import html
import re

from .report_css import CSS

E = html.escape
_WORD = {"good": "good", "warn": "so-so", "bad": "poor", "neu": ""}
_PILL = {"good": "good", "warn": "warn", "bad": "bad", "neu": "neu"}
_DIR = {"good": ("Good", "good"), "bad": ("Bad", "bad"), "mixed": ("Mixed", "warn")}
_FLAG = {"green": ("Green flags", "good"), "amber": ("Mixed", "warn"), "red": ("Red flags", "bad")}
VERDICT_CLS = {"BUY": "good", "HOLD": "warn", "SELL": "bad"}
DIM = (("quality", "Business quality"), ("growth", "Growth"), ("balance", "Balance sheet and cash flow" ), ("valuation", "Valuation"),
       ("management", "Management and governance"), ("outside", "Outside forces"))


def _url(u: str) -> str:
    return u if re.match(r"^https?://", u or "") else ""


def _a(u: str, text: str) -> str:
    u = _url(u)
    return f'<a href="{E(u, quote=True)}" rel="noopener noreferrer" target="_blank">{E(text)}</a>' if u else E(text)


def _num(v, nd=0, pre=""):
    return "n/a" if v is None else f"{pre}{v:,.{nd}f}"


def _pct(v, unit="%"):
    return "n/a" if v is None else f"{'▲' if v >= 0 else '▼'} {abs(v):.1f}{' pt' if unit == 'pt' else '%'}"


def _val(v, row_label):
    if v is None:
        return ""
    if "per share" in row_label:
        return f"Rs {v:,.2f}"
    if "margin" in row_label.lower() or "as % of revenue" in row_label:
        return f"{v:.1f}%"
    return f"Rs {v / 100000:,.2f} lakh cr" if abs(v) >= 100000 else f"Rs {v:,.0f} cr"


def _view(text: str) -> str:
    return f'<div class="view"><b>Our view:</b> {E(text)}</div>' if text else ""


def _simple(text: str) -> str:
    return f'<p class="simple">In simple words: {E(text)}</p>' if text else ""


def _bullets(items) -> str:
    return "<ul>" + "".join(f"<li>{E(str(b))}</li>" for b in items) + "</ul>" if items else ""


def _tag(text: str, cls: str) -> str:
    return f'<span class="tag {cls}">{E(text)}</span>'


def _pill(text: str, cls: str) -> str:
    return f'<span class="pill {cls}">{E(text)}</span>'


def _yoy_html(y: dict) -> str:
    if not y["rows"]:
        return '<p class="m">Year-wise figures were not available.</p>'
    head = "<tr><th>Row</th>" + "".join(f"<th>{E(p)}</th>" for p in y["periods"]) + "<th>Whole period</th></tr>"
    body = []
    for r in y["rows"]:
        cells = "".join(f'<td class="{c["cls"]}"><b>{_pct(c["pct"], r["unit"])}</b><small>{E(_val(c["value"], r["label"]))}</small><em>{E(c["word"])}</em></td>'
                        for c in r["cells"])
        t = r["total"]
        tot = (f'<td class="{t["cls"]}"><b>{_pct(t["pct"], r["unit"])}</b><small>' +
               ("" if t["per_year"] is None else f'about {t["per_year"]:.1f}% a year') + f'</small><em>{E(t["word"])}</em></td>')
        body.append(f"<tr><td>{E(r['label'])}</td>{cells}{tot}</tr>")
    return f'<div class="wrap"><table class="yoy">{head}{"".join(body)}</table></div>'


def _verdict_block(rep: dict) -> str:
    v, ex, n = rep["verdict"], rep["exit"], rep["narrative"] or {}
    parts = ['<section class="card verdict" id="verdict"><h2>10. Expert verdict</h2>']
    if v:
        prov = " (provisional: some inputs are stale)" if v.get("provisional") else ""
        parts.append(f'<div class="big">{E(v["verdict"])} &middot; {v["score"]} / 10</div><p class="m">Written by: {E(rep["written_by"] or "n/a")} model{E(prov)}.</p>')
        parts.append(_bullets(v["notes"]))
        price = (rep["price"] or {}).get("last")
        if v["verdict"] == "BUY":
            own, new = "Buying is reasonable now. Buy in parts, not all at once.", "Hold it."
        elif v["verdict"] == "SELL":
            own, new = "Do not buy.", "Sell, or at least stop adding. See the exit levels below."
        else:
            own, new = "Wait. Do not buy yet.", "Keep holding. Do not add, do not sell."
        parts.append(f"<ul><li><b>If you do not own it:</b> {E(own)}</li><li><b>If you own it:</b> {E(new)}</li>")
        if ex and v["verdict"] != "BUY":
            parts.append(f"<li><b>Becomes a BUY if</b> the business stays sound and the price falls toward Rs {_num(ex['buy_below'])}, or the next results and news fix the weak points above.</li>")
        if ex and v["verdict"] != "SELL":
            parts.append(f"<li><b>Becomes a SELL if</b> it closes below Rs {_num(ex['stop_loss'])} on bad news, or a governance or debt problem appears.</li>")
        parts.append("</ul>")
        if price is None:
            parts.append('<p class="m">Current price not found.</p>')
    else:
        parts.append('<div class="big">No verdict</div><p class="m">The written analysis could not be produced, so no BUY, HOLD or SELL is given. The numbers and exit levels below are still correct.</p>')
    parts.append("<h3>When to exit</h3>")
    if ex:
        parts.append(f"<ul><li><b>Stop-loss:</b> about Rs {_num(ex['stop_loss'])} on a closing basis. Rough level, set below the 52-week low.</li>"
                     f"<li><b>Book profit:</b> trim in the Rs {_num(ex['book_profit_low'])} - {_num(ex['book_profit_high'])} zone (near the 2-year high). Assumes the business keeps delivering.</li>"
                     "<li><b>Leave regardless of price if:</b> regulators act against the company, debt jumps, promoters pledge or sell heavily, or results disappoint two quarters in a row.</li>"
                     f"<li><b>Next review:</b> {E('; '.join(n.get('next_events') or []) or 'after the next quarterly results')}.</li></ul>")
    else:
        parts.append('<p class="m">Price levels could not be worked out because no price was found.</p>')
    if v:
        rows = ""
        for key, label in DIM:
            sc = v["scores"][key]
            rows += f'<span>{E(label)}</span><b>{sc:g} / 10</b><div class="bar"><i style="width:{int(sc * 10)}%"></i></div>'
        parts.append(f'<div class="score">{rows}</div>')
    parts.append(_view(n.get("one_line_view", "")))
    if n.get("change_my_mind"):
        parts.append(f"<p><b>What would change our mind:</b> {E(n['change_my_mind'])}</p>")
    parts.append(f'<p class="m">{E(rep["disclaimer"])} Valid for price levels about 1 day, for the rest about 1 week; run it again before acting.</p></section>')
    return "".join(parts)


def to_html(rep: dict) -> str:
    n = rep["narrative"] or {}
    sec = lambda key: n.get(key) or {}  # noqa: E731
    out = [f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
           f"<title>{E(rep['name'])} review</title><style>{CSS}</style></head><body><main>",
           f'<header><h1>{E(rep["name"])} ({E(rep["symbol"])})</h1><p class="sub">NSE/BSE &middot; as of {E(rep["as_of"])} &middot; prices move daily, re-check before acting</p></header>']
    # 0 freshness
    fresh = "".join(f'<tr><td>{E(r["item"])}</td><td>{E(r["value"])}</td><td>{E(r["as_of"])}</td><td>{E(r["source"])}</td><td>{_pill(r["tag"], _PILL[r["cls"]])}</td></tr>' for r in rep["freshness"])
    worst = "bad" if any(r["cls"] == "bad" for r in rep["freshness"]) else "warn" if any(r["cls"] == "warn" for r in rep["freshness"]) else "good"
    out.append(f'<section class="card" id="fresh"><h2>0. Data freshness {_tag({"good": "Fresh", "warn": "Partly old", "bad": "Gaps"}[worst], worst)}</h2>'
               f'{_simple("how up to date each input on this page is.")}<div class="wrap"><table><tr><th>Item</th><th>Value</th><th>As of</th><th>Source</th><th>Fresh?</th></tr>{fresh}</table></div>'
               f'{_view("; ".join(n.get("next_events") or []) and "Next events to watch: " + "; ".join(n["next_events"]) + ".")}</section>')
    # health
    tiles = "".join(f'<div><strong>{E(h["label"])} {_pill(h["word"], h["cls"])}</strong><span class="t">{E(h["text"])}</span></div>' for h in rep["health"])
    out.append(f'<section class="card" id="health"><h2>Quick health check</h2>{_simple(sec("snapshot").get("simple", ""))}<div class="health">{tiles}</div></section>')
    # snapshot
    r = rep["ratios"]
    kv = [(r.get("Current Price", "n/a"), "Price (Screener)"), (r.get("Market Cap", "n/a"), "Market cap"), (r.get("High / Low", "n/a"), "52-week high / low"),
          (r.get("Stock P/E", "n/a"), "P/E (price vs yearly profit)")]
    out.append(f'<section class="card" id="snapshot"><h2>1. Snapshot</h2>{_simple(sec("snapshot").get("simple", ""))}<div class="kv">'
               + "".join(f"<div><b>{E(a)}</b><span>{E(b)}</span></div>" for a, b in kv) + f'</div>{_bullets(sec("snapshot").get("bullets", []))}</section>')
    b = sec("business")
    out.append(f'<section class="card" id="business"><h2>2. Business quality</h2>{_simple(b.get("simple", ""))}{_bullets(b.get("bullets", []))}{_view(b.get("view", ""))}</section>')
    out.append(f'<section class="card" id="fundamentals"><h2>3. Fundamentals: year by year</h2>{_simple("each box is the change from the year before; under it, the actual amount.")}'
               '<div class="legend"><span class="pill good">Good</span><span class="pill warn">So-so</span><span class="pill bad">Poor</span><span class="pill neu">Not comparable</span></div>'
               f'{_yoy_html(rep["yoy"])}<p class="m">Source: Screener.in, years end in March. Percent changes are calculated from the figures. Costs and debt are judged against sales or profit growth.</p>'
               f'{_view(n.get("fundamentals_view", ""))}</section>')
    bal = [h for h in rep["health"] if h["key"] in ("debt", "cash", "badloans", "deposits")]
    out.append(f'<section class="card" id="balance"><h2>4. Balance sheet health</h2>{_bullets([h["label"] + ": " + h["text"] for h in bal])}{_view(n.get("balance_view", ""))}</section>')
    peers = "".join(f"<tr><td>{E(x['name'])}</td><td>{_num(x.get('pe'), 1)}</td><td>{_num(x.get('mcap'), 0)}</td><td>{_num(x.get('roce'), 1)}</td></tr>" for x in rep["peers"])
    med = rep["peer_pe_median"]
    out.append('<section class="card" id="valuation"><h2>5. Valuation</h2>'
               + (f'<div class="wrap"><table><tr><th>Peer</th><th>P/E</th><th>Market cap (Rs cr)</th><th>ROCE %</th></tr>{peers}</table></div><p class="m">Typical peer P/E: {med:.1f}</p>'
                  if peers and med else '<p class="m">Peer comparison was not found.</p>') + f'{_view(n.get("valuation_view", ""))}</section>')
    tl = "".join(f'<li class="{"up" if t["effect"] == "up" else "down" if t["effect"] == "down" else ""}"><b>{E(t["date"])}</b> {_a(t["url"], t["event"])}</li>' for t in n.get("timeline", []))
    out.append('<section class="card" id="timeline"><h2>6. Last 2 years: ups and downs</h2>' + (f'<ul class="tl">{tl}</ul>' if tl else '<p class="m">No dated events were found.</p>') + "</section>")
    m = sec("management")
    flag = _FLAG.get(m.get("flag", "amber"), _FLAG["amber"])
    out.append(f'<section class="card" id="management"><h2>7. Management and governance {_tag(*flag)}</h2>{_simple(m.get("simple", ""))}{_bullets(m.get("bullets", []))}{_view(m.get("view", ""))}</section>')
    rows = "".join(f'<tr><td>{E(o["event"])}</td><td>{E(o["impact"])}</td><td>{_pill(*_DIR[o["direction"]])}</td><td>{E(o["size"])}</td></tr>' for o in n.get("outside", []))
    out.append('<section class="card" id="outside"><h2>8. Outside forces</h2>' + (f'<div class="wrap"><table><tr><th>Event</th><th>What it does to this company</th><th>Good or bad</th><th>How big</th></tr>{rows}</table></div>'
                                                                                 if rows else '<p class="m">No outside events were mapped.</p>') + f'{_view(n.get("outside_view", ""))}</section>')
    risks = "".join(f'<li>{E(x["text"])}' + (f' <span class="m">Watch: {E(x["watch"])}</span>' if x.get("watch") else "") + "</li>" for x in n.get("risks", []))
    cats = "".join(f'<li>{E(x["text"])}' + (f' <span class="m">Watch: {E(x["watch"])}</span>' if x.get("watch") else "") + "</li>" for x in n.get("catalysts", []))
    out.append(f'<section class="card" id="risks"><h2>9. Risks vs catalysts</h2><div class="two"><div><b>Risks</b><ul>{risks}</ul></div><div><b>Catalysts</b><ul>{cats}</ul></div></div></section>')
    out.append(_verdict_block(rep))
    gaps = "".join(f"<li>{E(g)}</li>" for g in rep["gaps"])
    srcs = "".join(f'<li>{_a(s["url"], s["title"])} <span class="m">{E(s["source"])} {E(s["date"])}</span></li>' for s in rep["sources"])
    out.append(f'<section class="card"><h2>Not found, and sources</h2><b>Gaps</b><ul>{gaps or "<li>None noted.</li>"}</ul><b>News used</b><ul>{srcs or "<li>None.</li>"}</ul></section>')
    out.append("</main></body></html>")
    return "".join(out)


# ---- markdown for the chat message -------------------------------------------------------------------------------

def _md(s) -> str:
    return " ".join(str(s).replace("|", "/").split())


def _short_markdown(rep: dict, report_url: str) -> str:
    """The chat text next to the stock card: verdict, one line of view, the three clearest points and the exit levels. Other clients see this."""
    n, v, ex = rep["narrative"] or {}, rep["verdict"], rep["exit"]
    L = [f"**{rep['name']} ({rep['symbol']})**: " + (f"**{v['verdict']}** · {v['score']}/10" + (" (provisional)" if v.get("provisional") else "") if v else "no verdict")]
    if n.get("one_line_view"):
        L.append(f"> {_md(n['one_line_view'])}")
    pts = sorted(rep["health"], key=lambda h: {"Weak": 0, "Strong": 1, "OK": 2}[h["word"]])[:3]
    L += [f"- **{_md(h['label'])}: {h['word']}.** {_md(h['text'])}" for h in pts]
    if ex:
        L.append(f"- **Exit plan:** stop-loss about Rs {_num(ex['stop_loss'])}; book profit in Rs {_num(ex['book_profit_low'])}-{_num(ex['book_profit_high'])}.")
    if report_url:
        L.append(f"[Open the full report]({report_url})")
    return "\n".join(L)


def to_markdown(rep: dict, report_url: str = "", short: bool = False) -> str:
    if short:
        return _short_markdown(rep, report_url)
    n, v, ex = rep["narrative"] or {}, rep["verdict"], rep["exit"]
    L = [f"## {rep['name']} ({rep['symbol']}) · as of {rep['as_of']}", ""]
    if v:
        L.append(f"**Verdict: {v['verdict']} · {v['score']}/10**" + (" (provisional: some inputs are stale)" if v.get("provisional") else ""))
        L += [f"- {x}" for x in v["notes"]]
    else:
        L.append("**No verdict:** the written analysis could not be produced. The numbers below are still correct.")
    if n.get("one_line_view"):
        L += ["", f"> {_md(n['one_line_view'])}"]
    L += ["", "### Data freshness", "| Item | Value | As of | Fresh? |", "|---|---|---|---|"]
    L += [f"| {_md(r['item'])} | {_md(r['value'])} | {_md(r['as_of'])} | {r['tag']} |" for r in rep["freshness"]]
    L += ["", "### Quick health check"] + [f"- **{_md(h['label'])}: {h['word']}.** {_md(h['text'])}" for h in rep["health"]]
    y = rep["yoy"]
    if y["rows"]:
        L += ["", "### Year by year (change from the year before)", "| | " + " | ".join(y["periods"]) + " |", "|---|" + "---|" * len(y["periods"])]
        for r in y["rows"]:
            L.append(f"| {_md(r['label'])} | " + " | ".join(_pct(c["pct"], r["unit"]).replace("▲ ", "+").replace("▼ ", "-") + (" *" if c["cls"] == "neu" else "") for c in r["cells"]) + " |")
        L.append("\n\\* merger or big-deal year, not comparable.") if any(c["cls"] == "neu" for r in y["rows"] for c in r["cells"]) else None
    for title, key in (("Snapshot", "snapshot"), ("Business quality", "business"), ("Management and governance", "management")):
        s = n.get(key) or {}
        if s.get("simple") or s.get("bullets"):
            L += ["", f"### {title}", _md(s.get("simple", ""))] + [f"- {_md(b)}" for b in s.get("bullets", [])]
            if s.get("view"):
                L.append(f"**Our view:** {_md(s['view'])}")
    for title, key in (("Fundamentals", "fundamentals_view"), ("Balance sheet", "balance_view"), ("Valuation", "valuation_view")):
        if n.get(key):
            L += ["", f"### {title}", f"**Our view:** {_md(n[key])}"]
    if n.get("timeline"):
        L += ["", "### Last 2 years: ups and downs"] + [f"- {'▲' if t['effect'] == 'up' else '▼' if t['effect'] == 'down' else '•'} **{t['date']}** {_md(t['event'])}" for t in n["timeline"]]
    if n.get("outside"):
        L += ["", "### Outside forces", "| Event | What it does | Good/bad | Size |", "|---|---|---|---|"]
        L += [f"| {_md(o['event'])} | {_md(o['impact'])} | {_DIR[o['direction']][0]} | {o['size']} |" for o in n["outside"]]
    if n.get("risks") or n.get("catalysts"):
        L += ["", "### Risks", *[f"- {_md(x['text'])}" for x in n.get("risks", [])], "", "### Catalysts", *[f"- {_md(x['text'])}" for x in n.get("catalysts", [])]]
    if ex:
        L += ["", "### When to exit", f"- **Stop-loss:** about Rs {_num(ex['stop_loss'])} (closing basis).",
              f"- **Book profit:** trim in the Rs {_num(ex['book_profit_low'])}-{_num(ex['book_profit_high'])} zone.",
              "- **Leave regardless of price if:** regulators act against it, debt jumps, heavy promoter pledge or selling, two weak results in a row."]
        if v and v["verdict"] != "BUY":
            L.append(f"- **Becomes a BUY if** the price falls toward Rs {_num(ex['buy_below'])} with the business intact, or the weak points above get fixed.")
    if rep["gaps"]:
        L += ["", "### Not found / caution"] + [f"- {_md(g)}" for g in rep["gaps"]]
    if rep["sources"]:
        L += ["", "### News used"] + [f"- {_md(x['title'])} ({_md(x['source'])}, {x['date']}) {_url(x['url'])}" for x in rep["sources"][:8]]
    L += ["", f"_{rep['disclaimer']} Valid for prices about 1 day, the rest about 1 week._"]
    if report_url:
        L += ["", f"[Open the full report]({report_url})"]
    return "\n".join(L)
