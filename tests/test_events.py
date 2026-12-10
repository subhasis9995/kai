import asyncio
import json
import threading

from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.events import EventBus, EventPump, event_stream, make_events_api, sse_format


async def test_publish_reaches_all_subscribers_and_replays_recent():
    bus = EventBus(history=3)
    a, b = bus.subscribe(), bus.subscribe()
    bus.publish("jobs", {"title": "hi"})
    assert (await asyncio.wait_for(a.get(), 1))["type"] == "jobs"
    assert (await asyncio.wait_for(b.get(), 1))["data"]["title"] == "hi"
    late = bus.subscribe(replay=True)
    assert (await asyncio.wait_for(late.get(), 1))["type"] == "jobs"  # new client sees the state it missed (notifications are not replayed)
    for i in range(5):
        bus.publish("x", {"i": i})
    assert [e["data"]["i"] for e in bus.recent()][-3:] == [2, 3, 4] and len(bus.recent()) == 3  # ring buffer


async def test_unsubscribe_releases_queue_and_slow_client_never_blocks_publisher():
    bus = EventBus(queue_size=2)
    q = bus.subscribe()
    for i in range(10):  # nobody reads: must not block or grow without bound
        bus.publish("x", {"i": i})
    assert q.qsize() <= 2
    assert [q.get_nowait()["data"]["i"] for _ in range(2)] == [8, 9]  # drop-oldest: the newest survive
    bus.unsubscribe(q)
    assert bus.subscriber_count() == 0


async def test_publish_from_a_foreign_thread_is_delivered_on_the_subscribers_loop():
    bus = EventBus()
    q = bus.subscribe()
    t = threading.Thread(target=lambda: [bus.publish("x", {"i": i}) for i in range(3)])
    t.start()
    got = [(await asyncio.wait_for(q.get(), 2))["data"]["i"] for _ in range(3)]
    t.join(2)
    assert got == [0, 1, 2]  # order preserved, publisher never blocked


async def test_publish_ignores_subscribers_of_a_closed_loop():
    bus = EventBus()
    async def sub():
        bus.subscribe()
    t = threading.Thread(target=lambda: asyncio.run(sub()))  # a loop that subscribes, then ends and closes
    t.start()
    t.join(5)
    assert bus.subscriber_count() == 1
    bus.publish("x", {})  # publishing from this loop must not raise; the dead subscriber is dropped
    assert bus.subscriber_count() == 0


def test_sse_format():
    s = sse_format({"id": 7, "type": "job", "data": {"a": 1}})
    assert s.startswith("id: 7\nevent: job\ndata: ") and s.endswith("\n\n") and json.loads(s.split("data: ")[1]) == {"a": 1}


async def test_pump_publishes_only_changes():
    bus = EventBus()
    q = bus.subscribe()
    state = {"jobs": [{"name": "brief", "running": False}], "models": ["a"]}
    pump = EventPump(bus, {"jobs": lambda: state["jobs"], "models": lambda: state["models"]})
    await pump.tick()
    assert {q.get_nowait()["type"], q.get_nowait()["type"]} == {"jobs", "models"}
    await pump.tick()
    assert q.empty()  # unchanged: silence
    state["jobs"] = [{"name": "brief", "running": True}]
    await pump.tick()
    e = q.get_nowait()
    assert e["type"] == "jobs" and e["data"][0]["running"] is True and q.empty()


async def test_pump_accepts_async_sources():
    bus = EventBus()
    q = bus.subscribe()

    async def src():
        return {"n": 1}
    await EventPump(bus, {"a": src}).tick()
    assert q.get_nowait()["data"] == {"n": 1}


async def test_pump_survives_a_failing_source_and_stops_promptly():
    bus = EventBus()
    calls = []
    pump = EventPump(bus, {"bad": lambda: 1 / 0, "good": lambda: calls.append(1) or {"ok": 1}})
    await pump.tick()
    assert calls == [1]
    stop = asyncio.Event()
    task = asyncio.create_task(pump.loop(stop=stop, interval=30))
    await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, 2)  # wakes from its 30s sleep immediately


async def test_pump_loop_with_injected_sleep_and_cancellation():
    bus = EventBus()
    ticks = []
    slept = []

    async def fake_sleep(s):
        slept.append(s)
        if len(slept) >= 3:
            await asyncio.sleep(3600)  # park: the test cancels us here

    task = asyncio.create_task(EventPump(bus, {"t": lambda: ticks.append(1) or len(ticks)}).loop(interval=2, sleep=fake_sleep))
    for _ in range(100):
        if len(slept) >= 3:
            break
        await asyncio.sleep(0.01)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    assert slept[:3] == [2, 2, 2] and len(ticks) == 3 and task.cancelled()


async def test_event_stream_replays_then_streams_and_unsubscribes():
    bus, stop = EventBus(), threading.Event()
    bus.publish("jobs", {"title": "Good morning"})
    g = event_stream(bus, stop, heartbeat=0.05)
    first = await anext(g)
    assert first.startswith("id: 1\nevent: jobs") and "Good morning" in first
    assert (await anext(g)).startswith(": keep-alive")  # idle -> heartbeat
    bus.publish("job", {"n": 1})
    assert "event: job" in await anext(g)
    assert bus.subscriber_count() == 1
    await g.aclose()  # client left
    assert bus.subscriber_count() == 0


async def test_stream_ends_when_app_stops_and_leaks_nothing():
    bus, stop = EventBus(), asyncio.Event()
    g = event_stream(bus, stop, heartbeat=0.05)
    stop.set()
    assert [x async for x in g] == [] and bus.subscriber_count() == 0


async def test_stream_cancelled_mid_wait_unsubscribes():
    bus, stop = EventBus(), threading.Event()

    async def consume():
        async for _ in event_stream(bus, stop, heartbeat=60):
            pass
    t = asyncio.create_task(consume())
    for _ in range(100):
        if bus.subscriber_count():
            break
        await asyncio.sleep(0.01)
    assert bus.subscriber_count() == 1
    t.cancel()
    try:
        await t
    except asyncio.CancelledError:
        pass
    assert bus.subscriber_count() == 0


def test_endpoint_headers():
    bus, stop = EventBus(), threading.Event()
    stop.set()
    app = FastAPI()
    app.include_router(make_events_api(bus, stop))
    r = TestClient(app).get("/api/events")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
