"""PD-51 / DB-P1: mail, chat, browser results and files each produce exactly one episode with entity tags."""
from types import SimpleNamespace

import pytest

from kai.audit import Audit
from kai.entities import EntityStore
from kai.memory_cortex import MemoryCortex
from kai.observe import Observer
from kai.store import Store


@pytest.fixture
def ob(tmp_path):
    st = Store(tmp_path / "d.db")
    return Observer(st, MemoryCortex(st), EntityStore(st), ask=None)


def episodes(ob):
    return [dict(r) for r in ob.st.conn.execute("select * from cortex_memory where kind='episodic'")]


def tagged(ob, row):
    return {e["name"] for e in ob.entities_of(row["id"])}


async def test_chat_turn_once_with_entity_tags(ob):
    await ob.observe_chat("s1", "Call Anita Sharma about the Meesho invoice tomorrow")
    await ob.observe_chat("s1", "Call Anita Sharma about the Meesho invoice tomorrow")   # on_turn can fire twice for a turn
    (ep,) = episodes(ob)
    assert ep["subject"].startswith("chat:s1:") and {"Anita Sharma", "Meesho"} <= tagged(ob, ep)


async def test_mail_once_with_entity_tags(ob):
    await ob.observe_mail("m9", "Priya Nair <priya@x.example>", "Lease renewal with Godrej", "Please sign by Friday")
    await ob.observe_mail("m9", "Priya Nair <priya@x.example>", "Lease renewal with Godrej", "Please sign by Friday")
    (ep,) = episodes(ob)
    assert ep["subject"] == "mail:m9" and "Priya Nair" in tagged(ob, ep)


async def test_browser_result_once_with_entity_tags(ob):
    await ob.observe_browser("run1", "find phones on Amazon", "Found the Samsung Galaxy on Amazon for 15999")
    await ob.observe_browser("run1", "find phones on Amazon", "Found the Samsung Galaxy on Amazon for 15999")
    (ep,) = episodes(ob)
    assert ep["subject"] == "browser:run1" and {"Amazon", "Samsung Galaxy"} <= tagged(ob, ep)


def test_file_upload_hook_creates_one_episode(ob):
    from kai.attachments import Attachments
    att = Attachments(ob.st, embed=lambda t: ("hash:1", [1.0]))
    att.on_text = ob.observe_file_sync
    data = b"Agreement between Godrej Properties and Anita Sharma for the Pune flat. " * 5
    att.add("s1", "lease.txt", data)
    att.add("s1", "lease.txt", data)   # duplicate upload: not parsed again
    (ep,) = episodes(ob)
    assert ep["subject"].startswith("file:lease.txt:") and "Anita Sharma" in tagged(ob, ep)


async def test_poll_mail_calls_observer():
    from kai.automation.service import poll_mail
    seen = []

    class Obs:
        async def observe_mail(self, *a):
            seen.append(a)

    class Bus:
        st = SimpleNamespace(get_setting=lambda k, d=None: ["m1"] if k == "automation.mail_seen" else d, set_setting=lambda *a: None)

        def publish(self, *a):
            pass

    class Mail:
        def account_id(self):
            return "me"

        def kind(self):
            return "gmail"

        def search(self, q, n):
            return [{"id": "m1", "thread_id": "t", "from": "a", "subject": "old"}, {"id": "m2", "thread_id": "t2", "from": "Boss", "subject": "new"}]
    auto = SimpleNamespace(bus=Bus(), observer=Obs())
    await poll_mail(auto, SimpleNamespace(mail=Mail()))
    assert seen == [("m2", "Boss", "new", "")]


async def test_browser_run_done_hook_fires_only_on_success(tmp_path):
    from kai.agent_loop import LoopResult
    from kai.browser.agent import BrowserRun
    from kai.browser.runs import BrowserRuns, Gate
    from kai.policy import Ctx
    st = Store(tmp_path / "d.db")

    class Agent:
        max_steps = 25
        status = "done"

        async def run(self, goal, ctx, tracker, history, **kw):
            return BrowserRun(LoopResult(self.status, "Found the Samsung Galaxy on Amazon", history, steps=1), False, [])
    agent = Agent()
    runs = BrowserRuns(st, agent=agent, gate=Gate(), ctx_factory=lambda g: Ctx(user_text=g), audit=Audit(st), run_async=False)
    got = []
    runs.on_done = lambda rid, goal, final: got.append((rid, goal, final))
    await runs.start("find phones on Amazon")
    assert got and got[0][1] == "find phones on Amazon" and "Samsung" in got[0][2]
    agent.status = "error"
    await runs.start("another goal")
    assert len(got) == 1
