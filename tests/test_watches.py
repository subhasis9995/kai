import datetime as dt

import pytest

from kai.audit import Audit
from kai.automation import watches as W
from kai.automation.watches import Watches, evaluate, extract_prices, visible_text
from kai.errors import NotFound, ProviderDown, Timeout, Validation
from kai.store import Store


@pytest.fixture(autouse=True)
def no_dns(monkeypatch):
    monkeypatch.setattr(W, "_safe_url", lambda u: u)        # creation must not depend on the network


# ------------------------------------------------------------------ pure evaluation
def ev(kind, params, state, text="", **obs):
    return evaluate(kind, params, state, {"text": text, **obs})


def test_change_sets_a_baseline_then_fires_only_on_a_real_change():
    fired, _, st, _ = ev("change", {}, {}, "Hello   world")
    assert not fired and "hash" in st
    assert not ev("change", {}, st, "Hello world")[0]                # whitespace-only difference is not a change
    fired, msg, st2, _ = ev("change", {}, st, "Hello there")
    assert fired and "changed" in msg and st2["hash"] != st["hash"]


def test_contains_fires_on_the_transition_not_every_check():
    p = {"text": "In stock"}
    f1, _, s1, _ = ev("contains", p, {}, "Sold out")
    f2, _, s2, _ = ev("contains", p, s1, "Now IN STOCK!")
    f3, _, s3, _ = ev("contains", p, s2, "In stock still")
    f4, _, s4, _ = ev("contains", p, s3, "Gone")
    f5, _, _, _ = ev("contains", p, s4, "In stock again")
    assert [f1, f2, f3, f4, f5] == [False, True, False, False, True]


def test_absent_fires_when_the_text_disappears():
    p = {"text": "Sold out"}
    s0 = ev("absent", p, {}, "Sold out")[2]
    fired, msg, _, _ = ev("absent", p, s0, "Available now")
    assert fired and "no longer" in msg


def test_price_below_dedupes_and_rearms_after_the_price_recovers():
    p = {"threshold": 20, "currency": "USD"}
    _, _, s, _ = ev("price_below", p, {}, "Widget $25.00")
    f1, msg, s, _ = ev("price_below", p, s, "Widget $19.99")
    f2, _, s, _ = ev("price_below", p, s, "Widget $19.99")            # same low price: no second alert
    f3, _, s, _ = ev("price_below", p, s, "Widget $18.50")            # even lower: alert again
    f4, _, s, _ = ev("price_below", p, s, "Widget $30")               # back above the limit
    f5, _, s, _ = ev("price_below", p, s, "Widget $19.99")            # dips again: alert again
    assert [f1, f2, f3, f4, f5] == [True, False, True, False, True] and "19.99" in msg and "20.00" in msg


def test_no_price_found_never_fires_and_never_crashes():
    fired, _, st, val = ev("price_below", {"threshold": 5, "currency": "USD"}, {}, "Coming soon")
    assert not fired and val == "no price found"


def test_price_drop_percent_uses_the_first_seen_price_as_baseline():
    p = {"percent": 10, "currency": "USD"}
    _, _, s, _ = ev("price_drop_percent", p, {}, "$100.00")
    f1, _, s, _ = ev("price_drop_percent", p, s, "$95.00")
    f2, msg, s, _ = ev("price_drop_percent", p, s, "$89.00")
    f3, _, s, _ = ev("price_drop_percent", p, s, "$89.00")
    assert [f1, f2, f3] == [False, True, False] and "11% lower" in msg


def test_item_watches_ignore_what_already_existed_at_the_baseline():
    items = lambda *ids: {"items": [{"id": i, "title": f"Post {i}"} for i in ids]}     # noqa: E731
    _, _, s, _ = evaluate("feed_keyword", {}, {}, items("a", "b"))
    f1, msg, s, _ = evaluate("feed_keyword", {}, s, items("a", "b", "c"))
    f2, _, s, _ = evaluate("feed_keyword", {}, s, items("a", "b", "c"))
    assert [f1, f2] == [True, False] and msg == "Post c"
    _, _, m, _ = evaluate("mail_arrival", {}, {}, items("m1"))
    assert evaluate("mail_arrival", {}, m, items("m1", "m2"))[0]


def test_file_change_and_calendar_soon():
    _, _, s, _ = evaluate("file_change", {"path": "a.txt"}, {}, {"sig": "1"})
    assert evaluate("file_change", {"path": "a.txt"}, s, {"sig": "2"})[0] and not evaluate("file_change", {"path": "a.txt"}, s, {"sig": "1"})[0]
    cal = {"items": [{"id": "e1", "title": "Dentist", "when": "10:00"}]}
    f1, msg, s, _ = evaluate("calendar_soon", {}, {}, cal)
    f2, _, _, _ = evaluate("calendar_soon", {}, s, cal)
    assert f1 and "Dentist at 10:00" in msg and not f2


def test_extract_prices_currencies_thousands_and_anchor():
    assert extract_prices("Was $1,299.00 now $999", "USD") == [1299.0, 999.0]
    assert extract_prices("Price ₹1,00,000.50 only", "INR") == [100000.5]
    assert extract_prices("Preis 1.234,56 € netto", "EUR") == []            # symbol after the number is not matched
    assert extract_prices("Preis € 1.234,56 netto", "EUR") == [1234.56]
    assert extract_prices("£45.10", "GBP") == [45.1]
    text = "Header $5 banner. Acme Widget Pro - great value $19.99 . Other item $2.50"
    assert extract_prices(text, "USD", near="Acme Widget Pro") == [19.99, 2.5][:2] or extract_prices(text, "USD", near="Acme Widget Pro")[0] == 19.99
    assert extract_prices(text, "USD", near="missing product") == []
    with pytest.raises(Validation):
        extract_prices("x", "XYZ")


def test_visible_text_keeps_header_prices_and_drops_scripts():
    t = visible_text("<header>Deal $9.99</header><script>var price='$1.00'</script><style>.x{}</style><p>Body   text</p>")
    assert "$9.99" in t and "$1.00" not in t and "Body text" in t


# ------------------------------------------------------------------ engine
class Clock:
    def __init__(self):
        self.t = dt.datetime(2026, 9, 26, 10, 0, tzinfo=dt.UTC)

    def __call__(self):
        return self.t

    def advance(self, minutes):
        self.t += dt.timedelta(minutes=minutes)


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    clock, alerts, pages = Clock(), [], {"text": "Widget $25.00"}
    box = {"fail": None}

    def fetch(url):
        if box["fail"]:
            raise box["fail"]
        return pages["text"]
    w = Watches(st, fetch=fetch, on_alert=lambda watch, msg, val: alerts.append((watch["id"], msg, val)), audit=Audit(st), clock=clock)
    return w, clock, alerts, pages, box


def test_create_validates_and_clamps(env):
    w, *_ = env
    with pytest.raises(Validation):
        w.create("nonsense", {})
    with pytest.raises(Validation):
        w.create("price_below", {"url": "https://x.example"})                       # threshold missing
    with pytest.raises(Validation):
        w.create("price_below", {"url": "https://x.example", "threshold": -1})
    with pytest.raises(Validation):
        w.create("price_drop_percent", {"url": "https://x.example", "percent": 150})
    with pytest.raises(Validation):
        w.create("price_below", {"url": "https://x.example", "threshold": 5, "currency": "XYZ"})
    x = w.create("contains", {"url": "https://x.example", "text": "In stock"}, interval_min=1)
    assert x["interval_min"] == 15 and x["name"].startswith("“In stock”")


async def test_tick_runs_due_watches_baselines_alerts_once_and_reschedules(env):
    w, clock, alerts, pages, _ = env
    a = w.create("price_below", {"url": "https://shop.example/w", "threshold": 20}, "Widget", interval_min=60)
    assert len(await w.tick()) == 1 and alerts == [] and w.get(a["id"])["last_value"] == "25.00"
    assert await w.tick() == []                                                           # not due yet
    clock.advance(61)
    pages["text"] = "Widget $19.99"
    await w.tick()
    assert alerts == [(a["id"], "Price is 19.99, below your limit of 20.00.", "19.99")]
    clock.advance(61)
    await w.tick()
    assert len(alerts) == 1                                                         # same low price: deduplicated
    got = w.get(a["id"])
    assert got["alerts"] == 1 and got["status"] == "active" and len(w.observations(a["id"])) == 3


async def test_failures_back_off_exponentially_then_auto_pause_with_a_visible_reason(env):
    w, clock, alerts, pages, box = env
    a = w.create("change", {"url": "https://x.example"}, interval_min=60)
    box["fail"] = ProviderDown("page returned HTTP 503")
    waits = []
    for _ in range(6):
        await w.check(a["id"])
        g = w.get(a["id"])
        waits.append(round((dt.datetime.fromisoformat(g["next_check"]) - clock.t).total_seconds() / 60))
    assert waits[:4] == [120, 240, 480, 960] and waits[4] == 1440 and waits[5] == 1440         # capped at 24 h
    g = w.get(a["id"])
    assert g["status"] == "paused" and "paused after 6 failed checks" in g["paused_reason"] and g["fail_count"] == 6
    assert alerts[-1][1].startswith("This watch was paused") and alerts[-1][2] == "paused"
    assert w.due() == []                                                            # paused watches never run
    box["fail"] = None
    r = w.resume(a["id"])
    assert r["status"] == "active" and r["fail_count"] == 0 and len(w.due()) == 1


async def test_one_success_resets_the_failure_count(env):
    w, clock, alerts, pages, box = env
    a = w.create("change", {"url": "https://x.example"})
    box["fail"] = Timeout("slow")
    await w.check(a["id"])
    await w.check(a["id"])
    assert w.get(a["id"])["fail_count"] == 2
    box["fail"] = None
    await w.check(a["id"])
    assert w.get(a["id"])["fail_count"] == 0 and w.observations(a["id"])[0]["error"] == ""


async def test_a_crashing_alert_handler_does_not_lose_the_observation(env):
    w, clock, alerts, pages, box = env
    w.on_alert = lambda *a: (_ for _ in ()).throw(RuntimeError("sink exploded"))
    a = w.create("contains", {"url": "https://x.example", "text": "Widget"})
    await w.check(a["id"])
    g = w.get(a["id"])
    assert g["alerts"] == 1 and g["fail_count"] == 0 and w.observations(a["id"])[0]["fired"] == 1


async def test_non_page_kinds_use_their_observers_and_report_when_unavailable(env, tmp_path):
    w, clock, alerts, pages, box = env
    ids = {"items": [{"id": "m1", "title": "Invoice"}]}
    w.observers["mail_arrival"] = lambda p: ids
    a = w.create("mail_arrival", {"query": "from:boss"})
    await w.check(a["id"])
    ids["items"] = ids["items"] + [{"id": "m2", "title": "Re: Invoice"}]
    clock.advance(61)
    await w.check(a["id"])
    assert alerts == [(a["id"], "Re: Invoice", "1")]
    b = w.create("calendar_soon", {})
    await w.check(b["id"])                                                                 # no calendar observer wired
    assert w.get(b["id"])["fail_count"] == 1 and "not available" in w.observations(b["id"])[0]["error"]


async def test_pause_delete_history_cap_and_missing(env):
    w, clock, alerts, pages, box = env
    a = w.create("change", {"url": "https://x.example"}, interval_min=15)
    for _ in range(230):
        clock.advance(16)
        await w.check(a["id"])
    assert len(w.observations(a["id"], limit=1000)) == 200                           # bounded history
    assert w.pause(a["id"])["paused_reason"] == "paused by you" and w.due() == []
    w.delete(a["id"])
    with pytest.raises(NotFound):
        w.get(a["id"])


async def test_real_http_page_change_is_detected_through_a_local_fixture_site(tmp_path, monkeypatch):
    from kai.browser.fixtures import FixtureSite
    site = await FixtureSite().start()
    try:
        st = Store(tmp_path / "d.db")
        alerts = []
        w = Watches(st, on_alert=lambda watch, msg, val: alerts.append(msg), clock=Clock())
        a = w.create("price_below", {"url": site.base + "/price", "threshold": 15})
        await w.check(a["id"])
        assert alerts == [] and w.get(a["id"])["last_value"] == "19.99"
        site.state["price"] = "12.00"
        await w.check(a["id"])
        assert len(alerts) == 1 and "12.00" in alerts[0]
    finally:
        await site.stop()


async def test_tick_checks_due_watches_concurrently_and_a_hung_fetch_does_not_block_others(env):
    import asyncio
    w = env[0]
    gate, order = asyncio.Event(), []

    async def fetch(url):
        order.append(url)
        if url.endswith("slow"):
            await gate.wait()
        return "page"
    w.fetch = fetch
    slow = w.create("change", {"url": "http://example.com/slow"})
    fast = w.create("change", {"url": "http://example.com/fast"})
    t = asyncio.create_task(w.tick())
    for _ in range(100):
        if w.get(fast["id"])["last_check"]:
            break
        await asyncio.sleep(0.01)
    assert w.get(fast["id"])["last_check"] and not w.get(slow["id"])["last_check"]  # fast finished while slow still waits
    gate.set()
    assert len(await asyncio.wait_for(t, 2)) == 2


async def test_cancelling_a_check_propagates_and_records_no_failure(env):
    import asyncio
    w = env[0]

    async def fetch(url):
        await asyncio.sleep(3600)
    w.fetch = fetch
    a = w.create("change", {"url": "http://example.com/x"})
    t = asyncio.create_task(w.check(a["id"]))
    await asyncio.sleep(0.05)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    assert w.get(a["id"])["fail_count"] == 0  # cancellation is not a failed check


async def test_http_fetch_maps_errors_to_typed_errors(monkeypatch):
    import httpx

    from kai.automation import watches as wm
    from kai.errors import ProviderDown, Timeout
    monkeypatch.setattr(wm, "_safe_url", lambda u: u)

    def handler(request):
        if request.url.path == "/slow":
            raise httpx.ReadTimeout("t", request=request)
        if request.url.path == "/500":
            return httpx.Response(500)
        return httpx.Response(200, text="<p>hello  <b>world</b></p>")
    c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    assert await wm.http_fetch("http://x.test/ok", client=c) == "hello world"
    with pytest.raises(Timeout) as e1:
        await wm.http_fetch("http://x.test/slow", client=c)
    assert e1.value.retryable is True
    with pytest.raises(ProviderDown):
        await wm.http_fetch("http://x.test/500", client=c)
    await c.aclose()
