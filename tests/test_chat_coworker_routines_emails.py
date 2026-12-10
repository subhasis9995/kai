import json

import pytest

from kai.store import Store


@pytest.fixture
def test_setup(tmp_path):
    st = Store(tmp_path / "test.db")
    st.create_chat_session("sess1")
    return st


class DummyHands:
    def __init__(self, reg):
        self.registry = reg
        self.executor = self

    async def execute(self, tool, args, ctx=None):
        t = self.registry.get(tool)
        val = t.handler(**args)
        from types import SimpleNamespace
        return SimpleNamespace(status="ok", value=SimpleNamespace(data=val), reason="")


async def dummy_llm(role, prompt):
    if role == "route":
        return json.dumps({"intent": "chat"})
    if "routine_parse" in prompt or "routine" in prompt.lower():
        return json.dumps({
            "name": "Daily Tech Joke",
            "trigger": {"type": "daily", "at": "08:00"},
            "steps": [
                {"tool": "get_joke", "args": {"topic": "tech"}, "save_as": "joke"},
                {"tool": "screen_card", "args": {"title": "Tech Joke", "body": "{{ joke.joke }}"}}
            ],
            "summary": "Display a joke every morning at 8am."
        })
    return "Hello!"
