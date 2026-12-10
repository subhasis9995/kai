"""A plain follow-up that tells the browser to act ("search iphone") while this chat's last run left a page open continues in that
same session instead of being answered as a read-only question about the page text."""
import json

import pytest
from tests.test_chat_multiturn_context import DummyHands, FakeBrowserRuns

from kai.chat import ChatEngine
from kai.chat_cards import CardCommands
from kai.memory_cortex import MemoryCortex
from kai.store import Store
from kai.tools_registry import ToolRegistry


class OpenPageRuns(FakeBrowserRuns):
    def __init__(self, st, status="done"):
        super().__init__(st)
        self.status = status

    def live_page(self, origin, max_chars=6000):
        return {"url": "https://www.amazon.in/", "title": "Amazon", "text": "gift cards luggage", "session_id": "sess-1", "status": self.status}


def make(tmp_path, status="done"):
    st = Store(tmp_path / "t.db")
    st.create_session(sid="s1")
    br = OpenPageRuns(st, status)

    async def llm(kind, prompt):
        if kind == "route":
            return json.dumps({"intent": "chat"})
        return "It shows gift cards and luggage."

    async def search(query, n=5):
        return []

    e = ChatEngine(st, llm, search=search, session="s1")
    e.cortex = MemoryCortex(st)
    e.browser_runs = br
    e.card_commands = CardCommands(DummyHands(ToolRegistry()))
    return e, br


@pytest.mark.asyncio
async def test_an_instruction_continues_in_the_open_session(tmp_path):
    e, br = make(tmp_path)
    res = await e.handle("search iphone", "s1")
    assert [(r["goal"], r["session_id"]) for r in br.started] == [("search iphone", "sess-1")]
    assert res[0]["meta"]["browser_run"]


@pytest.mark.asyncio
async def test_a_question_about_the_page_is_still_answered_from_the_page(tmp_path):
    e, br = make(tmp_path)
    res = await e.handle("what do you see on this page?", "s1")
    assert br.started == [] and "gift cards" in res[0]["content"]


@pytest.mark.asyncio
async def test_no_second_run_while_the_first_still_waits_for_approval(tmp_path):
    e, br = make(tmp_path, status="awaiting_review")
    await e.handle("search iphone", "s1")
    assert br.started == []
