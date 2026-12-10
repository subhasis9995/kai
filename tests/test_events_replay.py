"""A reconnecting page gets the latest state again, but never re-shows old one-shot notifications as new pop-ups."""
from kai.events import EventBus


def test_replay_skips_notifications_but_keeps_state():
    bus = EventBus()
    bus.publish("notification", {"title": "Routine “Mail triage” ran"})
    bus.publish("work", [{"key": "runs:1"}])
    q = bus.subscribe(replay=True)
    got = []
    while not q.empty():
        got.append(q.get_nowait()["type"])
    assert got == ["work"]
    bus.publish("notification", {"title": "live one"})          # live notifications still arrive
    assert q.get_nowait()["data"]["title"] == "live one"
