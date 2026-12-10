"""A run given an open session must act on THAT session. `default_session()` is "most recently used", and the Browser page's
screenshot polling keeps touching whichever session it shows, so an action without a session id read the wrong page."""
import pytest

from kai.agent_loop import Act, Final
from kai.browser.agent import EscalatingModel

A, B = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"


class Says:
    def __init__(self, out):
        self.out = out

    async def next(self, goal, history, tools):
        return self.out


async def ask(out, history):
    return await EscalatingModel(Says(out), None).next("g", history, [])


@pytest.mark.asyncio
async def test_an_action_without_a_session_goes_to_the_opened_one():
    out = await ask(Act("browser_read", {"text": "heading"}), [f"RESULT Opened session {A}: Example (https://example.com/)"])
    assert out.args == {"text": "heading", "session_id": A}


@pytest.mark.asyncio
async def test_the_latest_opened_session_wins():
    h = [f"RESULT Opened session {A}: a", f"RESULT Opened session {B}: b"]
    assert (await ask(Act("browser_snapshot", {}), h)).args["session_id"] == B


@pytest.mark.asyncio
async def test_an_explicit_session_is_kept():
    out = await ask(Act("browser_read", {"session_id": B}), [f"RESULT Opened session {A}: a"])
    assert out.args["session_id"] == B


@pytest.mark.asyncio
async def test_tools_without_a_page_and_final_answers_are_untouched():
    h = [f"RESULT Opened session {A}: a"]
    assert (await ask(Act("resolve_site", {"name": "x"}), h)).args == {"name": "x"}
    assert (await ask(Act("request_user", {"reason": "x"}), h)).args == {"reason": "x"}
    assert isinstance(await ask(Final("done"), h), Final)


@pytest.mark.asyncio
async def test_no_opened_session_leaves_the_action_alone():
    assert (await ask(Act("browser_read", {}), [])).args == {}
