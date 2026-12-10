import json

import pytest

from kai.chat import ChatEngine, parse_task_query
from kai.store import Store


@pytest.mark.parametrize(
    "text,expect",
    [
        ("status of #3", {"kind": "status", "ids": [3]}),
        ("what's the status of task 4?", {"kind": "status", "ids": [4]}),
        ("task 4 status", {"kind": "status", "ids": [4]}),
        ("list my tasks", {"kind": "list"}),
        ("what tasks are running?", {"kind": "list"}),
        ("show me all tasks", {"kind": "list"}),
        ("why did #2 fail?", {"kind": "qa", "ids": [2]}),
        ("show result of #3", {"kind": "result", "ids": [3]}),
        ("latest task status", {"kind": "status", "ids": [], "latest": True}),
        ("is it done yet?", {"kind": "status", "ids": [], "latest": True}),
    ],
)
def test_parse_task_query(text, expect):
    got = parse_task_query(text)
    assert got is not None
    for k, v in expect.items():
        assert got[k] == v, (text, got)


@pytest.mark.parametrize("text", ["tell me a joke", "please refactor #3 module", "hello", "build task manager app", "what is python?"])
def test_parse_task_query_ignores_normal_text(text):
    assert parse_task_query(text) is None


class LLM:
    def __init__(self):
        self.calls = []

    def __call__(self, kind, prompt):
        self.calls.append((kind, prompt))
        return json.dumps({"intent": "chat"}) if kind == "route" else "LLM-ANSWER"

    def stream(self, kind, prompt):
        self.calls.append((kind, prompt))
        yield "LLM-"
        yield "ANSWER"


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "k.db")
    llm = LLM()
    return st, llm, ChatEngine(st, llm, lambda q: [])


def run_states(st, tid, *states):
    for s in states:
        st.transition(tid, s)


def last(st, sid):
    return st.get_chat(sid)[-1]


def test_status_by_id_is_deterministic_no_llm(env):
    st, llm, e = env
    sid = st.create_session()
    t = st.create_task("web", "me", "build thing")
    run_states(st, t, "Planning", "Running")
    st.set_plan(t, [{"step": "a", "weight": "heavy"}, {"step": "b", "weight": "heavy"}])
    st.checkpoint(t, 0, "out")
    e.handle(f"status of #{t}", sid)
    m = last(st, sid)
    assert m["kind"] == "task" and m["task_id"] == t
    assert "Running" in m["content"] and "1/2" in m["content"]
    assert llm.calls == []


def test_status_done_includes_result_and_failed_includes_reason(env):
    st, _, e = env
    sid = st.create_session()
    a, b = st.create_task("web", "me", "a"), st.create_task("web", "me", "b")
    run_states(st, a, "Planning", "Running", "Review", "Done")
    st.set_result(a, "ALL GOOD")
    run_states(st, b, "Planning", "Failed")
    st.set_result(b, "planner exploded")
    e.handle(f"status #{a}", sid)
    assert "ALL GOOD" in last(st, sid)["content"]
    e.handle(f"status #{b}", sid)
    assert "planner exploded" in last(st, sid)["content"]


def test_unknown_task_id(env):
    st, _, e = env
    sid = st.create_session()
    e.handle("status of #99", sid)
    assert "not found" in last(st, sid)["content"].lower()


def test_list_tasks(env):
    st, llm, e = env
    sid = st.create_session()
    a = st.create_task("web", "me", "first job")
    b = st.create_task("cli", "me", "second job")
    run_states(st, b, "Planning", "Running")
    e.handle("list my tasks", sid)
    m = last(st, sid)
    assert m["kind"] == "tasklist" and f"#{a}" in m["content"] and f"#{b}" in m["content"]
    assert "Running" in m["content"] and llm.calls == []


def test_list_empty(env):
    st, _, e = env
    sid = st.create_session()
    e.handle("list tasks", sid)
    assert "no tasks" in last(st, sid)["content"].lower()


def test_implied_last_task_in_session(env):
    st, _, e = env
    sid = st.create_session()
    e.handle("/task build x", sid)
    e.start(last(st, sid)["id"])
    e.handle("is it done yet?", sid)
    assert last(st, sid)["task_id"] == 1


def test_latest_without_any_task(env):
    st, _, e = env
    sid = st.create_session()
    e.handle("is it done yet?", sid)
    assert "no task" in last(st, sid)["content"].lower()


def test_result_not_finished_yet(env):
    st, _, e = env
    sid = st.create_session()
    t = st.create_task("web", "me", "x")
    e.handle(f"show result of #{t}", sid)
    assert "not finished" in last(st, sid)["content"].lower()


def test_qa_uses_task_context_and_streams(env):
    st, llm, e = env
    sid = st.create_session()
    t = st.create_task("web", "me", "build the widget")
    run_states(st, t, "Planning", "Failed")
    st.set_result(t, "review failed: contrast")
    st.add_trace(t, "reviewer", observation="FIX: contrast too low")
    ev = list(e.stream(f"why did #{t} fail?", sid))
    kind, prompt = [c for c in llm.calls if c[0] == "task_qa"][0]
    assert "build the widget" in prompt and "contrast too low" in prompt and "review failed" in prompt
    assert "delta" in [x["type"] for x in ev] and ev[-1]["message"]["content"] == "LLM-ANSWER"


def test_task_bound_session_answers_from_that_task(env):
    st, llm, e = env
    t = st.create_task("web", "me", "special job")
    sid = st.task_session(t)
    e.handle("what is happening?", sid)
    assert [c[0] for c in llm.calls] == ["task_qa"] and "special job" in llm.calls[0][1]


def test_task_bound_session_still_supports_search_command(env):
    st, _, e = env
    t = st.create_task("web", "me", "x")
    sid = st.task_session(t)
    e.handle("/search foo", sid)
    assert last(st, sid)["role"] == "assistant"



def test_notice_added_once_when_task_finishes(env):
    st, _, e = env
    sid = st.create_session()
    e.handle("/task build x", sid)
    e.start(last(st, sid)["id"])
    assert e.sync_notices(sid) == []
    run_states(st, 1, "Planning", "Running", "Review", "Done")
    st.set_result(1, "shipped it")
    new = e.sync_notices(sid)
    assert len(new) == 1 and "shipped it" in new[0]["content"] and "finished" in new[0]["content"].lower()
    assert e.sync_notices(sid) == []


def test_notice_for_failed_task(env):
    st, _, e = env
    sid = st.create_session()
    e.handle("/task x", sid)
    e.start(last(st, sid)["id"])
    run_states(st, 1, "Planning", "Failed")
    st.set_result(1, "boom")
    assert "failed" in e.sync_notices(sid)[0]["content"].lower()


def test_no_notice_in_task_bound_session(env):
    st, _, e = env
    t = st.create_task("web", "me", "x")
    sid = st.task_session(t)
    run_states(st, t, "Planning", "Failed")
    assert e.sync_notices(sid) == []


def test_task_query_with_named_job_id_and_is_it_running(env):
    st, _, e = env
    sid = st.create_session()

    class FakeWork:
        def __init__(self):
            self._data = [
                {
                    "source": "blog",
                    "id": "blog_7c9c4bec685b",
                    "key": "blog:blog_7c9c4bec685b",
                    "title": "Technical blog: Jev",
                    "status": "running",
                    "step": "researching",
                    "session": sid,
                }
            ]

        def _rows(self):
            return self._data

        def find_job(self, qid):
            for r in self._data:
                if r["id"] == qid or r["key"] == qid:
                    return r
            return None

    e.work = FakeWork()
    e.handle("job id: blog_7c9c4bec685b - status?", sid)
    assert "Job **Technical blog: Jev**" in last(st, sid)["content"]
    assert "running" in last(st, sid)["content"]

    # "is it running?" reports active job
    e.handle("is it running?", sid)
    assert "Currently running: **Technical blog: Jev**" in last(st, sid)["content"]

    # When no jobs running
    e.work._data = []
    e.handle("is it running?", sid)
    assert "No background jobs or tasks are currently running." in last(st, sid)["content"]


def test_job_id_in_a_message_is_a_real_job_id_never_a_time_or_a_url():
    from kai._chat_tasks import job_id_in

    sources = ["blog", "study", "stocks"]
    assert job_id_in("job id: blog_7c9c4bec685b - status?", sources) == "blog_7c9c4bec685b"
    assert job_id_in("how is study_aa11bb22cc33 going", sources) == "study_aa11bb22cc33"
    assert job_id_in("status of stocks:42", sources) == "stocks:42"
    assert job_id_in("job 7c9c4bec685b", sources) == "7c9c4bec685b"
    for text in ("meeting at 10:30, any update?", "see http://x.y status", "is it running?", "what is the status of my task 12", "job 12", "ratio 3:2"):
        assert job_id_in(text, sources) is None, text


def test_resume_in_a_chat_whose_blog_post_stopped_resumes_that_post(env, tmp_path):
    from types import SimpleNamespace

    from kai.blog.service import BlogWriterService

    st, _, e = env

    class GW:
        async def ask(self, kind, prompt, *, tier=None, ref="", feature="", cache=False, fallback=None):
            return SimpleNamespace(text="not json", tier="local", in_tokens=1, out_tokens=1)

    sid = st.create_session()
    e.blog = BlogWriterService(st, llm=GW(), workspace_root=tmp_path / "w")
    bid = e.blog.store.create_post(topic="Raft consensus", slug="raft", session=sid)
    e.blog.store.move(bid, "failed", error="boom")
    e.handle("resume", sid)
    reply = last(st, sid)
    assert bid in reply["content"] and "Resuming" in reply["content"]
    assert e.blog.store.get_post(bid)["status"] != "failed" or e.blog.store.get_post(bid)["error"] != "boom"


def test_a_change_request_after_delivery_revises_the_post(env, tmp_path):
    from types import SimpleNamespace

    from kai.blog.service import BlogWriterService

    st, _, e = env

    class GW:
        async def ask(self, kind, prompt, *, tier=None, ref="", feature="", cache=False, fallback=None):
            return SimpleNamespace(text="# Short\n\n" + "A tight rewrite of the article. " * 3, tier="claude", in_tokens=1, out_tokens=1)

    sid = st.create_session()
    e.blog = BlogWriterService(st, llm=GW(), workspace_root=tmp_path / "w")
    bid = e.blog.store.create_post(topic="Raft consensus", slug="raft", session=sid)
    e.blog.store.update_post(bid, final_markdown="# Raft\n\nlong text")
    e.blog.store.move(bid, "ready")
    e.handle("make it shorter", sid)
    reply = last(st, sid)
    assert bid in reply["content"] and "Applying your change" in reply["content"]
    assert e.blog.store.get_post(bid)["status"] in ("editing", "ready")        # the change runs in the background
    other = st.create_session()
    e.handle("make it shorter", other)                    # a chat without a fresh post of its own is untouched
    assert "Applying your change" not in last(st, other)["content"]


def test_a_plain_blog_request_runs_in_the_same_chat_with_its_progress_card_and_no_second_chat(env, tmp_path):
    from types import SimpleNamespace

    from kai.blog.service import BlogWriterService

    st, _, e = env

    class GW:
        async def ask(self, kind, prompt, *, tier=None, ref="", feature="", cache=False, fallback=None):
            return SimpleNamespace(text="{}", tier="local", in_tokens=1, out_tokens=1)

    sid = st.create_session()
    e.blog = BlogWriterService(st, llm=GW(), workspace_root=tmp_path / "w", make_session=st.create_session)
    before = len(st.list_sessions()) if hasattr(st, "list_sessions") else None
    e.handle("write a blog on jev", sid)
    reply = last(st, sid)
    posts = e.blog.list()
    assert len(posts) == 1 and posts[0]["session"] == sid                      # the job belongs to this chat
    assert reply["meta"]["work"] == {"source": "blog", "id": posts[0]["id"]}   # so the chat shows the stage checklist
    if before is not None:
        assert len(st.list_sessions()) == before                               # and no second chat was created
