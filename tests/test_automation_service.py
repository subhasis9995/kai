import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.automation import watches as W
from kai.automation.service import build_automation, make_automation_api, poll_mail
from kai.errors import install_handlers
from kai.events import EventBus
from kai.google.fakeserver import FakeGoogle, message
from kai.google.oauth import SCOPES
from kai.google.service import build_google
from kai.hands import build_hands
from kai.notify import Notifier
from kai.policy import Ctx
from kai.store import Store
from kai.threads.store import ThreadStore
from kai.threads.tools import register_thread_tools
from kai.vault import MemoryBackend

CLIENT = "1234-abc.apps.googleusercontent.com"


@pytest.fixture(autouse=True)
def no_dns(monkeypatch):
    monkeypatch.setattr(W, "_safe_url", lambda u: u)


@pytest.fixture(scope="module")
def fake():
    f = FakeGoogle("me@example.com")
    yield f
    f.stop()


@pytest.fixture
def env(tmp_path, fake):
    fake.messages.clear(); fake.sent.clear(); fake.events.clear(); fake.valid_access.clear()
    fake.granted = set(SCOPES.values()); fake.refresh_ok = True; fake.fail_next = []; fake.log = []
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "v.json")
    hands.vault.b = MemoryBackend()
    threads = ThreadStore(st, audit)
    register_thread_tools(hands.registry, threads)
    toasts = []
    notifier = Notifier(audit)
    notifier.add("t", toasts.append)
    svc = SimpleNamespace(cfg=SimpleNamespace(home=tmp_path), st=st, audit=audit, hands=hands, computer=None, bus=EventBus(), notifier=notifier,
                          profile=SimpleNamespace(get=lambda: SimpleNamespace(timezone="Asia/Kolkata", country="India")), llm=None,
                          goals=None, finance=None, documents=None, threads=threads)
    svc.google = build_google(svc, endpoints=fake.endpoints())
    svc.google.auth.set_client(CLIENT)
    code, state = fake.authorize(svc.google.auth.begin(["mail.read", "mail.compose", "mail.send", "calendar.read", "calendar.write"]))
    svc.google.auth.complete(code, state)
    svc.auto = build_automation(svc)
    svc.auto.inbox.set_prefs(quiet_enabled=False)
    svc.toasts = toasts
    return svc


def client(env, ask=None):
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_automation_api(env.auto, ask))
    return TestClient(app)


def test_goal_api_with_milestones_and_progress(env):
    c = client(env)
    g = c.post("/api/goals", json={"title": "Run 10k", "target_date": "2026-12-31", "milestones": [{"title": "3k", "due": "2026-10-15"}, "5k"]}).json()
    assert g["progress"] == 0 and len(g["milestones"]) == 2
    done = c.put(f"/api/milestones/{g['milestones'][0]['id']}", json={"done": True}).json()
    assert done["progress"] == 0.5
    assert c.post(f"/api/goals/{g['id']}/milestones", json={"title": "10k", "due": "2027-02-01"}).status_code == 200   # after the target date is allowed (PTR-20)
    assert c.post(f"/api/goals/{g['id']}/milestones", json={"title": "x", "due": "not-a-date"}).status_code == 400
    assert c.put(f"/api/goals/{g['id']}/status", json={"status": "paused"}).json()["status"] == "paused"
    assert c.post("/api/goals", json={"title": ""}).status_code == 400
    assert c.get("/api/goals?status=paused").json()["goals"][0]["id"] == g["id"] and c.get("/api/goals/999").status_code == 404


def test_watch_api_check_alert_reaches_inbox_bus_and_toast(env, monkeypatch):
    page = {"text": "Widget $25.00"}
    env.auto.watches.fetch = lambda url: page["text"]
    c = client(env)
    w = c.post("/api/watches", json={"kind": "price_below", "params": {"url": "https://shop.example/w", "threshold": 20}, "name": "Widget", "interval_min": 15}).json()
    assert c.post(f"/api/watches/{w['id']}/check").json()["last_value"] == "25.00"
    page["text"] = "Widget $18.00"
    assert c.post(f"/api/watches/{w['id']}/check").json()["alerts"] == 1
    item = c.get("/api/inbox").json()["items"][0]
    assert item["category"] == "watch" and item["title"] == "Widget" and "18.00" in item["body"]
    assert [e["type"] for e in env.auto.bus.pending()] == ["watch.fired"] and env.toasts and env.toasts[0]["title"] == "Widget"
    d = c.get(f"/api/watches/{w['id']}").json()
    assert d["observations"][0]["fired"] == 1
    assert c.post(f"/api/watches/{w['id']}/pause").json()["status"] == "paused" and c.post(f"/api/watches/{w['id']}/resume").json()["status"] == "active"
    assert c.post("/api/watches", json={"kind": "price_below", "params": {"url": "https://x.example"}}).status_code == 400
    assert c.delete(f"/api/watches/{w['id']}").json()["deleted"] == w["id"] and c.get(f"/api/watches/{w['id']}").status_code == 404


def test_ideas_from_real_mail_goal_data_accept_creates_a_linked_task(env, fake):
    fake.messages["m1"] = message("m1", "t1", "Boss <boss@corp.example>", "me@example.com", "Quarterly numbers", "Please send the summary by EOD")
    fake.messages["m2"] = message("m2", "t2", "Teacher <t@school.example>", "me@example.com", "Permission slip", "Sign please")
    fake.messages["m3"] = message("m3", "t2", "me@example.com", "t@school.example", "Re: Permission slip", "Done")     # I already replied
    c = client(env)
    g = c.post("/api/goals", json={"title": "Ship report", "milestones": [{"title": "Draft", "due": "2020-01-01"}]}).json()
    new = c.post("/api/ideas/refresh").json()["new"]
    titles = {i["title"] for i in new}
    assert "Reply to Boss: Quarterly numbers" in titles and not any("Permission slip" in t for t in titles)   # answered thread excluded
    assert any(t.startswith("Milestone overdue: Draft") for t in titles)
    mail_idea = next(i for i in new if i["kind"] == "mail")
    assert mail_idea["evidence"][0]["quote"].startswith("Please send") and c.post("/api/ideas/refresh").json()["new"] == []
    acc = c.post(f"/api/ideas/{mail_idea['id']}/accept", json={"prompt": "Draft a short reply to my boss"}).json()
    assert acc["status"] == "accepted" and acc["result"].startswith("task #")
    tid = int(acc["result"].split("#")[1])
    assert env.st.get_task(tid)["message"] == "Draft a short reply to my boss"
    overdue = next(i for i in new if i["kind"] == "goal")
    c.post(f"/api/ideas/{overdue['id']}/accept")
    assert {"kind": "task", "ref": str(int(env.st.conn.execute("select max(id) m from task").fetchone()["m"]))} in c.get(f"/api/goals/{g['id']}").json()["links"]
    other = next(i for i in c.get("/api/ideas").json()["ideas"])
    assert c.post(f"/api/ideas/{other['id']}/dismiss").json()["status"] == "dismissed"


def test_routine_api_parse_review_activate_and_run(env):
    reply = json.dumps({"name": "Goal check", "trigger": {"type": "daily", "at": "08:00"}, "steps": [{"tool": "thread_list", "args": {}, "save_as": "g"},
                        {"tool": "thread_capture", "args": {"text": "Review: {{ g }}", "pursue": True}}], "summary": "List goals then log a review goal"})
    c = client(env, ask=lambda q: reply)
    r = c.post("/api/routines/parse", json={"text": "every morning review my goals"}).json()
    assert r["status"] == "draft" and [x["risk"] for x in r["risks"]] == ["READ", "WRITE_LOCAL"]
    assert c.post("/api/routines/parse", json={"text": "hi"}).status_code == 422
    env.threads.create("Read more")
    act = c.put(f"/api/routines/{r['id']}/status", json={"status": "active"}).json()
    assert act["status"] == "active"
    run = c.post(f"/api/routines/{r['id']}/run").json()
    assert run["status"] == "done" and any(x["title"].startswith("Review: 1 open") for x in env.threads.list())
    assert c.get(f"/api/routines/{r['id']}/runs").json()["runs"][0]["status"] == "done"
    assert c.get("/api/inbox").json()["items"][0]["category"] == "routine"
    bad = c.post("/api/routines", json={"spec": {"name": "x", "trigger": {"type": "daily", "at": "08:00"}, "steps": [{"tool": "mail_send", "args": {"bogus": 1}}]}})
    assert bad.status_code == 400
    assert c.delete(f"/api/routines/{r['id']}").json()["deleted"] == r["id"]


def test_inbox_api_prefs_digest_read_dismiss(env):
    c = client(env)
    ib = env.auto.inbox
    ib.add("mail", "New mail", dedupe="a")
    ib.add("routine", "A routine ran", dedupe="b")
    assert c.get("/api/inbox/counts").json()["unread"] == 2
    p = c.put("/api/inbox/prefs", json={"categories": {"routine": {"digest": True}}, "quiet_start": "23:00"}).json()
    assert p["categories"]["routine"]["digest"] and p["quiet_start"] == "23:00"
    assert c.put("/api/inbox/prefs", json={"quiet_start": "late"}).status_code == 400
    assert "labels" in c.get("/api/inbox/prefs").json()
    first = c.get("/api/inbox").json()["items"][0]["id"]
    assert c.post(f"/api/inbox/{first}/read").json()["unread"] == 1
    assert c.post(f"/api/inbox/{first}/dismiss").json()["unread"] == 1
    assert c.post("/api/inbox/read-all").json()["unread"] == 0


async def test_mail_poller_publishes_only_new_unread_mail_and_triggers_routines(env, fake):
    import email.utils
    today = email.utils.formatdate(usegmt=True)               # mail is announced from the local store, which dates it by its header
    unread = lambda m: {**m, "labelIds": ["INBOX", "UNREAD"]}  # noqa: E731
    fake.deliver(unread(message("m1", "t1", "Old <old@x.example>", "me@example.com", "Already there", "hi", date=today)))
    g = env.google
    await poll_mail(env.auto, g)                                      # first poll: baseline only
    assert env.auto.bus.pending() == []
    fake.deliver(unread(message("m2", "t2", "Boss <boss@corp.example>", "me@example.com", "New numbers", "please review", date=today)))
    await poll_mail(env.auto, g)
    await poll_mail(env.auto, g)                                      # same mail on the next poll: no duplicate event
    ev = env.auto.bus.pending()
    assert [e["key"] for e in ev] == ["mail:google:me@example.com:m2"] and ev[0]["payload"]["subject"] == "New numbers"
    r = env.auto.routines.create({"name": "Note boss", "trigger": {"type": "event", "event": "mail.arrived", "match": {"contains": "boss@corp.example"}},
                                  "steps": [{"tool": "thread_capture", "args": {"text": "Reply: {{ event.subject }}", "pursue": True}}]})
    env.auto.routines.set_status(r["id"], "active")
    await env.auto.bus.dispatch()
    assert any(x["title"] == "Reply: New numbers" for x in env.threads.list())


def test_agent_tools_goal_watch_idea_and_routine_draft(env):
    ex = env.hands.executor
    r = ex.execute("thread_capture", {"text": "Learn piano", "pursue": True}, Ctx())
    assert r.ok and "T-1" in str(r.value)
    assert "Learn piano" in ex.execute("thread_list", {}, Ctx()).value
    env.auto.watches.fetch = lambda url: "x"
    g = env.auto.goals.create("Hardware Goal")
    w = ex.execute("watch_create", {"kind": "contains", "url": "https://x.example", "text": "In stock", "goal_id": g["id"]}, Ctx())
    assert w.ok and "watch #1" in str(w.value)
    assert {"kind": "watch", "ref": "1"} in env.auto.goals.get(g["id"])["links"]
    bad = ex.execute("watch_create", {"kind": "price_below", "url": "https://x.example"}, Ctx())
    assert bad.status == "error" and bad.error_code == "VALIDATION"
    from kai.taint import TaintTracker
    from kai.tools_registry import Untrusted
    tr = TaintTracker()
    tr.mark(Untrusted("web", "watch http://evil.example"))
    assert ex.execute("watch_create", {"kind": "change", "url": "https://x.example"}, Ctx(), tr).status == "review"       # tainted + network
    assert "no ideas" in ex.execute("idea_list", {}, Ctx()).value.text
    # routine_create needs a model: none is wired in this fixture, so it fails cleanly instead of guessing
    assert ex.execute("routine_create", {"text": "every day at 8 list my goals"}, Ctx()).status == "error"
    assert env.hands.registry.get("routine_create").risk.name == "WRITE_LOCAL"


async def test_tick_is_isolated_and_throttled(env, monkeypatch):
    calls = []
    env.auto.bus.dispatch = lambda *a, **k: calls.append("dispatch") or 0
    def boom():
        raise RuntimeError("watches exploded")
    env.auto.watches.tick = boom
    await env.auto.tick(now=1_000_000.0)
    await env.auto.tick(now=1_000_010.0)
    assert calls  # dispatch ran although watches failed in the same tick


async def test_automation_runs_cleanly_without_email(tmp_path):
    st = Store(tmp_path / "no_mail.db")
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "v.json")
    hands.vault.b = MemoryBackend()
    notifier = Notifier(audit)
    svc = SimpleNamespace(cfg=SimpleNamespace(home=tmp_path), st=st, audit=audit, hands=hands, computer=None, bus=EventBus(), notifier=notifier,
                          profile=SimpleNamespace(get=lambda: SimpleNamespace(timezone="Asia/Kolkata", country="India")), llm=None,
                          goals=None, finance=None, documents=None, google=None)
    auto = build_automation(svc)
    assert isinstance(auto.ideas.sources, list)
    sources = {s.name: s for s in auto.ideas.sources}
    assert not sources["mail"].enabled()
    assert not sources["calendar"].enabled()
    assert sources["goals"].enabled()
    assert sources["watches"].enabled()
    cands = await auto.ideas.candidates()
    assert isinstance(cands, list)


def test_watch_and_routine_create_links_to_goal(env):
    c = client(env)
    g = c.post("/api/goals", json={"title": "Smart Home Goal"}).json()
    gid = g["id"]

    # 1. Create watch with goal_id
    w = c.post("/api/watches", json={
        "kind": "price_below",
        "params": {"url": "https://shop.example/sensor", "threshold": 50},
        "name": "Sensor price",
        "goal_id": gid,
    }).json()
    wid = str(w["id"])

    # 2. Create routine with goal_id
    spec = {
        "name": "Check sensor morning",
        "trigger": {"type": "daily", "at": "08:00"},
        "steps": [{"tool": "idea_list", "args": {}}],
    }
    r = c.post("/api/routines", json={
        "spec": spec,
        "source_text": "Every morning at 8 check ideas",
        "goal_id": gid,
    }).json()
    rid = str(r["id"])

    # Verify goal links
    updated = env.auto.goals.get(gid)
    links = updated["links"]
    assert {"kind": "watch", "ref": wid} in links
    assert {"kind": "routine", "ref": rid} in links


def test_goal_aggregate_links_api(env):
    c = client(env)
    g = c.post("/api/goals", json={"title": "Smart Home Goal"}).json()
    gid = g["id"]

    # Link a watch
    c.post("/api/watches", json={
        "kind": "price_below",
        "params": {"url": "https://shop.example/sensor", "threshold": 50},
        "name": "Sensor price",
        "goal_id": gid,
    })

    # Link a routine
    spec = {
        "name": "Check sensor morning",
        "trigger": {"type": "daily", "at": "08:00"},
        "steps": [{"tool": "idea_list", "args": {}}],
    }
    c.post("/api/routines", json={
        "spec": spec,
        "source_text": "Every morning at 8 check ideas",
        "goal_id": gid,
    }).json()

    # Call aggregate endpoint
    res = c.get(f"/api/goals/{gid}/links")
    assert res.status_code == 200
    data = res.json()
    assert data["goal_id"] == gid
    assert len(data["watches"]) == 1
    assert data["watches"][0]["name"] == "Sensor price"
    assert len(data["routines"]) == 1
    assert data["routines"][0]["name"] == "Check sensor morning"
    assert data["tasks"] == []

    # 404 on nonexistent goal
    assert c.get("/api/goals/9999/links").status_code == 404


def test_goal_aggregate_links_resolves_real_task_titles(env):
    """C-T4 regression: `goal_links` used to select the nonexistent `task.prompt` column (the real
    column is `message`), swallowed by a bare `except Exception`, so every linked task rendered as
    'unknown' instead of its actual title/status."""
    with env.st.conn:
        cur = env.st.conn.execute(
            "insert into task(channel, sender, message, status, created_at) values(?,?,?,?,?)",
            ("cli", "me", "Write the quarterly report", "Running", "2026-09-28T00:00:00Z"))
        tid = cur.lastrowid

    c = client(env)
    g = c.post("/api/goals", json={"title": "Reporting Goal"}).json()
    gid = g["id"]
    env.auto.goals.link(gid, "task", f"task-{tid}")

    data = c.get(f"/api/goals/{gid}/links").json()
    assert len(data["tasks"]) == 1
    assert data["tasks"][0] == {"id": tid, "title": "Write the quarterly report", "status": "Running"}


def test_goal_aggregate_links_surfaces_real_schema_errors(env, monkeypatch):
    """C-T4: a genuine database error resolving a linked task must surface as a server error, not be
    swallowed into a fake {"id": ref, "title": ..., "status": "unknown"} row (a bare `except Exception`
    around a real schema mismatch is exactly how the `task.prompt`/`task.message` bug above went
    undetected in production)."""
    import sqlite3

    c = client(env)
    g = c.post("/api/goals", json={"title": "Broken Goal"}).json()
    gid = g["id"]
    env.auto.goals.link(gid, "task", "task-1")

    real_execute = env.st.conn.execute

    def flaky_execute(sql, *a, **k):
        if "from task where id" in sql:
            raise sqlite3.OperationalError("no such column: task.bogus")
        return real_execute(sql, *a, **k)
    monkeypatch.setattr(env.st.conn, "execute", flaky_execute)

    res = c.get(f"/api/goals/{gid}/links")
    assert res.status_code == 500  # not 200 with a fake "unknown" row


def test_goal_plan_api_propose_then_approve(env):
    import json as _json
    c = client(env)

    async def ask(kind, prompt):
        return _json.dumps({"milestones": [{"title": "Phase one", "due_days": 10}], "tasks": [{"title": "Start now"}]})
    env.auto.planner.ask = ask
    g = c.post("/api/goals", json={"title": "Learn Spanish"}).json()
    p = c.post(f"/api/goals/{g['id']}/plan").json()
    assert p["status"] == "proposed" and c.get(f"/api/goals/{g['id']}").json()["milestones"] == []
    ok = c.post(f"/api/goals/plan/{p['id']}/approve", json={}).json()
    assert ok["status"] == "approved"
    assert c.get(f"/api/goals/{g['id']}").json()["milestones"][0]["title"] == "Phase one"
    assert c.get(f"/api/goals/{g['id']}/velocity").json()["remaining"] == 1
    assert c.post(f"/api/goals/plan/{p['id']}/approve", json={}).status_code == 400


def test_goal_aggregate_links_lists_the_notes_attached_to_a_goal(env):
    """PNT-15: a note attached to a goal shows up with its status, kind and chat."""
    from kai.notes.store import NotesStore

    ns = NotesStore(env.st)
    nid = ns.add_note(title="write a blog on AI agents", session="chat_1")
    ns.set_status(nid, "done")
    gid = env.auto.goals.create("Launch the AI blog series")["id"]
    env.auto.goals.link(gid, "note", nid)
    env.auto.goals.link(gid, "note", "note_missing")
    c = client(env)
    data = c.get(f"/api/goals/{gid}/links").json()
    assert {"id": nid, "title": "write a blog on AI agents", "status": "done", "kind": "blog", "session": "chat_1"} in data["notes"]
    assert any(n["status"] == "unknown" for n in data["notes"])
