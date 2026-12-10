"""PV-12, PV-22, PV-23: the presenter inside ChatEngine._final (rules view at once, local-model view in the background)."""
import asyncio
from types import SimpleNamespace

import pytest

from kai.chat import ChatEngine
from kai.identity import Identity
from kai.store import Store

LONG = ("TCS revenue grew from 10 in 2023 to 20 in 2024 to 30 thousand crore in 2025, over three years. "
        "Infosys is smaller and grew more slowly. Both are IT firms with strong cash. " * 6
        + "\n\nSources:\n[1] TCS annual report - https://www.tcs.com/investors\n[2] Infosys - https://www.infosys.com/ir")


class Bus:
    def __init__(self):
        self.events = []

    def publish(self, t, d):
        self.events.append((t, d))


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "k.db")


def mk(st, ask=None, bus=None):
    e = ChatEngine(st, lambda k, p: "x", lambda q: [], event_bus=bus)
    e.presenter_ask = ask
    return e


async def _final(e, sid, text, meta=None, question="tcs revenue"):
    e._turn_text.set(question)
    out = await e._final(sid, "text", text, meta=meta)
    await asyncio.gather(*list(e._view_tasks))
    return out["message"]


def test_final_moves_sources_to_meta_and_adds_rules_view(st):
    sid = st.create_session()
    m = asyncio.run(_final(mk(st), sid, "Steps:\n\n1. Install it\n2. Run it\n\nSee https://docs.x.dev/setup"))
    assert "http" not in m["content"]
    assert m["meta"]["sources"][0]["host"] == "docs.x.dev"
    assert [b["type"] for b in m["meta"]["view"]["blocks"]] == ["markdown", "steps", "markdown"]


def test_plain_reply_meta_untouched(st):
    sid = st.create_session()
    m = asyncio.run(_final(mk(st), sid, "Hi! How can I help you today?", question="hi"))
    assert m["content"] == "Hi! How can I help you today?" and m["meta"] is None


def test_status_reply_with_dedicated_card_gets_no_view(st):
    sid = st.create_session()
    m = asyncio.run(_final(mk(st), sid, "On it.\n\n1. open\n2. read", meta={"browser_run": "r1"}))
    assert "view" not in m["meta"]


def test_smart_view_lands_in_background_and_publishes_event(st):
    calls = []

    async def ask(kind, prompt, **kw):
        calls.append(kw)
        return SimpleNamespace(text='{"blocks":[{"type":"chart","kind":"line","labels":["2023","2024","2025"],'
                                     '"series":[{"name":"TCS","values":[10,20,30]}]},{"type":"markdown","text":'
                                     f'{__import__("json").dumps(LONG.split(chr(10) + chr(10) + "Sources")[0])}' + "}]}")
    bus = Bus()
    sid = st.create_session()
    m = asyncio.run(_final(mk(st, ask, bus), sid, LONG))
    assert calls and calls[0]["feature"] == "present" and calls[0]["tier"] == "local"
    stored = st.get_chat_message(m["id"])
    assert stored["meta"]["view"]["by"] == "local" and stored["meta"]["view"]["blocks"][0]["type"] == "chart"
    assert len(stored["meta"]["sources"]) == 2
    assert bus.events and bus.events[0][0] == "message_view" and bus.events[0][1]["id"] == m["id"]


def test_rules_mode_skips_model_and_off_mode_drops_view(st):
    called = []

    async def ask(*a, **k):
        called.append(1)
    sid = st.create_session()
    Identity(st).update({"answer_view": "rules"})
    asyncio.run(_final(mk(st, ask), sid, LONG))
    assert called == []
    Identity(st).update({"answer_view": "off"})
    m = asyncio.run(_final(mk(st, ask), sid, "Steps:\n\n1. a\n2. b\n\nhttps://x.dev"))
    assert "view" not in m["meta"] and m["meta"]["sources"][0]["host"] == "x.dev"


def test_answer_view_setting_validated(st):
    from kai.errors import Validation
    with pytest.raises(Validation):
        Identity(st).update({"answer_view": "fancy"})
    assert Identity(st).get()["answer_view"] == "smart"


def test_update_chat_meta_merges(st):
    sid = st.create_session()
    mid = st.add_chat(sid, "assistant", "text", "x", meta={"a": 1})
    assert st.update_chat_meta(mid, {"b": 2, "a": None}) == {"b": 2}
    assert st.get_chat_message(mid)["meta"] == {"b": 2}
    assert st.update_chat_meta(99999, {"b": 1}) is None


LEGACY = "Fastest is 6 h 50 m [2].\n\nSources:\n[1] redBus - https://www.redbus.in/x\n[2] RailYatri - https://www.railyatri.in/y"


def test_relayout_upgrades_a_legacy_reply_and_honours_format(st):
    sid = st.create_session()
    st.add_chat(sid, "user", "text", "trains")
    mid = st.add_chat(sid, "assistant", "text", LEGACY, meta={"tier": "web"})
    e = mk(st)
    m = asyncio.run(e.relayout(mid))
    assert m["content"] == "Fastest is 6 h 50 m [2]." and [s["host"] for s in m["meta"]["sources"]] == ["redbus.in", "railyatri.in"]
    assert m["meta"]["tier"] == "web"
    sid2 = st.create_session()
    mid2 = st.add_chat(sid2, "assistant", "text", "Steps:\n\n1. a\n2. b")
    assert asyncio.run(e.relayout(mid2))["meta"]["view"]["blocks"][1]["type"] == "steps"
    assert "view" not in (asyncio.run(e.relayout(mid2, "text"))["meta"] or {})
    with pytest.raises(ValueError):
        asyncio.run(e.relayout(mid2, "fancy"))
    uid = st.add_chat(sid2, "user", "text", "hi")
    with pytest.raises(ValueError):
        asyncio.run(e.relayout(uid))
