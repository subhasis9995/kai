import json

import pytest

from kai import caveman
from kai.chat import ChatEngine
from kai.identity import Identity
from kai.store import Store


class LLM:
    def __init__(self, route="chat", chat_reply="hello!", answer="the answer"):
        self.route, self.chat_reply, self.answer, self.calls = route, chat_reply, answer, []

    def __call__(self, kind, prompt):
        self.calls.append((kind, prompt))
        if kind == "route":
            return self.route if self.route.startswith("{") else json.dumps({"intent": self.route})
        return {"chat": self.chat_reply, "answer": self.answer}[kind]


RESULTS = [{"title": "Python 3.14", "url": "http://py.org", "snippet": "released"}]


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "k.db")


def engine(st, llm=None, search=None):
    return ChatEngine(st, llm or LLM(), search or (lambda q: RESULTS))


def texts(st):
    return [(m["role"], m["kind"], m["content"]) for m in st.get_chat("default")]


def test_plain_chat(st):
    e = engine(st)
    e.handle("hi there")
    assert texts(st) == [("user", "text", "hi there"), ("assistant", "text", "hello!")]


def test_terse_identity_switch_compresses_the_assistant_reply(st, monkeypatch):
    """P45-07: the 'terse replies' identity switch caveman-compresses the assistant's OWN reply text (deterministic,
    unlike tone=concise which is just a soft hint the model may ignore), but never the user's own words echoed back
    (a /task proposal)."""
    monkeypatch.setattr(caveman, "ENABLED", True)
    e = engine(st, LLM(chat_reply="It is important that you just really carefully consider the actual facts."))
    Identity(st).update({"terse": True})
    e.handle("hi there")
    reply = texts(st)[-1][2]
    assert "it is important that you just really carefully" not in reply.lower()
    assert "consider" in reply and "facts" in reply  # meaning kept, only filler dropped

    e.handle("/task build a todo app with important, careful features")
    kind, body = texts(st)[-1][1], texts(st)[-1][2]
    assert kind == "ask_location" and body == "build a todo app with important, careful features"  # untouched


def test_history_passed_to_llm(st):
    llm = LLM()
    e = engine(st, llm)
    e.handle("my name is Sam")
    e.handle("what is my name?")
    chat_prompt = [p for k, p in llm.calls if k == "chat"][-1]
    assert "my name is Sam" in chat_prompt


def test_task_command_asks_where_to_store_then_creates(st):
    e = engine(st)
    e.handle("/task build a todo app")
    assert st.conn.execute("select count(*) from task").fetchone()[0] == 0  # nothing queued before the answer
    ask = st.get_chat("default")[-1]
    assert ask["kind"] == "ask_location" and ask["content"] == "build a todo app"
    e.start(ask["id"], "C:/elsewhere")
    assert st.task_workspace(1).as_posix() == "C:/elsewhere"
    t = st.conn.execute("select channel,sender,message,status from task").fetchone()
    assert (t["channel"], t["message"], t["status"]) == ("web", "build a todo app", "Queued")
    last = st.get_chat("default")[-1]
    assert last["kind"] == "task" and last["task_id"] == 1


def test_task_command_empty_rejected(st):
    engine(st).handle("/task   ")
    assert st.conn.execute("select count(*) from task").fetchone()[0] == 0
    assert "describe" in st.get_chat("default")[-1]["content"].lower()


def test_search_command_lists_sources(st):
    llm = LLM(answer="Python 3.14 is out.")
    engine(st, llm).handle("/search python release")
    last = st.get_chat("default")[-1]
    assert last["kind"] == "search"
    assert "Python 3.14 is out." in last["content"] and "http" not in last["content"]   # ADR-013: sources live in meta
    assert last["meta"]["sources"][0]["url"].startswith("http://py.org")
    assert "released" in [p for k, p in llm.calls if k == "answer"][0]


def test_search_no_results_degrades(st):
    engine(st, search=lambda q: []).handle("/search zzz")
    last = st.get_chat("default")[-1]
    assert "no results" in last["content"].lower()


def test_auto_search_intent(st):
    engine(st, LLM(route="search")).handle("who won the match yesterday")
    assert st.get_chat("default")[-1]["kind"] == "search"


def test_auto_task_needs_confirmation(st):
    engine(st, LLM(route="task")).handle("please add dark mode to my app")
    assert st.conn.execute("select count(*) from task").fetchone()[0] == 0
    last = st.get_chat("default")[-1]
    assert last["kind"] == "proposal" and "dark mode" in last["content"]


def test_confirm_proposal_creates_task_once(st):
    e = engine(st, LLM(route="task"))
    e.handle("please add dark mode")
    pid = st.get_chat("default")[-1]["id"]
    tid = e.confirm(pid)
    assert st.get_task(tid)["message"] == "please add dark mode"
    assert e.confirm(pid) == tid  # idempotent
    assert st.conn.execute("select count(*) from task").fetchone()[0] == 1
    assert [m["kind"] for m in st.get_chat("default")][-1] == "task"


def test_bad_router_output_falls_back_to_chat(st):
    engine(st, LLM(route="not json at all")).handle("hmm")
    assert st.get_chat("default")[-1]["kind"] == "text"


def test_unknown_intent_falls_back_to_chat(st):
    engine(st, LLM(route='{"intent": "launch missiles"}')).handle("hmm")
    assert st.get_chat("default")[-1]["kind"] == "text"


def test_llm_failure_is_reported_not_raised(st):
    def boom(kind, prompt):
        raise RuntimeError("ollama down")
    ChatEngine(st, boom, lambda q: []).handle("hi")
    assert "ollama down" in st.get_chat("default")[-1]["content"]


def test_history_persists_across_engines(tmp_path):
    a = Store(tmp_path / "k.db")
    engine(a).handle("remember me")
    b = Store(tmp_path / "k.db")
    assert [m["content"] for m in b.get_chat("default")][0] == "remember me"


def test_empty_message_ignored(st):
    engine(st).handle("   ")
    assert st.get_chat("default") == []


def test_empty_search_answer_falls_back_to_snippets(st):
    engine(st, LLM(answer="  ")).handle("/search python")
    last = st.get_chat("default")[-1]
    assert "released" in last["content"] and last["meta"]["sources"][0]["host"] == "py.org"
