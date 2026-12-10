"""PW-01..PW-03 / W-*: one board for every long-running job - normalised rows, recent window, cancel routing, and a guard that a new job table is classified."""
import datetime
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from kai.config import Config
from kai.delegate import Delegate
from kai.errors import Conflict, NotFound
from kai.runs import RunStore
from kai.stockreview.service import StockReviews
from kai.store import Store
from kai.work import ACTIVE, WorkBoard, blog_rows, delegate_rows, download_rows, run_rows, stock_rows, task_rows

NOW = datetime.datetime(2026, 10, 7, 16, 0, 0, tzinfo=datetime.UTC)


def iso(seconds_ago: int) -> str:
    return (NOW - datetime.timedelta(seconds=seconds_ago)).isoformat()


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "w.db")


# ---- providers ---------------------------------------------------------------------------------------------------

def test_agent_runs_become_rows_with_a_status_map_and_a_link(st):
    rs = RunStore(st)
    a = rs.create("browser", "Buy a kettle on amazon", session_id="s1")
    b = rs.create("desktop", "Rename files", status="awaiting_review")
    c = rs.create("chat", "Look it up", status="error")
    rows = {r["id"]: r for r in run_rows(st)}
    assert rows[a]["status"] == "running" and rows[a]["kind"] == "browser" and rows[a]["link"] == "/browser" and rows[a]["cancel"] is True
    assert rows[a]["session"] == "s1" and rows[a]["title"].startswith("Buy a kettle")
    assert rows[b]["status"] == "waiting" and rows[c]["status"] == "failed" and rows[c]["cancel"] is False
    assert all(r["source"] == "runs" and r["key"] == f"runs:{r['id']}" for r in rows.values())


def test_a_run_started_from_chat_is_tied_to_that_chat_by_its_origin(st):
    rid = RunStore(st).create("browser", "Open a site", origin="chat:abc123")
    assert next(r for r in run_rows(st) if r["id"] == rid)["session"] == "abc123"


def test_stock_reviews_show_their_step_a_progress_fraction_and_the_chat_link(st):
    reviews = StockReviews(st, None)
    with st.conn:
        st.conn.execute("insert into stock_review(id,query,name,status,step,session,created_at,steps) values('r1','reliance','Reliance Industries Ltd','running',"
                        "'Reading the news','s9',?,?)", (iso(30), json.dumps([{"step": "Starting", "at": iso(30)}, {"step": "Reading the news", "at": iso(10)}])))
    r = next(x for x in stock_rows(reviews))
    assert r["title"] == "Stock review: Reliance Industries Ltd" and r["step"] == "Reading the news" and r["progress"] == pytest.approx(0.55)
    assert r["status"] == "running" and r["link"] == "/chat/s9" and r["session"] == "s9" and r["cancel"] is True
    assert [s["step"] for s in r["steps"]] == ["Starting", "Reading the news"]


def test_stock_status_words_map_to_the_board_vocabulary(st):
    reviews = StockReviews(st, None)
    with st.conn:
        for i, s in enumerate(("queued", "done", "failed", "cancelled", "interrupted")):
            st.conn.execute("insert into stock_review(id,query,status,created_at,finished_at) values(?,?,?,?,?)", (f"x{i}", "q", s, iso(100 - i), iso(5)))
    got = {r["id"]: r["status"] for r in stock_rows(reviews)}
    assert got == {"x0": "queued", "x1": "done", "x2": "failed", "x3": "cancelled", "x4": "failed"}


def test_delegate_jobs_become_rows(st):
    d = Delegate(Config(), st)
    with st.conn:
        st.conn.execute("insert into delegate_job(id,prompt,cwd,mode,status,created_at,started_at,budget_usd,cost_usd) values('j1','Refactor the auth module','C:/p','plan','running',?,?,1.0,0.12)",
                        (iso(60), iso(55)))
        st.conn.execute("insert into delegate_job(id,prompt,cwd,mode,status,created_at,finished_at) values('j2','Old job','C:/p','edit','budget_exceeded',?,?)", (iso(90), iso(20)))
    rows = {r["id"]: r for r in delegate_rows(d)}
    assert rows["j1"]["status"] == "running" and rows["j1"]["title"].startswith("Claude Code: Refactor") and rows["j1"]["cancel"] is True
    assert rows["j2"]["status"] == "failed"


def test_orchestrator_tasks_become_rows(st):
    with st.conn:
        for i, s in enumerate(("Queued", "Planning", "Running", "AwaitingApproval", "Done", "Failed")):
            st.conn.execute("insert into task(channel,sender,message,status,created_at,done_at) values('web','me',?,?,?,?)", (f"task {i}", s, iso(100), iso(3) if s in ("Done", "Failed") else None))
    got = [r["status"] for r in sorted(task_rows(st), key=lambda r: r["id"])]
    assert got == ["queued", "running", "running", "waiting", "done", "failed"]
    assert all(r["link"] == "/tasks" and r["kind"] == "task" for r in task_rows(st))


def test_model_downloads_show_real_progress():
    mgr = SimpleNamespace(list=lambda: [{"id": "d1", "model": "qwen3:4b", "provider": "ollama", "status": "running", "completed": 50, "total": 200, "message": "pulling layers"},
                                         {"id": "d2", "model": "x", "provider": "ollama", "status": "error", "completed": 0, "total": 0, "message": "no space"}])
    rows = {r["id"]: r for r in download_rows(mgr)}
    assert rows["d1"]["progress"] == pytest.approx(0.25) and rows["d1"]["step"] == "pulling layers" and rows["d1"]["title"] == "Download model qwen3:4b"
    assert rows["d2"]["status"] == "failed" and rows["d2"]["progress"] is None


# ---- board -------------------------------------------------------------------------------------------------------

def fake_provider(rows):
    return lambda: rows


def r(i, status, finished=None, session=None, started=None, source="s"):
    return {"source": source, "kind": "k", "id": i, "key": f"{source}:{i}", "title": f"t{i}", "status": status, "step": "", "progress": None,
            "started": started or iso(50), "updated": iso(1), "finished": finished, "session": session, "link": "/", "cancel": False, "steps": []}


def test_snapshot_keeps_active_rows_and_only_recent_finished_ones():
    b = WorkBoard(recent_seconds=90, clock=lambda: NOW)
    b.register("s", fake_provider([r("a", "running"), r("b", "done", finished=iso(30)), r("c", "failed", finished=iso(600)), r("d", "waiting"), r("e", "queued")]))
    ids = [x["id"] for x in b.snapshot()]
    assert set(ids) == {"a", "b", "d", "e"} and ids.index("b") > max(ids.index("a"), ids.index("d"), ids.index("e"))   # active rows first


def test_a_broken_provider_never_hides_the_others():
    b = WorkBoard(clock=lambda: NOW)
    b.register("bad", lambda: (_ for _ in ()).throw(RuntimeError("db locked")))
    b.register("ok", fake_provider([r("a", "running")]))
    assert [x["id"] for x in b.snapshot()] == ["a"]


def test_active_for_session():
    b = WorkBoard(clock=lambda: NOW)
    b.register("s", fake_provider([r("a", "running", session="chat1"), r("b", "done", finished=iso(5), session="chat2")]))
    assert b.active_for_session("chat1") and not b.active_for_session("chat2") and not b.active_for_session("nope")
    assert ACTIVE == ("queued", "running", "waiting")


async def test_cancel_goes_to_the_owning_service_and_refuses_finished_or_unknown_work():
    calls = []

    async def cancel(i):
        calls.append(i)
        return {"status": "cancelled"}
    b = WorkBoard(clock=lambda: NOW)
    b.register("s", fake_provider([{**r("a", "running", source="s"), "cancel": True}, {**r("z", "done", finished=iso(2), source="s"), "cancel": False}]), cancel=cancel)
    assert (await b.cancel("s", "a"))["status"] == "cancelled" and calls == ["a"]
    with pytest.raises(Conflict):
        await b.cancel("s", "z")
    with pytest.raises(NotFound):
        await b.cancel("s", "missing")
    with pytest.raises(NotFound):
        await b.cancel("nope", "a")


# ---- blog posts (PBW-13) -----------------------------------------------------------------------------------------------

def test_blog_posts_show_a_stage_checklist_cost_and_their_own_page(tmp_path):
    from kai.blog.service import BlogWriterService
    svc = BlogWriterService(Store(tmp_path / "b.db"), llm=None, workspace_root=tmp_path / "w")
    bid = svc.store.create_post(topic="Raft", slug="raft", session="s1")
    for stage in ("researching", "visuals"):
        svc.store.mark_stage_done(bid, stage)
    svc.store.update_post(bid, cost=0.42)
    svc.store.move(bid, "coding")
    svc.store.set_step(bid, "Writing code samples")
    [r] = blog_rows(svc)
    assert (r["source"], r["status"], r["step"], r["session"], r["link"], r["cancel"]) == ("blog", "running", "Writing code samples", "s1", f"/blog/{bid}", True)
    assert r["plan_status"]["Research"] == "done" and r["plan_status"]["Code samples"] == "running" and r["plan_status"]["Draft"] == "todo"
    assert r["cost"] == 0.42 and 0.0 < r["progress"] < 1.0


def test_a_stopped_blog_post_is_not_running_and_keeps_its_error(tmp_path):
    from kai.blog.service import BlogWriterService
    svc = BlogWriterService(Store(tmp_path / "b.db"), llm=None, workspace_root=tmp_path / "w")
    bid = svc.store.create_post(topic="Raft", slug="raft")
    svc.store.move(bid, "failed", error="boom")
    [r] = blog_rows(svc)
    assert r["status"] == "failed" and r["error"] == "boom" and r["cancel"] is False


def test_find_job_matches_an_exact_id_or_a_unique_long_prefix_only():
    b = WorkBoard(clock=lambda: NOW)
    b.register("blog", fake_provider([r("blog_7c9c4bec685b", "running", source="blog"), r("blog_7c9d00000000", "running", source="blog"), r("study_aa11bb22cc33", "running", source="study")]))
    assert b.find_job("blog_7c9c4bec685b")["id"] == "blog_7c9c4bec685b"
    assert b.find_job("BLOG:blog_7c9c4bec685b")["id"] == "blog_7c9c4bec685b"
    assert b.find_job("study_aa11bb")["id"] == "study_aa11bb22cc33"          # unique prefix
    assert b.find_job("blog_7c9") is None                                      # ambiguous
    assert b.find_job("blog") is None and b.find_job("a") is None and b.find_job("") is None


def test_the_board_cancels_a_blog_post_through_the_service(tmp_path):
    import dataclasses

    from kai.config import load_config
    from kai.services import get_services
    svc = get_services(dataclasses.replace(load_config(), home=tmp_path), Store(tmp_path / "k.db"))
    assert "blog" in svc.work.sources()
    called = []

    async def cancel(bid):
        called.append(bid)
        return {"status": "cancelled"}
    svc.blog.cancel = cancel
    bid = svc.blog.store.create_post(topic="Raft", slug="raft")
    svc.blog.store.move(bid, "researching")
    import asyncio
    asyncio.run(svc.work.cancel("blog", bid))
    assert called == [bid]


# ---- guard: a new job table must be classified ---------------------------------------------------------------------

TRACKED = {"agent_run", "delegate_job", "stock_review", "study_course", "task", "blog_post", "research_report", "build_job", "team_run"}          # shown on the work board
NOT_JOBS = {"auto_event", "goal_milestone", "goal", "idea", "routine", "watch", "pdf_job", "goal_proposal", "google_account", "observed",
            "pref_proposal", "review", "skill", "approval", "study_module", "study_lesson", "study_asset", "agent_steps", "orchestrator_barrier", "cortex_memory", "team_member"}                  # state, proposals, or flows that wait for a person (pdf_job, review)
SCHEDULED = {"routine_run"}                                                  # fired by the scheduler, short, listed on the Routines page


def test_every_table_with_a_status_is_classified_as_tracked_or_not_a_job():
    found = set()
    for f in Path("src/backend/kai").rglob("*.py"):
        for m in re.finditer(r"create table if not exists (\w+)\s*\((.*?)\);", f.read_text(encoding="utf8"), re.S | re.I):
            if re.search(r"\bstatus\b", m.group(2)):
                found.add(m.group(1))
    unknown = found - TRACKED - NOT_JOBS - SCHEDULED
    assert not unknown, (f"New table(s) with a status column: {sorted(unknown)}. If this is a background job, add a provider to `kai.work` and list it in TRACKED; "
                         "otherwise add it to NOT_JOBS.")
    assert TRACKED <= found


# ---- wiring: services, activity dock, API ------------------------------------------------------------------------------

def test_the_app_board_has_every_known_job_source(tmp_path):
    import dataclasses

    from kai.config import load_config
    from kai.services import get_services
    svc = get_services(dataclasses.replace(load_config(), home=tmp_path), Store(tmp_path / "k.db"))
    assert {"runs", "tasks", "stocks", "delegate"} <= set(svc.work.sources())
    assert "work" in svc.pump.sources                                   # pushed to the UI as the `work` event


def test_the_activity_dock_lists_a_running_stock_review_with_its_step_and_the_api_can_cancel_it(tmp_path):
    from tests.test_p40_backend import app
    c, svc = app(tmp_path)
    with svc.st.conn:
        svc.st.conn.execute("insert into stock_review(id,query,name,status,step,session,created_at,steps) values('r1','reliance','Reliance Industries Ltd','running','Reading the news','s9',?,?)",
                            (iso(20), json.dumps([{"step": "Starting", "at": iso(20)}])))
    a = c.get("/api/agent/activity").json()
    item = next(x for x in a["running"] if x["source"] == "stocks")
    assert a["status"] == "working" and item["step"] == "Reading the news" and item["progress"] == pytest.approx(0.55) and item["link"] == "/chat/s9" and item["cancel"] is True
    w = c.get("/api/work").json()["work"]
    assert any(x["key"] == "stocks:r1" for x in w) and c.get("/api/work/stocks/r1").json()["title"].startswith("Stock review")
    assert c.get("/api/work/stocks/nope").status_code == 404
    assert c.post("/api/work/nope/r1/cancel").status_code == 404


def test_a_finished_job_stays_visible_as_recent_for_a_short_while(tmp_path):
    from tests.test_p40_backend import app
    c, svc = app(tmp_path)
    with svc.st.conn:
        svc.st.conn.execute("insert into stock_review(id,query,name,status,step,created_at,finished_at) values('r2','tcs','TCS','done','Done',?,?)",
                            (iso(40), datetime.datetime.now(datetime.UTC).isoformat()))
    a = c.get("/api/agent/activity").json()
    assert any(x["source"] == "stocks" and x["status"] == "done" for x in a["recent"]) and not any(x["source"] == "stocks" for x in a["running"])


def test_stopped_runs_are_not_work_in_progress_and_a_day_old_wait_is_abandoned(st):
    rs = RunStore(st)
    a = rs.create("browser", "stopped run", status="stalled")
    b = rs.create("browser", "waiting for you", status="needs_user", reason="log in please")
    c = rs.create("browser", "waiting for you yesterday", status="needs_user")
    with st.conn:
        st.conn.execute("update agent_run set updated=? where id=?", (iso(60 * 60 * 30), c))
    rows = {r["id"]: r for r in run_rows(st, now=NOW)}
    assert rows[a]["status"] == "failed"
    assert rows[b]["status"] in ("waiting", "cancelled")   # waiting relative to the real clock, abandoned only after 24 h
    assert rows[c]["status"] == "cancelled" and rows[c]["step"] == "no answer for 24 hours" and rows[c]["cancel"] is False


def test_the_dock_does_not_list_a_chat_run_waiting_for_approval_twice(tmp_path):
    from tests.test_p40_backend import app
    c, svc = app(tmp_path)
    RunStore(svc.st).create("chat", "send the mail", status="awaiting_review")
    RunStore(svc.st).create("browser", "log in to the bank", status="needs_user", reason="needs your password")
    a = c.get("/api/agent/activity").json()
    titles = [n["title"] for n in a["needs_you"]]
    assert any("log in to the bank" in t for t in titles) and not any("send the mail" in t for t in titles)


# ---- history, remove, clear, resume (activity Tasks tab) -------------------------------------------------------------

def _board_with(rows, resume=None, store=None):
    b = WorkBoard(recent_seconds=90, clock=lambda: NOW, store=store)
    b.register("x", lambda: [dict(r) for r in rows], None, resume)
    return b


def _r(i, status, ago, **kw):
    return {"source": "x", "kind": "x", "id": i, "key": f"x:{i}", "title": f"job {i}", "status": status, "started": iso(ago), "updated": iso(ago),
            "finished": iso(ago) if status in ("done", "failed", "cancelled") else None, "cancel": False, **kw}


def test_history_lists_old_finished_jobs_that_the_recent_window_hides(st):
    b = _board_with([_r(1, "done", 5000), _r(2, "running", 10), _r(3, "failed", 9000)], store=st)
    assert [r["id"] for r in b.snapshot()] == [2]
    assert [r["id"] for r in b.history()] == [2, 1, 3]
    assert [r["id"] for r in b.history(status="failed")] == [3]
    assert [r["id"] for r in b.history(status="active")] == [2]


def test_remove_hides_a_finished_job_for_good_but_never_a_running_one(st):
    b = _board_with([_r(1, "done", 5000), _r(2, "running", 10)], store=st)
    b.dismiss("x", 1)
    assert [r["id"] for r in b.history()] == [2]
    assert [r["id"] for r in _board_with([_r(1, "done", 5000)], store=st).history()] == []     # survives a restart
    with pytest.raises(Conflict):
        b.dismiss("x", 2)
    with pytest.raises(NotFound):
        b.dismiss("x", 99)


def test_clear_finished_keeps_active_jobs(st):
    b = _board_with([_r(1, "done", 5000), _r(2, "failed", 6000), _r(3, "running", 10), _r(4, "waiting", 10)], store=st)
    assert b.clear_finished() == 2
    assert sorted(r["id"] for r in b.history()) == [3, 4]


@pytest.mark.asyncio
async def test_resume_goes_to_the_source_resumer_only_for_a_stopped_job():
    seen = []

    async def resumer(i):
        seen.append(i)
        return {}
    b = _board_with([_r(1, "failed", 100, resume=True), _r(2, "done", 100, resume=True), _r(3, "failed", 100)], resume=resumer)
    assert b.get("x", 1)["resume"] is True and b.get("x", 2)["resume"] is False
    await b.resume("x", 1)
    assert seen == ["1"]
    with pytest.raises(Conflict):
        await b.resume("x", 2)
    with pytest.raises(Conflict):
        await b.resume("x", 3)


@pytest.mark.asyncio
async def test_pause_goes_to_the_source_pauser_only_for_a_running_job():
    seen = []

    async def pauser(i):
        seen.append(i)
        return {}
    b = WorkBoard(clock=lambda: NOW)
    b.register("x", lambda: [_r(1, "running", 10, pause=True), _r(2, "failed", 10, pause=True), _r(3, "running", 10)], None, None, pauser)
    assert b.get("x", 1)["pause"] is True and b.get("x", 2)["pause"] is False and b.get("x", 3)["pause"] is False
    await b.pause("x", 1)
    assert seen == ["1"]
    with pytest.raises(Conflict):
        await b.pause("x", 2)
    with pytest.raises(Conflict):
        await b.pause("x", 3)


# ---- AG-3: closed run-status vocabulary ----------------------------------------------------------------------------

def test_run_status_map_covers_the_closed_set_and_unknown_is_failed(st):
    from kai.runs import RunStatus
    from kai.work import _RUN_STATUS
    assert {s.value for s in RunStatus} <= set(_RUN_STATUS)
    rs = RunStore(st)
    rid = rs.create("browser", "odd")
    with st.conn:   # a row written before the closed set existed
        st.conn.execute("update agent_run set status='weird_new_status' where id=?", (rid,))
    assert next(r for r in run_rows(st) if r["id"] == rid)["status"] == "failed"


def test_loop_interrupts_are_stored_as_stalled_with_the_detail_in_reason(st):
    rs = RunStore(st)
    rid = rs.create("browser", "loop")
    rs.update(rid, status="interrupted_oscillation")
    row = rs.get(rid)
    assert row["status"] == "stalled" and "oscillation" in row["reason"]
    rs.update(rid, status="failed")
    assert rs.get(rid)["status"] == "error"


_RUN_WRITERS = ("runs.py", "browser/runs.py", "desktop/runs.py", "planning.py", "roles.py", "_chat_answer.py", "_chat_agent.py")
_STATUS_LIT = re.compile(r"(?:(?<!\])\.a?update|\.a?create|_asave)\([^)]*?\bstatus=\"([a-z_]+)\"", re.S)


def test_every_status_literal_written_to_agent_run_is_known_to_the_work_board():
    """AG-3: a status no consumer knows showed as "waiting for you" for a day. Chat writes `error`, never `failed`."""
    from kai.work import _RUN_STATUS
    src = Path(__file__).resolve().parents[1] / "src" / "backend" / "kai"
    lits = {(f, m.group(1)) for f in _RUN_WRITERS for m in _STATUS_LIT.finditer((src / f).read_text(encoding="utf-8"))}
    assert lits, "scanner found no status writes"
    unknown = sorted((f, s) for f, s in lits if s not in _RUN_STATUS)
    assert not unknown, f"status literals outside runs.RunStatus: {unknown}"
    loop = (src / "agent_loop.py").read_text(encoding="utf-8")
    loop_lits = set(re.findall(r"LoopResult\(\"([a-z_]+)\"", loop))
    assert loop_lits and loop_lits <= set(_RUN_STATUS), loop_lits - set(_RUN_STATUS)
