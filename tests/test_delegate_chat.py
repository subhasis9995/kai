"""PX-13/PX-12 hookup: chat suggests (or, if the user opted in, starts) a Claude Code job for heavy requests; the job card
is attached to the chat through `meta.delegate_job`."""
import httpx
from fastapi import FastAPI
from tests.test_delegate import FakeRun, env, ev, make  # noqa: F401

from kai.chat import ChatEngine
from kai.delegate import make_delegate_api
from kai.delegate_router import Router
from kai.errors import install_handlers
from kai.store import Store

HEAVY = "Refactor the auth module across the whole repo and update all the tests"


def engine(tmp_path, settings=None, delegate=None):
    st = Store(tmp_path / "c.db")
    for k, v in (settings or {}).items():
        st.set_setting(k, v)
    chat = ChatEngine(st, llm=None, search=None)

    async def fake_dispatch(text, sid, history):
        yield await chat._final(sid, "text", "normal answer")
    chat._dispatch = fake_dispatch
    chat.delegate_router = Router(st, ask=None)
    chat.delegate = delegate
    return chat, st


async def test_heavy_request_gets_the_normal_answer_plus_a_suggestion_card(tmp_path):
    chat, st = engine(tmp_path)
    msgs = await chat.handle(HEAVY, "s1")
    assert [m["content"] for m in msgs][0] == "normal answer"
    sug = msgs[-1]
    assert "Claude Code" in sug["content"] and sug["meta"]["delegate_suggestion"]["prompt"] == HEAVY
    assert sug["meta"]["delegate_suggestion"]["category"] == "code" and sug["meta"]["delegate_suggestion"]["est_usd"] > 0


async def test_ordinary_requests_get_no_suggestion(tmp_path):
    chat, _ = engine(tmp_path)
    msgs = await chat.handle("what is the capital of France please tell me", "s1")
    assert len(msgs) == 1 and not (msgs[0].get("meta") or {}).get("delegate_suggestion")


async def test_auto_delegate_starts_a_plan_job_in_the_first_root_and_links_the_card(env, tmp_path):  # noqa: F811
    st, root, bus, ledger = env
    d = make(env, run=FakeRun())
    chat = ChatEngine(st, llm=None, search=None)

    async def fake_dispatch(text, sid, history):
        yield await chat._final(sid, "text", "normal answer")
    chat._dispatch = fake_dispatch
    st.set_setting("delegate.auto.code", True)
    chat.delegate_router, chat.delegate = Router(st), d
    msgs = await chat.handle(HEAVY, "s1")
    job_id = msgs[-1]["meta"]["delegate_job"]
    await d.wait(job_id)
    assert (await d.status(job_id))["mode"] == "plan" and (await d.status(job_id))["cwd"] == str(root.resolve())


async def test_auto_without_any_allowed_folder_falls_back_to_a_suggestion(tmp_path):
    chat, st = engine(tmp_path, settings={"delegate.auto.code": True})

    class NoRoots:
        def roots(self):
            return []
    chat.delegate = NoRoots()
    msgs = await chat.handle(HEAVY, "s1")
    assert msgs[-1]["meta"].get("delegate_suggestion") and "delegate_job" not in msgs[-1]["meta"]


async def test_start_endpoint_submits_and_posts_the_job_card_into_the_chat(env):  # noqa: F811
    st, root, bus, ledger = env
    d = make(env, run=FakeRun())
    sid = st.create_session("c1") if hasattr(st, "create_session") else "c1"
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_delegate_api(d))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post("/api/delegate/jobs", json={"prompt": "audit it", "cwd": str(root), "session": sid})
        assert r.status_code == 200 and r.json()["status"] in ("queued", "running", "done")
        job_id = r.json()["id"]
        bad = await c.post("/api/delegate/jobs", json={"prompt": "x", "cwd": str(root.parent)})
        assert bad.status_code in (400, 403)
    await d.wait(job_id)
    msgs = await st.a.get_chat(sid)
    assert any((m.get("meta") or {}).get("delegate_job") == job_id for m in msgs)
