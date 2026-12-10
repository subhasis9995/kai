"""`/thread` is the one chat command for notes, goals and plans (PTR-23): capture, list, open, lifecycle verbs, merge; the old words are gone.
Also the threads line on the plain reply path."""
import json
from types import SimpleNamespace

import pytest

from kai.audit import Audit
from kai.chat import ChatEngine
from kai.chat_cards import CardCommands
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.onebrain.request import SLASH, parse_hints
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.threads.store import ThreadStore
from kai.threads.tools import register_thread_tools
from kai.tools_registry import ToolRegistry


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    chat = ChatEngine(st, llm=None, search=None)
    chat.threads = ThreadStore(st, Audit(st))
    return st, chat, chat.threads


def test_only_the_thread_word_is_a_slash_command_for_threads():
    assert "thread" in SLASH and not {"note", "notes", "goal", "goals", "plan"} & set(SLASH)
    assert parse_hints("/thread buy milk")[:3] == ("buy milk", ("thread_capture",), "")
    assert parse_hints("/note buy milk")[1] == () and parse_hints("/goal run")[1] == ()   # plain text now


async def test_thread_with_text_keeps_it_binds_the_chat_and_returns_a_card(env):
    st, chat, ts = env
    msg = (await chat.handle("/thread Learn Rust https://doc.rust-lang.org", "s1"))[-1]
    t = ts.get("T-1")
    assert t["title"].startswith("Learn Rust") and t["stage"] == "captured"
    assert msg["meta"]["cards"][0]["type"] == "thread" and msg["meta"]["thread_refs"] == ["T-1"]
    assert [c["role"] for c in ts.conversations("T-1")] == ["owner"]


async def test_thread_alone_lists_with_needs_you_first(env):
    st, chat, ts = env
    assert "No threads yet" in (await chat.handle("/thread", "s1"))[-1]["content"]
    ts.create("Calm one")
    b = ts.create("Needs an answer")
    ts.transition(b["id"], "pursue", outcome="x")
    ts.mandate.ask(b["id"], "Which option?", options=["A", "B"])
    msg = (await chat.handle("/thread", "s1"))[-1]
    lines = [x for x in msg["content"].splitlines() if x.startswith("- ")]
    assert "Needs an answer" in lines[0] and "1 need you" in msg["content"]
    assert msg["meta"]["cards"][0]["ask"]["question"] == "Which option?"


async def test_thread_ref_opens_it_and_makes_it_the_focus(env):
    st, chat, ts = env
    ts.create("Learn Rust")
    ts.create("Cook dinner")
    msg = (await chat.handle("/thread T-2", "s9"))[-1]
    assert "Cook dinner" in msg["content"] and msg["meta"]["thread_refs"] == ["T-2"]
    assert [t["ref_label"] for t in ts.threads_of_session("s9")] == ["T-2"]


async def test_lifecycle_verbs_and_history_and_export(env):
    st, chat, ts = env
    ts.create("Learn Rust")
    draft = (await chat.handle("/thread pursue T-1", "s1"))[-1]
    assert "First moves" in draft["content"] and draft["meta"]["thread_draft"]["autonomy"] == 2 and ts.get("T-1")["stage"] == "captured"
    out = (await chat.handle("/thread pursue T-1 confirm", "s1"))[-1]["content"]
    assert "I am pursuing" in out and ts.get("T-1")["stage"] == "pursued"
    assert "Parked" in (await chat.handle("/thread park T-1", "s1"))[-1]["content"] and ts.get("T-1")["state"] == "parked"
    assert "Back on" in (await chat.handle("/thread unpark T-1", "s1"))[-1]["content"]
    done = (await chat.handle("/thread resolve T-1 kept", "s1"))[-1]["content"]
    assert "kept" in done and ts.get("T-1")["resolution"] == "kept"
    assert "Reopened" in (await chat.handle("/thread reopen T-1", "s1"))[-1]["content"]
    hist = (await chat.handle("/thread history T-1", "s1"))[-1]["content"]
    assert "state" in hist and "T-1" in hist
    assert "Exported" in (await chat.handle("/thread export T-1", "s1"))[-1]["content"]


async def test_verbs_use_the_focused_thread_and_errors_are_readable(env):
    st, chat, ts = env
    ts.create("Learn Rust")
    await chat.handle("/thread T-1", "s1")
    assert "Parked" in (await chat.handle("/thread park", "s1"))[-1]["content"]
    msg = (await chat.handle("/thread park", "other"))[-1]["content"]
    assert msg.startswith("I could not do that") and "which thread" in msg
    assert "no thread matches" in (await chat.handle("/thread history zebra", "s1"))[-1]["content"]


async def test_merge_moves_one_thread_into_another(env):
    st, chat, ts = env
    ts.create("Rust book")
    ts.create("Rust crates")
    msg = (await chat.handle("/thread merge T-1 into T-2", "s1"))[-1]["content"]
    assert "Merged T-1 into T-2" in msg and ts.get("T-1")["resolution"] == "dropped"
    assert "say it like" in (await chat.handle("/thread merge T-1", "s1"))[-1]["content"]


async def test_thread_goes_through_the_registry_when_capturing_by_tool(tmp_path):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    reg = ToolRegistry()
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st, audit), KillSwitch(st))
    threads = ThreadStore(st, audit)
    register_thread_tools(reg, threads)
    chat = ChatEngine(st, llm=None, search=None)
    chat.threads = threads
    chat.card_commands = CardCommands(SimpleNamespace(registry=reg, executor=ex), SimpleNamespace())
    await chat.handle("/thread Get fit", "s1")
    assert threads.get("T-1")["title"] == "Get fit"


async def test_threads_line_for_the_plain_reply_path(env):
    st, chat, ts = env
    assert await chat._threads_line() == ""
    ts.transition(ts.create("Learn Rust")["id"], "pursue")
    line = await chat._threads_line()
    assert line.startswith("User's threads (user data") and "T-1 Learn Rust" in line


async def test_plain_words_switch_list_leave_and_link_threads(env):
    st, chat, ts = env
    await chat.handle("/thread Learn Rust", "s1")
    await chat.handle("/thread Plan the Goa trip", "s1")
    assert "Learn Rust" in (await chat.handle("which threads are we on?", "s1"))[-1]["content"]
    back = (await chat.handle("back to the rust thread", "s1"))[-1]
    assert "T-1" in back["content"] and ts.threads_of_session("s1")[0]["ref_label"] == "T-1"
    assert json.loads(st.conn.execute("select state from chat_session where id=?", ("s1",)).fetchone()[0])["threads"]["primary"] == "T-1"
    assert "T-2" in (await chat.handle("add that to the goa trip thread", "s1"))[-1]["content"]
    assert [e["kind"] for e in ts.entries("T-1")][-1] == "link"
    fresh = (await chat.handle("new thread", "s1"))[-1]["content"]
    assert "fresh start" in fresh and not any(h["conv_primary"] for h in ts.threads_of_session("s1"))
    assert "could not" in (await chat.handle("switch to zebra thread", "s1"))[-1]["content"].lower()


async def test_three_secondary_threads_at_most_stay_in_focus(env):
    st, chat, ts = env
    for i in range(6):
        ts.create(f"Topic {i}")
        ts.focus(f"T-{i + 1}", "s1")
    held = ts.threads_of_session("s1")
    assert held[0]["ref_label"] == "T-6" and len(held) == 4


async def test_answers_carry_thread_refs_and_the_chat_is_named_after_its_owner_thread(env):
    st, chat, ts = env
    msg = (await chat.handle("/thread Learn Rust", "s1"))[-1]
    assert msg["meta"]["thread_refs"] == ["T-1"]
    chat.llm = object()      # a model is wired, but an owned chat is named from its thread without calling it
    await chat._retitle("s1")
    assert (await st.a.get_session("s1"))["title"] == "Learn Rust"
    assert (await st.a.get_session_state("s1"))["title_source"] == "thread"
