import json

import pytest

from kai.chat import ChatEngine
from kai.store import Store


class StreamLLM:
    def __init__(self, pieces=("Hel", "lo ", "world"), route="chat", boom_after=None):
        self.pieces, self.route, self.boom_after, self.calls = pieces, route, boom_after, []

    def __call__(self, kind, prompt):
        self.calls.append((kind, prompt))
        if kind == "route":
            return json.dumps({"intent": self.route})
        return "".join(self.pieces)

    def stream(self, kind, prompt):
        self.calls.append((kind, prompt))
        for i, p in enumerate(self.pieces):
            if self.boom_after is not None and i == self.boom_after:
                raise RuntimeError("ollama died")
            yield p


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "k.db")


def mk(st, llm=None, search=None):
    return ChatEngine(st, llm or StreamLLM(),
                      search or (lambda q: [{"title": "T", "url": "http://x.org", "snippet": "s"}]))


def types(events):
    return [e["type"] for e in events]


def test_event_order_plain_chat(st):
    sid = st.create_session()
    ev = list(mk(st).stream("hi", sid, client_id="c1"))
    assert types(ev) == ["user", "delta", "delta", "delta", "final"]
    assert ev[0]["message"]["content"] == "hi" and ev[-1]["message"]["content"] == "Hello world"
    assert [m["role"] for m in st.get_chat(sid)] == ["user", "assistant"]


def test_llm_without_stream_yields_single_delta(st):
    sid = st.create_session()
    llm = lambda k, p: '{"intent":"chat"}' if k == "route" else "whole reply"  # noqa: E731
    ev = list(mk(st, llm).stream("hi", sid))
    assert types(ev) == ["user", "delta", "final"] and ev[-1]["message"]["content"] == "whole reply"


def test_same_client_id_replays_without_recomputing(st):
    sid, llm = st.create_session(), StreamLLM()
    e = mk(st, llm)
    first = list(e.stream("hi", sid, client_id="dup"))
    n_calls = len(llm.calls)
    second = list(e.stream("hi", sid, client_id="dup"))
    assert len(llm.calls) == n_calls  # no new LLM work
    assert types(second) == ["user", "final"]
    assert second[-1]["message"]["id"] == first[-1]["message"]["id"]
    assert len(st.get_chat(sid)) == 2  # no duplicate rows


def test_stop_midstream_saves_partial(st):
    sid = st.create_session()
    gen = mk(st).stream("hi", sid, client_id="c")
    next(gen)  # user
    next(gen)  # first delta "Hel"
    gen.close()  # client pressed Stop / disconnected
    last = st.get_chat(sid)[-1]
    assert last["role"] == "assistant" and last["content"].startswith("Hel") and "stopped" in last["content"].lower()


def test_llm_error_midstream_is_reported_and_saved(st):
    sid = st.create_session()
    ev = list(mk(st, StreamLLM(boom_after=1)).stream("hi", sid))
    assert ev[-1]["type"] == "final" and "ollama died" in ev[-1]["message"]["content"]
    assert "ollama died" in st.get_chat(sid)[-1]["content"]


def test_search_streams_answer_then_final_has_sources(st):
    sid = st.create_session()
    ev = list(mk(st, StreamLLM(pieces=("Py", "thon 3.14"))).stream("/search python", sid))
    assert "delta" in types(ev)
    final = ev[-1]["message"]
    assert final["kind"] == "search" and "Python 3.14" in final["content"] and "http" not in final["content"]
    assert final["meta"]["sources"][0]["host"] == "x.org"


def test_task_command_final_is_task_card(st):
    sid = st.create_session()
    e = mk(st)
    ev = list(e.stream("/task build a thing", sid))
    assert ev[-1]["message"]["kind"] == "ask_location"
    assert e.start(ev[-1]["message"]["id"]) == 1
    assert st.get_chat_message(ev[-1]["message"]["id"])["kind"] == "task"
    assert st.get_task(1)["channel"] == "web"


def test_empty_text_yields_nothing(st):
    assert list(mk(st).stream("   ", st.create_session())) == []


def test_auto_task_proposal_then_confirm(st):
    sid = st.create_session()
    e = mk(st, StreamLLM(route="task"))
    ev = list(e.stream("please add dark mode", sid))
    assert ev[-1]["message"]["kind"] == "proposal"
    assert st.conn.execute("select count(*) from task").fetchone()[0] == 0
    assert e.confirm(ev[-1]["message"]["id"]) == 1


def test_history_is_per_session(st):
    a, b = st.create_session(), st.create_session()
    llm = StreamLLM()
    e = mk(st, llm)
    e.handle("secret in A", a)
    e.handle("hello from B", b)
    prompt_b = [p for k, p in llm.calls if k == "chat"][-1]
    assert "secret in A" not in prompt_b


def test_handle_returns_final_messages(st):
    out = mk(st).handle("hi", st.create_session())
    assert out[-1]["content"] == "Hello world"
