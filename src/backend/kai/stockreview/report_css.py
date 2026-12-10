"""Stylesheet of the stock report page (same look as the skill's worked examples); light and dark themes by prefers-color-scheme."""
CSS = r"""
/* Layout: freshness card, quick health check, then plain-language cards, verdict last. Ledger-style numbers in mono. */
:root{--bg:#f4f6f8;--card:#ffffff;--fg:#17202a;--muted:#5b6773;--line:#dde3e9;--accent:#1f4fbf;--view:#eef3ff;
--good:#0f7a43;--goodbg:#e2f4ea;--warn:#8f5f00;--warnbg:#fff1d0;--bad:#b3261e;--badbg:#fde7e5;--neu:#5b6773;--neubg:#eceff2;
--sans:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;--mono:ui-monospace,Consolas,monospace}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#0f1318;--card:#171c23;--fg:#e7ebef;--muted:#9aa6b2;--line:#28313b;--accent:#8aa9ff;--view:#1b2538;
--good:#5fd39a;--goodbg:#10301f;--warn:#f0c15a;--warnbg:#382d0c;--bad:#ff8f86;--badbg:#3a1613;--neu:#9aa6b2;--neubg:#232a33;color-scheme:dark}}
:root[data-theme="dark"]{--bg:#0f1318;--card:#171c23;--fg:#e7ebef;--muted:#9aa6b2;--line:#28313b;--accent:#8aa9ff;--view:#1b2538;
--good:#5fd39a;--goodbg:#10301f;--warn:#f0c15a;--warnbg:#382d0c;--bad:#ff8f86;--badbg:#3a1613;--neu:#9aa6b2;--neubg:#232a33;color-scheme:dark}
body{background:var(--bg);color:var(--fg);font:16px/1.55 var(--sans);padding-inline:16px}
main{max-width:900px;margin:0 auto;padding-block:24px 56px;display:grid;gap:14px}
h1{font-size:1.7rem;line-height:1.2;margin:0;text-wrap:balance}
h3{font-size:.95rem;margin:14px 0 4px}
.sub{color:var(--muted);font-size:.88rem;margin:4px 0 0}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;min-width:0}
.card h2{font-size:1.05rem;margin:0 0 8px;display:flex;flex-wrap:wrap;gap:8px;align-items:center;text-wrap:balance}
.simple{margin:0 0 10px;font-weight:500}
.view{background:var(--view);border-radius:8px;padding:10px 12px;margin:12px 0 0;font-size:.95rem}
.view b{color:var(--accent)}
.tag,.pill{font-size:.7rem;font-weight:600;letter-spacing:.04em;text-transform:uppercase;padding:2px 8px;border-radius:99px;white-space:nowrap}
.good{background:var(--goodbg);color:var(--good)}.warn{background:var(--warnbg);color:var(--warn)}.bad{background:var(--badbg);color:var(--bad)}.neu{background:var(--neubg);color:var(--neu)}
ul{margin:0;padding-left:20px}li{margin:5px 0}
.kv{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin-bottom:12px}
.kv div{background:var(--bg);border-radius:8px;padding:8px 10px;min-width:0}
.kv b{display:block;font:500 1rem var(--mono);font-variant-numeric:tabular-nums}.kv span{font-size:.74rem;color:var(--muted)}
.health{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:8px}
.health div{background:var(--bg);border-radius:8px;padding:10px;min-width:0}
.health strong{display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:.9rem}
.health span.t{display:block;font-size:.8rem;color:var(--muted);margin-top:4px}
.wrap{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:.88rem;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:600;font-size:.74rem;text-transform:uppercase;letter-spacing:.04em}
table.yoy td,table.yoy th{text-align:right;min-width:78px}table.yoy td:first-child,table.yoy th:first-child{text-align:left;min-width:140px}
.yoy td b{display:block;font-family:var(--mono);font-weight:500}
.yoy td small{display:block;font-size:.68rem;color:var(--muted);line-height:1.3}
.yoy td em{display:block;font-style:normal;font-size:.62rem;font-weight:600;text-transform:uppercase;letter-spacing:.04em}
.yoy td.good{background:var(--goodbg);color:var(--good)}.yoy td.warn{background:var(--warnbg);color:var(--warn)}.yoy td.bad{background:var(--badbg);color:var(--bad)}.yoy td.neu{background:var(--neubg);color:var(--neu)}
.yoy td.good small,.yoy td.warn small,.yoy td.bad small,.yoy td.neu small{color:inherit;opacity:.8}
.legend{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0;font-size:.78rem}
.tl{list-style:none;padding-left:14px;border-left:2px solid var(--line);margin-left:5px}
.tl li{position:relative}.tl li::before{content:"";position:absolute;left:-20px;top:9px;width:8px;height:8px;border-radius:50%;background:var(--muted)}
.tl li.up::before{background:var(--good)}.tl li.down::before{background:var(--bad)}
.m{color:var(--muted);font-size:.84rem}
.two{display:grid;grid-template-columns:1fr 1fr;gap:16px}
@media(max-width:620px){.two{grid-template-columns:1fr}}
.verdict{border:2px solid var(--accent)}
.big{font:600 1.6rem var(--sans);color:var(--accent)}
.score{display:grid;grid-template-columns:1fr auto;gap:2px 12px;margin:12px 0}
.score b{font-family:var(--mono);font-weight:500}
.bar{grid-column:1/-1;height:6px;background:var(--line);border-radius:4px;overflow:hidden;margin-bottom:6px}.bar i{display:block;height:100%;background:var(--accent)}
.simple{margin:0 0 10px;font-weight:500}
body{padding-inline:16px}
"""
