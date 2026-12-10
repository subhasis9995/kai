"""Watches (A-WT1/WT2): recurring checks with baselines, de-duplicated alerts, backoff and auto-pause.

The decision logic is a pure function (`evaluate`) over the previous state and a new observation, so it is exactly
testable. Fetching is pluggable: plain HTTP first (SSRF-safe), the browser worker for pages that need scripts."""
from __future__ import annotations

import datetime
import hashlib
import html.parser
import json
import logging
import re
import time

import httpx

from .. import aio, net
from ..errors import AppError, NotFound, ProviderDown, Timeout, Validation
from ..store import dbcall
from ..tools import _safe_url
from ..xcall import xcall

log = logging.getLogger("kai.automation.watches")
SCHEMA = """
create table if not exists watch(
  id integer primary key autoincrement, name text not null, kind text not null, params text not null default '{}',
  interval_min integer not null default 60, status text not null default 'active', paused_reason text not null default '',
  state text not null default '{}', fail_count integer not null default 0, created text not null, last_check text,
  next_check text not null, last_value text not null default '', alerts integer not null default 0);
create table if not exists watch_obs(
  id integer primary key autoincrement, watch_id integer not null, ts text not null, value text not null default '',
  fired integer not null default 0, error text not null default '');
create index if not exists watch_obs_w on watch_obs(watch_id, id);
"""
KINDS = ("change", "contains", "absent", "price_below", "price_drop_percent", "feed_keyword", "mail_arrival", "file_change", "calendar_soon")
MIN_INTERVAL, MAX_BACKOFF_MIN, MAX_FAILS = 15, 24 * 60, 6
PRICE_RX = {
    "USD": r"(?:US\s?\$|USD|\$)\s?(\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)",
    "INR": r"(?:₹|Rs\.?|INR)\s?(\d{1,3}(?:,\d{2,3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)",
    "EUR": r"(?:€|EUR)\s?(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)",
    "GBP": r"(?:£|GBP)\s?(\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)",
}


def _now():
    return datetime.datetime.now(datetime.UTC)


class _Visible(html.parser.HTMLParser):
    """All visible text (prices often live in headers/aside blocks that article extractors drop)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg", "template"):
            self.skip += 1
        elif tag in ("p", "div", "li", "br", "tr", "h1", "h2", "h3", "section", "td"):
            self.out.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg", "template") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def visible_text(markup: str) -> str:
    p = _Visible()
    try:
        p.feed(markup)
    except Exception:  # noqa: BLE001 - malformed html: use what we parsed
        log.debug("malformed html while extracting visible text", exc_info=True)
    return re.sub(r"\s+", " ", "".join(p.out)).strip()


async def http_fetch(url: str, client=None, limit_s=15, max_chars=200_000) -> str:
    """Fetch a page's visible text (SSRF-guarded). `client` is an optional httpx.AsyncClient; default: the shared one."""
    await aio.run_blocking(_safe_url, url)      # SSRF guard: no private/loopback hosts (DNS lookup blocks, so off-loop)
    c = client or net.client()
    try:
        r = await c.get(url, timeout=limit_s, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0 (compatible; KaiWatch/1.0)"})
        if r.status_code >= 400:
            raise ProviderDown(f"page returned HTTP {r.status_code}")
        return visible_text(r.text)[:max_chars]
    except httpx.TimeoutException as e:
        raise Timeout("the page took too long") from e
    except httpx.HTTPError as e:
        raise ProviderDown("could not reach the page", type(e).__name__) from e


def extract_prices(text: str, currency: str = "USD", near: str = "", window: int = 160) -> list[float]:
    """Prices in `currency`. With `near`, only prices within `window` characters after that anchor text."""
    rx = PRICE_RX.get(currency.upper())
    if rx is None:
        raise Validation(f"unsupported currency {currency}", f"Use one of {sorted(PRICE_RX)}")
    scope = text
    if near:
        i = text.lower().find(near.lower())
        if i < 0:
            return []
        scope = text[i: i + len(near) + window]
    out = []
    for m in re.finditer(rx, scope):
        raw = m.group(1)
        if currency.upper() == "EUR" and re.search(r",\d{1,2}$", raw):
            raw = raw.replace(".", "").replace(",", ".")
        else:
            raw = raw.replace(",", "")
        try:
            out.append(float(raw))
        except ValueError:
            continue
    return out


def _hash(text: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", " ", text).strip().encode()).hexdigest()[:16]


def evaluate(kind: str, params: dict, state: dict, obs: dict) -> tuple[bool, str, dict, str]:
    """-> (fired, message, new_state, value). Alerts fire on a transition, never repeatedly for the same situation."""
    new = dict(state)
    text = obs.get("text", "")
    if kind == "change":
        h = _hash(text)
        new["hash"] = h
        if "hash" not in state:
            return False, "", new, "baseline"
        return h != state["hash"], "The page changed.", new, h
    if kind in ("contains", "absent"):
        needle = params["text"].lower()
        present = needle in text.lower()
        cond = present if kind == "contains" else not present
        new["cond"] = cond
        fired = cond and not state.get("cond", False)
        return fired, (f"“{params['text']}” is now on the page." if kind == "contains" else f"“{params['text']}” is no longer on the page."), new, str(cond)
    if kind in ("price_below", "price_drop_percent"):
        prices = extract_prices(text, params.get("currency", "USD"), params.get("near", ""))
        if not prices:
            return False, "", new, "no price found"
        price = prices[0]
        new["price"] = price
        if kind == "price_below":
            cond = price < float(params["threshold"])
            key = f"{price:.2f}"
            fired = cond and state.get("alerted") != key
            new["alerted"] = key if cond else None                     # re-arm once the price goes back above the threshold
            return fired, f"Price is {price:.2f}, below your limit of {float(params['threshold']):.2f}.", new, key
        base = state.get("baseline_price")
        if base is None:
            new["baseline_price"] = price
            return False, "", new, f"{price:.2f}"
        cond = price <= base * (1 - float(params["percent"]) / 100)
        key = f"{price:.2f}"
        fired = cond and state.get("alerted") != key
        new["alerted"] = key if cond else None
        return fired, f"Price fell from {base:.2f} to {price:.2f} ({(1 - price / base) * 100:.0f}% lower).", new, key
    if kind in ("feed_keyword", "mail_arrival"):
        seen = set(state.get("seen", []))
        hits = [i for i in obs.get("items", []) if i["id"] not in seen]
        first = "seen" not in state
        new["seen"] = sorted(seen | {i["id"] for i in obs.get("items", [])})[-300:]
        if first:
            return False, "", new, "baseline"        # do not alert for everything that already existed
        return bool(hits), "; ".join(i["title"] for i in hits[:3]), new, str(len(hits))
    if kind == "file_change":
        sig = obs.get("sig", "")
        new["sig"] = sig
        if "sig" not in state:
            return False, "", new, "baseline"
        return sig != state["sig"], f"{params['path']} changed.", new, sig
    if kind == "calendar_soon":
        alerted = set(state.get("alerted_ids", []))
        soon = [e for e in obs.get("items", []) if e["id"] not in alerted]
        new["alerted_ids"] = sorted(alerted | {e["id"] for e in soon})[-100:]
        return bool(soon), "; ".join(f"{e['title']} at {e['when']}" for e in soon[:3]), new, str(len(soon))
    raise Validation(f"unknown watch kind {kind}")


class Watches:
    def __init__(self, store, fetch=None, observers=None, on_alert=None, audit=None, clock=_now, max_per_tick=3):
        """observers: {kind: fn(params)->obs dict} for non-page kinds (mail, feed, file, calendar).
        on_alert(watch, message, value) is called once per fired alert."""
        self.st, self.fetch, self.observers, self.on_alert, self.audit = store, fetch or http_fetch, observers or {}, on_alert, audit
        self.clock, self.max_per_tick = clock, max_per_tick
        store.conn.executescript(SCHEMA)

    # ---- CRUD
    @dbcall
    def create(self, kind: str, params: dict, name: str = "", interval_min: int = 60) -> dict:
        if kind not in KINDS:
            raise Validation(f"kind must be one of {KINDS}")
        params = self._validate(kind, params)
        interval = max(MIN_INTERVAL, min(int(interval_min), 7 * 24 * 60))
        now = self.clock()
        name = (name or self._name(kind, params))[:100]
        with self.st.conn:
            cur = self.st.conn.execute(
                "insert into watch(name,kind,params,interval_min,created,next_check) values(?,?,?,?,?,?)",
                (name, kind, json.dumps(params), interval, now.isoformat(), now.isoformat()))
        if self.audit:
            self.audit.record("user", "watch.create", kind, meta={"interval": interval})
        return self.get(cur.lastrowid)

    @staticmethod
    def _name(kind, p):
        return {"change": f"Changes on {p.get('url', '')[:50]}", "contains": f"“{p.get('text', '')}” appears", "absent": f"“{p.get('text', '')}” disappears",
                "price_below": f"Price below {p.get('threshold')}", "price_drop_percent": f"Price drops {p.get('percent')}%",
                "feed_keyword": f"Feed: {p.get('keyword', '')}", "mail_arrival": f"Mail: {p.get('query', '')}",
                "file_change": f"File {p.get('path', '')}", "calendar_soon": "Event starting soon"}[kind]

    @staticmethod
    def _validate(kind: str, p: dict) -> dict:
        p = dict(p or {})
        def need(*keys):
            for k in keys:
                if p.get(k) in (None, ""):
                    raise Validation(f"'{k}' is required for a {kind} watch")
        if kind in ("change", "contains", "absent", "price_below", "price_drop_percent"):
            need("url")
            _safe_url(p["url"])
        if kind in ("contains", "absent"):
            need("text")
        if kind == "price_below":
            need("threshold")
            p["threshold"] = float(p["threshold"])
            if p["threshold"] <= 0:
                raise Validation("the price limit must be positive")
        if kind == "price_drop_percent":
            need("percent")
            p["percent"] = float(p["percent"])
            if not 0 < p["percent"] < 100:
                raise Validation("percent must be between 0 and 100")
        if kind in ("price_below", "price_drop_percent"):
            p["currency"] = str(p.get("currency", "USD")).upper()
            if p["currency"] not in PRICE_RX:
                raise Validation(f"unsupported currency {p['currency']}", f"Use one of {sorted(PRICE_RX)}")
        if kind == "feed_keyword":
            need("feed_url", "keyword")
            _safe_url(p["feed_url"])
        if kind == "mail_arrival":
            need("query")
        if kind == "file_change":
            need("path")
        if kind == "calendar_soon":
            p["minutes"] = max(5, min(int(p.get("minutes", 30)), 240))
        return p

    @dbcall
    def get(self, wid: int) -> dict:
        r = self.st.conn.execute("select * from watch where id=?", (wid,)).fetchone()
        if r is None:
            raise NotFound(f"watch {wid} not found")
        d = dict(r)
        d["params"], d["state"] = json.loads(d["params"]), json.loads(d["state"])
        return d

    @dbcall
    def list(self) -> list[dict]:
        return [self.get(r["id"]) for r in self.st.conn.execute("select id from watch order by id desc")]

    @dbcall
    def observations(self, wid: int, limit=50) -> list[dict]:
        self.get(wid)
        return [dict(r) for r in self.st.conn.execute("select * from watch_obs where watch_id=? order by id desc limit ?", (wid, limit))]

    @dbcall
    def pause(self, wid: int, reason="paused by you") -> dict:
        self.get(wid)
        with self.st.conn:
            self.st.conn.execute("update watch set status='paused', paused_reason=? where id=?", (reason, wid))
        return self.get(wid)

    @dbcall
    def resume(self, wid: int) -> dict:
        self.get(wid)
        with self.st.conn:
            self.st.conn.execute("update watch set status='active', paused_reason='', fail_count=0, next_check=? where id=?", (self.clock().isoformat(), wid))
        return self.get(wid)

    @dbcall
    def delete(self, wid: int):
        self.get(wid)
        with self.st.conn:
            self.st.conn.execute("delete from watch_obs where watch_id=?", (wid,))
            self.st.conn.execute("delete from watch where id=?", (wid,))

    # ---- running
    @dbcall
    def due(self) -> list[dict]:
        return [self.get(r["id"]) for r in self.st.conn.execute(
            "select id from watch where status='active' and next_check<=? order by next_check limit ?", (self.clock().isoformat(), self.max_per_tick))]

    async def tick(self) -> list[dict]:
        """Check every due watch, concurrently (bounded by `max_per_tick`). Each check contains its own failures."""
        due = await aio.run_blocking(self.due)
        return await aio.gather_bounded([self.check(w["id"]) for w in due], limit=max(1, self.max_per_tick))

    async def check(self, wid: int) -> dict:
        """Observe + evaluate one watch and persist the outcome. Only cancellation and NotFound escape."""
        w = await aio.run_blocking(self.get, wid)
        t0 = time.monotonic()
        try:
            obs = await self._observe(w)
            fired, msg, state, value = evaluate(w["kind"], w["params"], w["state"], obs)
            await aio.run_blocking(self._record, w, value, fired, "", state)
            if fired:
                await aio.run_blocking(self._bump_alerts, wid)
                if self.audit:
                    self.audit.record("system", "watch.fired", w["kind"], meta={"watch": wid})
                if self.on_alert:
                    try:
                        await xcall(self.on_alert, await aio.run_blocking(self.get, wid), msg, value)
                    except Exception:  # noqa: BLE001 - alert delivery is best effort; the observation is already saved
                        log.warning("watch alert delivery failed for %s", wid, exc_info=True)
        except AppError as e:
            await self._fail(w, e.message or e.code)
        except Exception as e:  # noqa: BLE001 - unexpected fault: same backoff path, logged with traceback
            log.exception("watch %s crashed", wid)
            await self._fail(w, type(e).__name__)
        if self.audit:
            self.audit.record("system", "watch.check", w["kind"], meta={"watch": wid}, latency_ms=(time.monotonic() - t0) * 1000)
        return await aio.run_blocking(self.get, wid)

    def _bump_alerts(self, wid: int) -> None:
        with self.st.conn:
            self.st.conn.execute("update watch set alerts=alerts+1 where id=?", (wid,))

    async def _observe(self, w: dict) -> dict:
        k, p = w["kind"], w["params"]
        if k in ("change", "contains", "absent", "price_below", "price_drop_percent"):
            return {"text": await xcall(self.fetch, p["url"])}
        obs = self.observers.get(k)
        if obs is None:
            raise Validation(f"{k} watches are not available right now")
        return await xcall(obs, p)

    def _record(self, w, value, fired, error, state):
        now = self.clock()
        with self.st.conn:
            self.st.conn.execute("insert into watch_obs(watch_id,ts,value,fired,error) values(?,?,?,?,?)",
                                 (w["id"], now.isoformat(), str(value)[:200], int(fired), error))
            self.st.conn.execute("delete from watch_obs where watch_id=? and id not in (select id from watch_obs where watch_id=? order by id desc limit 200)",
                                 (w["id"], w["id"]))
            self.st.conn.execute(
                "update watch set state=?, last_check=?, next_check=?, last_value=?, fail_count=0 where id=?",
                (json.dumps(state), now.isoformat(), (now + datetime.timedelta(minutes=w["interval_min"])).isoformat(), str(value)[:200], w["id"]))

    async def _fail(self, w, why: str):
        n = await aio.run_blocking(self._fail_db, w, why)
        if n >= MAX_FAILS and self.on_alert:
            try:
                await xcall(self.on_alert, await aio.run_blocking(self.get, w["id"]),
                            f"This watch was paused after {n} failed checks: {why[:100]}", "paused")
            except Exception:  # noqa: BLE001
                log.warning("pause notice failed", exc_info=True)

    def _fail_db(self, w, why: str) -> int:
        n = w["fail_count"] + 1
        now = self.clock()
        wait = min(w["interval_min"] * (2 ** n), MAX_BACKOFF_MIN)
        with self.st.conn:
            self.st.conn.execute("insert into watch_obs(watch_id,ts,error) values(?,?,?)", (w["id"], now.isoformat(), why[:200]))
            self.st.conn.execute("update watch set fail_count=?, last_check=?, next_check=? where id=?",
                                 (n, now.isoformat(), (now + datetime.timedelta(minutes=wait)).isoformat(), w["id"]))
            if n >= MAX_FAILS:
                self.st.conn.execute("update watch set status='paused', paused_reason=? where id=?",
                                     (f"paused after {n} failed checks: {why[:100]}", w["id"]))
        return n
