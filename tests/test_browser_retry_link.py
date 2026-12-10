"""PB-23 / BF-D3: asking for the same browse goal again in the same chat offers to continue the run that stopped, instead of starting a
third; `/browse!` starts fresh. The run-store tests need no browser; the chat tests use the full web app with a fake run manager."""
import json

import pytest
from tests.test_webapp import client

from kai.audit import Audit
from kai.browser.runs import BrowserRuns, Gate
from kai.store import Store


@pytest.fixture
def runs(tmp_path):
    st = Store(tmp_path / "d.db")
    return BrowserRuns(st, agent=type("A", (), {"ex": None, "max_steps": 25})(), gate=Gate(), ctx_factory=lambda g: None,
                       audit=Audit(st), run_async=False)


def make_run(runs, goal, status, origin="chat:s1"):
    rid = runs._store.create(runs.KIND, goal, origin=origin)
    runs._store.update(rid, status=status)
    return rid


# ---- the run store --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("status", ["stalled", "max_steps", "paused"])
def test_a_stopped_run_for_the_same_goal_in_the_same_chat_is_found(runs, status):
    rid = make_run(runs, "find mobile offers on amazon.in", status)
    assert runs.find_resumable("find mobile offers on amazon.in", "chat:s1")["id"] == rid


@pytest.mark.parametrize("status", ["done", "error", "cancelled", "running", "awaiting_review", "needs_user"])
def test_other_states_are_never_offered(runs, status):
    make_run(runs, "find mobile offers", status)
    assert runs.find_resumable("find mobile offers", "chat:s1") is None


def test_the_goal_is_compared_without_case_or_extra_spaces(runs):
    rid = make_run(runs, "Find  mobile offers", "stalled")
    assert runs.find_resumable("  find mobile   OFFERS ", "chat:s1")["id"] == rid


def test_another_chat_or_another_goal_is_not_confused_with_it(runs):
    make_run(runs, "find mobile offers", "stalled", origin="chat:s1")
    assert runs.find_resumable("find mobile offers", "chat:s2") is None
    assert runs.find_resumable("find laptop offers", "chat:s1") is None


def test_a_run_started_without_an_origin_is_never_offered(runs):
    make_run(runs, "find mobile offers", "stalled", origin="")
    assert runs.find_resumable("find mobile offers", "") is None
    assert runs.find_resumable("find mobile offers", "chat:s1") is None


def test_the_newest_stopped_run_wins(runs):
    make_run(runs, "find mobile offers", "stalled")
    newer = make_run(runs, "find mobile offers", "max_steps")
    assert runs.find_resumable("find mobile offers", "chat:s1")["id"] == newer


# ---- through chat --------------------------------------------------------------------------------------------------------

class FakeRuns:
    def __init__(self, resumable=None):
        self.resumable, self.started, self.looked_up = resumable, [], []

    def find_resumable(self, goal, origin):
        self.looked_up.append((goal, origin))
        return self.resumable

    def start(self, goal, session_id=None, origin="", context=""):
        self.started.append((goal, session_id, origin))
        return {"id": f"new{len(self.started)}"}


def send(c, svc, fake, text):
    svc.chat.browser_runs = fake
    svc.chat.llm = lambda kind, prompt: '{"has_typo": false}'   # offline, the typo check asks first (PI-22)
    sid = c.post("/api/chat/sessions").json()["id"]
    r = c.post(f"/api/chat/sessions/{sid}/messages", json={"text": text, "client_id": "c1"})
    assert r.status_code == 200
    last = [json.loads(line) for line in r.text.splitlines() if line.strip()][-1]
    return sid, last["message"]


def test_a_new_goal_just_starts_a_run_and_records_where_it_came_from(tmp_path):
    c, svc = client(tmp_path)
    fake = FakeRuns()
    sid, msg = send(c, svc, fake, "/browse open example.com")
    assert fake.started == [("open example.com", None, f"chat:{sid}")]
    assert msg["meta"]["browser_run"] == "new1"


def test_the_same_goal_again_offers_the_stopped_run_instead_of_starting_a_third(tmp_path):
    c, svc = client(tmp_path)
    fake = FakeRuns(resumable={"id": "old1", "status": "stalled", "goal": "open example.com"})
    sid, msg = send(c, svc, fake, "/browse open example.com")
    assert fake.started == []
    assert msg["meta"]["browser_run"] == "old1"
    assert "already" in msg["content"].lower() and "/browse!" in msg["content"] and "stuck" in msg["content"].lower()


def test_browse_bang_always_starts_a_fresh_run(tmp_path):
    c, svc = client(tmp_path)
    fake = FakeRuns(resumable={"id": "old1", "status": "stalled", "goal": "open example.com"})
    sid, msg = send(c, svc, fake, "/browse! open example.com")
    assert fake.looked_up == [] and fake.started == [("open example.com", None, f"chat:{sid}")]
    assert msg["meta"]["browser_run"] == "new1"


def test_the_empty_goal_message_is_unchanged(tmp_path):
    c, svc = client(tmp_path)
    fake = FakeRuns()
    _, msg = send(c, svc, fake, "/browse")
    assert "Tell me what to do after /browse" in msg["content"] and fake.started == []


# ---- follow-up questions about the page a /browse run left open ---------------------------------------------------------------

class FakeMgr:
    def __init__(self, open_ids, text="Redmi A7 Pro 5G ₹14,999"):
        self.sessions, self.text = {i: object() for i in open_ids}, text

    async def read(self, sid):
        return {"url": "https://www.amazon.in/s?k=offers", "title": "Amazon.in", "text": self.text}


def with_session(runs, sid, origin="chat:s1", mgr=None):
    rid = make_run(runs, "open amazon", "done", origin=origin)
    runs._store.update(rid, session_id=sid)
    runs.mgr = mgr
    return rid


async def test_live_page_returns_what_the_open_session_shows(runs):
    with_session(runs, "sess-1", mgr=FakeMgr(["sess-1"]))
    page = await runs.live_page("chat:s1")
    assert page["title"] == "Amazon.in" and "14,999" in page["text"]


async def test_live_page_is_none_once_the_session_is_gone_or_for_another_chat(runs):
    with_session(runs, "sess-1", mgr=FakeMgr([]))
    assert await runs.live_page("chat:s1") is None
    runs.mgr = FakeMgr(["sess-1"])
    assert await runs.live_page("chat:s2") is None
    assert await runs.live_page("") is None


async def test_live_page_text_is_capped(runs):
    with_session(runs, "sess-1", mgr=FakeMgr(["sess-1"], text="x" * 50))
    assert len((await runs.live_page("chat:s1", max_chars=10))["text"]) == 10
