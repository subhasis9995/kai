"""PBW-07 / BW-5: Tests for blog_write tool and slash command."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from kai.blog.service import BlogWriterService
from kai.blog.tools import on_blog_finished, register_blog_tools, run_blog_command
from kai.store import Store
from kai.tools_registry import ToolRegistry


class DummyLLM:
    async def ask(self, kind, prompt, *, tier=None, ref="", feature="", cache=False, fallback=None):
        return SimpleNamespace(text='{"summary": "Test"}', tier="local", in_tokens=1, out_tokens=1)


@pytest.fixture
def service(tmp_path):
    st = Store(tmp_path / "bt.db")
    return BlogWriterService(st, llm=DummyLLM(), workspace_root=tmp_path / "workspace")


@pytest.mark.asyncio
async def test_run_blog_command_empty(service):
    reply, meta = await run_blog_command(service, "")
    assert "Usage: /blog" in reply
    assert meta == {}


@pytest.mark.asyncio
async def test_run_blog_command_starts_job(service):
    reply, meta = await run_blog_command(service, "Kafka rebalancing protocols", session="s1")
    assert "Started technical blog on" in reply
    assert "blog" in meta.get("work", {}).get("source", "")
    assert meta.get("blog_post")


@pytest.mark.asyncio
async def test_register_blog_tools(service):
    reg = ToolRegistry()
    names = register_blog_tools(reg, service)
    assert "blog_write" in names
    tool = reg.get("blog_write")
    assert tool is not None
    assert tool.risk == tool.risk.WRITE_LOCAL

    # Execute tool
    res = await tool.handler("Raft consensus in Go", stack="Go", blog_type="architecture")
    assert "Started writing technical blog" in res and "/blog/blog_" in res


@pytest.mark.asyncio
async def test_on_blog_finished_posts_to_chat():
    chat = MagicMock()
    chat._final = AsyncMock()
    chat.st.a.set_session_unread = AsyncMock()
    bus = MagicMock()
    chat.event_bus = bus

    row = {
        "id": "blog_123",
        "topic": "Kafka rebalancing",
        "slug": "kafka-rebalancing",
        "title": "Deep Dive: Kafka Cooperative Rebalance",
        "status": "ready",
        "session": "sess_42",
        "final_markdown": "# Deep Dive: Kafka Cooperative Rebalance\n\nFull article content here.",
    }

    await on_blog_finished(chat, row)

    chat._final.assert_called_once()
    args, kwargs = chat._final.call_args
    assert args[0] == "sess_42"
    assert "Full article content here." in args[2]
    assert kwargs["meta"]["blog_post"] == "blog_123"
    chat.st.a.set_session_unread.assert_called_once_with("sess_42", True)
    assert bus.publish.call_count == 2


@pytest.mark.parametrize("text", ["resume", "Resume it", "retry", "try again", "please continue the blog", "retry the post!", "resume the blog post"])
def test_resume_words_are_recognised(text):
    from kai.blog.tools import is_resume_request

    assert is_resume_request(text)


@pytest.mark.parametrize("text", ["resume writing my CV for the interview next week", "what is retry backoff", "hello", "continue the story about a dragon in detail please"])
def test_other_messages_are_not_resume_requests(text):
    from kai.blog.tools import is_resume_request

    assert not is_resume_request(text)


@pytest.mark.asyncio
async def test_followup_targets_only_the_latest_stopped_post_of_this_chat(service):
    from kai.blog.tools import stopped_post_for

    a = service.store.create_post(topic="A", slug="a", session="s1")
    service.store.move(a, "failed", error="boom")
    other = service.store.create_post(topic="B", slug="b", session="s2")
    service.store.move(other, "failed", error="x")
    assert stopped_post_for(service, "s1")["id"] == a
    assert stopped_post_for(service, "nobody") is None
    done = service.store.create_post(topic="C", slug="c", session="s1")
    service.store.move(done, "ready")                 # the newest post of the chat finished: nothing to resume
    assert stopped_post_for(service, "s1") is None


@pytest.mark.asyncio
async def test_resume_reply_names_the_job_and_where_to_watch_it(service):
    from kai.blog.tools import resume_reply

    bid = service.store.create_post(topic="Raft", slug="raft", session="s1")
    service.store.move(bid, "failed", error="boom")
    reply, meta = await resume_reply(service, bid)
    assert bid in reply and "Raft" in reply and meta["work"] == {"source": "blog", "id": bid}
    await service.wait_post(bid)


@pytest.mark.parametrize("text", ["make it shorter", "Shorten the post", "rewrite the introduction", "add a section on benchmarks to the blog", "redo the code samples", "make the article more beginner friendly", "expand the conclusion"])
def test_revision_requests_are_recognised(text):
    from kai.blog.tools import is_revise_request

    assert is_revise_request(text)


@pytest.mark.parametrize("text", ["add a todo for the post", "make it rain", "hello", "write a technical blog on Kafka", "what is the post office", "remind me to shorten it tomorrow", "resume"])
def test_other_messages_are_not_revision_requests(text):
    from kai.blog.tools import is_revise_request

    assert not is_revise_request(text)


@pytest.mark.asyncio
async def test_revise_target_is_the_newest_recent_ready_post_of_this_chat(service):
    from kai.blog.tools import revise_target

    a = service.store.create_post(topic="A", slug="a", session="s1")
    service.store.move(a, "ready")
    assert revise_target(service, "s1")["id"] == a
    assert revise_target(service, "s2") is None
    service.st.conn.execute("update blog_post set updated_at='2020-01-01T00:00:00+00:00' where id=?", (a,))     # long ago: the user has moved on
    assert revise_target(service, "s1") is None
    b = service.store.create_post(topic="B", slug="b", session="s1")
    service.store.move(b, "failed", error="x")
    assert revise_target(service, "s1") is None                                    # newest post is not ready


@pytest.mark.asyncio
async def test_a_tool_call_inside_a_chat_uses_that_chat_and_announces_the_card(service):
    from kai.blog.tools import current_session

    started = []
    service.on_start = lambda row: started.append(row["session"])
    reg = ToolRegistry()
    register_blog_tools(reg, service)
    current_session.set("chat_1")
    try:
        res = await reg.get("blog_write").handler("Raft consensus")
    finally:
        current_session.set(None)
    bid = res.split("job id: ")[1].split(")")[0]
    assert service.store.get_post(bid)["session"] == "chat_1" and started == ["chat_1"]
    await service.wait_post(bid)


@pytest.mark.asyncio
async def test_a_tool_call_outside_any_chat_invents_no_chat(service):
    made = []
    service.make_session = lambda title: made.append(title) or "new"
    reg = ToolRegistry()
    register_blog_tools(reg, service)
    res = await reg.get("blog_write").handler("Raft consensus")
    bid = res.split("job id: ")[1].split(")")[0]
    assert service.store.get_post(bid)["session"] == "" and not made
    await service.wait_post(bid)


@pytest.mark.asyncio
async def test_on_blog_started_puts_the_progress_card_in_the_chat():
    from kai.blog.tools import on_blog_started

    chat = MagicMock()
    chat._final = AsyncMock()
    await on_blog_started(chat, {"id": "blog_1", "topic": "Raft", "session": "s1"})
    args, kwargs = chat._final.call_args
    assert args[0] == "s1" and "blog_1" in args[2] and kwargs["meta"]["work"] == {"source": "blog", "id": "blog_1"}
    chat._final.reset_mock()
    await on_blog_started(chat, {"id": "blog_2", "topic": "x", "session": ""})
    chat._final.assert_not_called()


def test_the_app_builds_the_blog_writer_with_its_tools_and_web_reader(tmp_path):
    import dataclasses

    from kai.config import load_config
    from kai.services import get_services

    svc = get_services(dataclasses.replace(load_config(), home=tmp_path), Store(tmp_path / "k.db"))
    assert svc.blog is not None, "the blog writer failed to build (see the 'technical blog writer unavailable' warning)"
    assert svc.blog.web_fetch is not None and svc.blog.web_search is not None
    assert svc.hands.registry.get("blog_write") is not None
    assert svc.notes is not None
