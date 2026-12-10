"""Local vs Claude tokens per job, shown everywhere (user ask): ledger by ref, gateway log fields, work rows, research API, chat meta of job messages, task refs."""
import logging

import httpx
import pytest
from fastapi import FastAPI
from tests.test_research_service import FakeGateway, fetch, search
from tests.test_research_tools import FakeChat

from kai.errors import install_handlers
from kai.research import tools as T
from kai.research.api import make_research_api
from kai.research.service import ResearchService
from kai.store import Store
from kai.usage import Ledger, job_meta
from kai.work import WorkBoard, task_rows


@pytest.fixture
def led(tmp_path):
    st = Store(tmp_path / "t.db")
    return st, Ledger(st)


def test_by_ref_splits_local_and_claude_in_out_calls_and_cost(led):
    _, L = led
    L.record("local", "m", "research_notes", 100, 20, ref="r1", feature="deep_research")
    L.record("local", "m", "research_notes", 50, 10, ref="r1", feature="deep_research")
    L.record("claude", "c", "research_plan", 1000, 300, external=True, cost_usd=0.02, ref="r1", feature="deep_research")
    L.record("claude", "c", "other", 5, 5, external=True, ref="r2")
    u = L.by_ref(["r1", "r2", "none", ""])
    assert u["r1"]["local"] == {"in": 150, "out": 30, "total": 180, "calls": 2, "cost_usd": 0.0}
    assert u["r1"]["claude"]["total"] == 1300 and u["r1"]["claude"]["calls"] == 1 and u["r1"]["claude"]["cost_usd"] == 0.02
    assert (u["r1"]["local_tokens"], u["r1"]["ext_tokens"]) == (180, 1300) and u["r2"]["ext_tokens"] == 10
    assert u["none"]["local_tokens"] == 0 and u["none"]["claude"]["calls"] == 0 and "" not in u


def test_work_rows_carry_tokens_from_the_ledger_and_tasks_use_a_task_ref(led):
    st, L = led
    L.record("claude", "c", "plan", 10, 5, external=True, ref="task_7", feature="task")
    L.record("local", "m", "x", 3, 3, ref="blog_1")
    rows = [{"source": "blog", "kind": "blog", "id": "blog_1", "key": "blog:blog_1", "title": "t", "status": "running"},
            {"source": "tasks", "kind": "task", "id": 7, "ref": "task_7", "key": "tasks:7", "title": "t", "status": "running"},
            {"source": "x", "kind": "x", "id": "nothing", "key": "x:nothing", "title": "t", "status": "running"}]
    b = WorkBoard(ledger=L)
    b.register("blog", lambda: [dict(r) for r in rows])
    got = {r["id"]: r["tokens"] for r in b.history()}
    assert got["blog_1"]["local_tokens"] == 6 and got["blog_1"]["ext_tokens"] == 0
    assert got[7]["ext_tokens"] == 15 and got["nothing"]["local_tokens"] == 0 and got["nothing"]["claude"]["calls"] == 0


def test_a_task_row_names_the_ref_its_model_calls_are_filed_under(led):
    st, _ = led
    with st.conn:
        st.conn.execute("insert into task(channel,sender,message,status,created_at) values('c','s','m','Done','2026-10-10T10:00:00+00:00')")
    assert task_rows(st)[0]["ref"].startswith("task_")


async def test_the_gateway_logs_tokens_in_out_tier_feature_and_ref(tmp_path, caplog):
    from kai.audit import Audit
    from kai.gateway_llm import GatewayLLM
    from kai.usage import Budgets

    st = Store(tmp_path / "g.db")
    ledger, audit = Ledger(st), Audit(st)

    class Role:
        mc = None

        async def __call__(self, kind, prompt):
            return "hello there"
    gw = GatewayLLM(Role(), lambda k, p: "claude says hi", audit, ledger, Budgets(st, ledger))
    with caplog.at_level(logging.INFO):
        await gw.ask("research_notes", "a prompt", tier="local", ref="rsch_1", feature="deep_research")
    rec = next(r for r in caplog.records if "llm call" in r.getMessage())
    blob = f"{rec.getMessage()} {getattr(rec, 'fields', '')} {rec.__dict__}"
    for needle in ("deep_research", "rsch_1", "tokens_in", "tokens_out"):
        assert needle in blob, needle
    u = ledger.by_ref(["rsch_1"])["rsch_1"]
    assert u["local"]["calls"] == 1 and u["local"]["total"] > 0


async def test_research_api_reports_tokens_per_report_and_in_the_list(tmp_path):
    st = Store(tmp_path / "a.db")
    L = Ledger(st)
    svc = ResearchService(st, llm=FakeGateway(), search_fn=search, fetch_fn=fetch)
    svc.ledger = L
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_research_api(svc))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        rid = (await c.post("/api/research", json={"topic": "research EV batteries", "depth": "quick"})).json()["id"]
        await svc.wait(rid)
        L.record("claude", "c", "research_plan", 700, 100, external=True, ref=rid, feature="deep_research")
        L.record("local", "m", "research_notes", 300, 50, ref=rid, feature="deep_research")
        one = (await c.get(f"/api/research/{rid}")).json()["tokens"]
        assert one["claude"]["total"] == 800 and one["local"]["total"] == 350
        listed = (await c.get("/api/research")).json()["reports"][0]["tokens"]
        assert (listed["local_tokens"], listed["ext_tokens"]) == (350, 800)


async def test_messages_a_job_posts_carry_its_tokens_for_the_bubble(tmp_path):
    st = Store(tmp_path / "m.db")
    L = Ledger(st)
    L.record("claude", "c", "research_plan", 700, 100, external=True, ref="rsch_9")
    L.record("local", "m", "research_notes", 300, 50, ref="rsch_9")
    m = await job_meta(L, "rsch_9")
    assert (m["local_tokens"], m["ext_tokens"]) == (350, 800) and m["tokens"]["claude"]["in"] == 700
    assert await job_meta(None, "rsch_9") == {} and await job_meta(L, "") == {}
    chat = FakeChat()
    chat.ledger = L
    await T.on_research_started(chat, {"session": "s1", "id": "rsch_9", "depth": "quick", "topic": "X", "status": "planning"})
    assert chat.sent[0][2]["ext_tokens"] == 800 and chat.sent[0][2]["local_tokens"] == 350
