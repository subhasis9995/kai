"""Live check of P39 (P39-09 / A-WT1, A-ID1, A-RT1):
1. Real price watch fires on price drop.
2. Idea accepted -> creates a task in the store.
3. Scheduled routine 'weekday 8:00 unread-mail summary' parses, reviews, and runs.
"""
import datetime as dt
import json

from pydantic import BaseModel

from kai.audit import Audit
from kai.automation.bus import AutoBus
from kai.automation.ideas import Ideas
from kai.automation.inbox import Inbox
from kai.automation.routines import Routines
from kai.automation.watches import Watches, visible_text
from kai.browser.fixtures import FixtureSite
from kai.hands import build_hands
from kai.store import Store
from kai.tools_registry import Risk, Tool
from kai.vault import MemoryBackend


class Clock:
    def __init__(self, t=dt.datetime(2026, 9, 28, 2, 30, tzinfo=dt.UTC)):  # Monday 08:00 in Kolkata
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, minutes):
        self.t += dt.timedelta(minutes=minutes)


async def test_p39_09_live_price_watch_fires_on_change(monkeypatch, tmp_path):
    monkeypatch.setattr("kai.automation.watches._safe_url", lambda u: u)

    site = await FixtureSite().start()
    try:
        store = Store(tmp_path / "store.db")
        clock = Clock()
        alerts = []
        site.state["price"] = "29.99"

        import httpx
        def live_fetch(url):
            r = httpx.get(url, timeout=5)
            return visible_text(r.text)

        w = Watches(
            store,
            fetch=live_fetch,
            on_alert=lambda watch, msg, val: alerts.append((watch["id"], msg, val)),
            audit=Audit(store),
            clock=clock,
        )

        # Create price_below watch with threshold 20.00 against real local fixture server
        watch = w.create(
            "price_below",
            {"url": f"{site.base}/price", "threshold": 20.0, "currency": "USD"},
            name="Fixture Widget",
            interval_min=15,
        )
        wid = watch["id"]

        # 1. Baseline tick: price is $29.99 (above threshold) -> does not alert
        await w.tick()
        assert len(alerts) == 0
        assert w.get(wid)["last_value"] == "29.99"

        # 2. Site changes price to $14.99 (below threshold)
        site.state["price"] = "14.99"
        clock.advance(16)

        # 3. Next tick -> fires price alert!
        await w.tick()
        assert len(alerts) == 1
        assert alerts[0][0] == wid
        assert "14.99" in alerts[0][2]
        assert w.get(wid)["alerts"] == 1
    finally:
        await site.stop()


async def test_p39_09_live_idea_accepted_creates_task(tmp_path):
    store = Store(tmp_path / "store.db")
    created_tasks = []

    def make_task(action_data):
        tid = store.create_task("ideas", "agent", action_data.get("prompt", "Perform accepted idea"))
        created_tasks.append(tid)
        return f"task-{tid}"

    ideas = Ideas(
        store,
        sources={"mail": lambda: [{"thread_id": "th1", "from": "Client <c@corp.com>", "subject": "Contract review", "snippet": "Can we sign today?", "date": "Mon", "last_from_me": False}]},
        actions={"task": make_task},
        audit=Audit(store),
        clock=Clock(),
    )

    # 1. Refresh ideas from evidence
    new_ideas = await ideas.refresh()
    assert len(new_ideas) == 1
    iid = new_ideas[0]["id"]
    assert "Contract review" in new_ideas[0]["title"]

    # 2. Accept idea with custom edited prompt
    res = ideas.accept(iid, prompt="Draft signed contract acceptance")
    assert res["status"] == "accepted"
    assert len(created_tasks) == 1

    # 3. Verify task exists in store
    task = await store.a.get_task(created_tasks[0])
    assert task is not None
    assert task["status"] == "Queued"
    assert "Draft signed contract acceptance" in task["message"]


async def test_p39_09_live_routine_parses_and_executes(tmp_path):
    store = Store(tmp_path / "store.db")
    audit = Audit(store)
    hands = build_hands(store, audit, tmp_path / "v.json")
    hands.vault.b = MemoryBackend()

    log_notes = []

    class SearchArgs(BaseModel):
        query: str = ""

    class NoteArgs(BaseModel):
        text: str = ""

    hands.registry.register(
        Tool("mail_search", "search", SearchArgs, Risk.READ, lambda query="": "3 unread client emails", untrusted_output=True),
        replace=True,
    )
    hands.registry.register(
        Tool("note_add", "add note", NoteArgs, Risk.WRITE_LOCAL, lambda text="": log_notes.append(text) or "saved"),
        replace=True,
    )

    clock = Clock()
    bus = AutoBus(store, audit)
    inbox = Inbox(store, None, clock=clock)
    routines = Routines(store, hands.registry, hands.executor, bus, inbox, profile_tz=lambda: "Asia/Kolkata", audit=audit, clock=clock)

    # 1. Parse natural language "weekday 8:00 unread-mail summary" via LLM
    routine_spec = {
        "name": "Weekday unread mail summary",
        "trigger": {"type": "daily", "at": "08:00", "weekdays": [0, 1, 2, 3, 4]},
        "steps": [
            {"tool": "mail_search", "args": {"query": "is:unread"}, "save_as": "unread"},
            {"tool": "note_add", "args": {"text": "Summary for {{ today }}: {{ unread }}"}},
        ],
        "summary": "Summarize unread morning mail",
    }
    fenced = f"```json\n{json.dumps(routine_spec)}\n```"

    parsed = await routines.parse("weekday 8:00 unread-mail summary", lambda kind, prompt: fenced)
    assert parsed["name"] == "Weekday unread mail summary"
    assert parsed["status"] == "draft"

    # 2. Review and save routine as active
    rid = routines.create(parsed)["id"]
    routines.set_status(rid, "active")

    # 3. Clock tick at 08:00 Monday in Kolkata triggers routine
    runs = await routines.tick()
    assert len(runs) == 1
    assert runs[0] == rid

    run_records = routines.runs(rid)
    assert len(run_records) >= 1
    assert run_records[0]["status"] in ("done", "ok")

    # 4. Verify step side effect executed
    assert len(log_notes) == 1
    assert "Summary for 2026-09-28: 3 unread client emails" in log_notes[0]
