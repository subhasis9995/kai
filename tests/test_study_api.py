"""PST-19, PST-35 / ST-12: the HTTP API end to end with fakes - start, read, answer, cancel, resume, progress, quiz, cards, focus, export, pictures."""
import httpx
import pytest
from fastapi import FastAPI
from tests._study_fakes import FakeGateway, FakeWeb
from tests.test_study_service import script

from kai.errors import install_handlers
from kai.store import Store
from kai.study.api import make_study_api
from kai.study.assets import Assets
from kai.study.practice import Practice
from kai.study.service import StudyCourses
from kai.study.tutor import Tutor

QUIZ = {"questions": [{"lesson": 1, "question": "Which flag publishes a container port to the host machine?", "options": ["-p", "-v", "-e", "-d"], "answer": 0, "why": "The -p flag maps a port."}],
        "cards": [{"lesson": 1, "front": "Publish flag?", "back": "-p"}]}
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


@pytest.fixture
async def api(tmp_path):
    st = Store(tmp_path / "s.db")
    web = FakeWeb()
    svc = StudyCourses(st, FakeGateway(script(study_quiz=QUIZ)), web.search, web.fetch)
    svc.practice = Practice(svc.llm, svc.ss)
    svc.assets = Assets(svc.llm, svc.ss, root=tmp_path / "assets")
    svc.tutor = Tutor(svc.llm, svc.ss, svc.practice, svc)
    made = []

    async def make_session(title):
        made.append(title)
        return "sess-" + str(len(made))
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_study_api(svc, make_session=make_session))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c, svc, made


async def start(c, svc, text="I want to study Docker networking"):
    r = await c.post("/api/study/courses", json={"text": text, "session": "s1"})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    await svc.wait(cid)
    return cid


async def test_start_get_cancel_resume_flow(api):
    c, svc, _ = api
    cid = await start(c, svc)
    got = (await c.get(f"/api/study/courses/{cid}")).json()
    assert got["status"] == "done" and got["ready_count"] == 3 and got["title"] == "Docker Networking from Scratch" and got["modules"][0]["lessons"][0]["title"]
    assert got["sources"] and "events" in got
    listing = (await c.get("/api/study/courses")).json()["courses"]
    assert [x["id"] for x in listing] == [cid] and listing[0]["done_count"] == 0
    assert (await c.post(f"/api/study/courses/{cid}/cancel")).json()["status"] == "done"      # nothing to cancel
    assert (await c.post(f"/api/study/courses/{cid}/resume")).status_code == 409


async def test_unknown_course_is_not_found(api):
    c, _, _ = api
    r = await c.get("/api/study/courses/nope")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"
    assert (await c.post("/api/study/courses/nope/cancel")).status_code == 404
    assert (await c.post("/api/study/courses", json={"text": ""})).status_code == 422


async def test_lesson_endpoint_and_priority_endpoint(api):
    c, svc, _ = api
    cid = await start(c, svc)
    lid = svc.ss.list_lessons(cid)[0]["id"]
    les = (await c.get(f"/api/study/courses/{cid}/lessons/{lid}")).json()
    assert les["status"] == "ready" and les["sections"][0]["blocks"]
    assert (await c.post(f"/api/study/courses/{cid}/priority", json={"lesson": lid})).json() == {"ok": True}
    assert (await c.get(f"/api/study/courses/{cid}/lessons/zzz")).status_code == 404
    other = await start(c, svc, "I want to study Rust ownership")
    assert (await c.get(f"/api/study/courses/{other}/lessons/{lid}")).status_code == 404       # a lesson of another course


async def test_progress_quiz_cards_and_weak_spots(api):
    c, svc, _ = api
    cid = await start(c, svc)
    lid = svc.ss.list_lessons(cid)[0]["id"]
    p = (await c.post(f"/api/study/courses/{cid}/progress", json={"lesson": lid, "section_idx": 3})).json()["progress"]
    assert p[lid]["section_idx"] == 3 and p[lid]["done"] is False
    p = (await c.post(f"/api/study/courses/{cid}/progress", json={"lesson": lid, "done": True})).json()["progress"]
    assert p[lid]["done"] is True and p[lid]["section_idx"] == 3
    assert (await c.post(f"/api/study/courses/{cid}/progress", json={"lesson": "nope", "done": True})).status_code == 404
    qs = (await c.get(f"/api/study/courses/{cid}/quiz")).json()["questions"]
    assert qs and "answer" not in qs[0]
    res = (await c.post(f"/api/study/courses/{cid}/quiz/submit", json={"answers": {qs[0]["id"]: 3}})).json()
    assert res["score"] == 0.0 and res["results"][0]["why"]
    assert [w["lesson"] for w in (await c.get(f"/api/study/courses/{cid}/weak")).json()["lessons"]] == [lid]
    due = (await c.get("/api/study/cards/due")).json()
    assert due["count"] >= 1 and due["cards"][0]["course_title"] == "Docker Networking from Scratch"
    kid = due["cards"][0]["id"]
    graded = (await c.post(f"/api/study/cards/{kid}/grade", json={"grade": "good"})).json()
    assert graded["reps"] == 1 and graded["interval_days"] == 1
    assert (await c.post(f"/api/study/cards/{kid}/grade", json={"grade": "meh"})).status_code == 409
    assert kid not in [x["id"] for x in (await c.get(f"/api/study/courses/{cid}/cards?due=true")).json()["cards"]]


async def test_waiting_course_is_answered_over_http(api):
    c, svc, _ = api
    svc.llm.gw.script["study_scope"] = {"subject": "Stoicism", "mode": "", "level": "", "quick": False}
    r = (await c.post("/api/study/courses", json={"text": "I want to study Stoicism", "session": "s1"})).json()
    assert r["outcome"] == "asking" and r["questions"][0]["options"]
    got = (await c.post(f"/api/study/courses/{r['id']}/answer", json={"text": "general:beginner"})).json()
    assert got["outcome"] == "started"
    await svc.wait(r["id"])
    assert (await c.post(f"/api/study/courses/{r['id']}/answer", json={"text": "x"})).status_code == 409


async def test_session_focus_rename_delete(api):
    c, svc, made = api
    svc.st.create_session(sid="s1")   # the chat a course starts from must exist for it to be reused
    cid = await start(c, svc)
    assert (await c.post(f"/api/study/courses/{cid}/session")).json() == {"session": "s1"}
    svc.ss.set_session(cid, "")
    svc.ss.conn.execute("update study_course set session=null where id=?", (cid,))
    assert (await c.post(f"/api/study/courses/{cid}/session")).json() == {"session": "sess-1"} and made == ["Study: Docker networking"]
    lid = svc.ss.list_lessons(cid)[0]["id"]
    f = await c.put("/api/study/focus/sess-1", json={"course": cid, "lesson": lid, "section": "how-it-works", "selection": "bridge"})
    assert f.status_code == 200 and svc.focus_for("sess-1")["lesson"] == lid
    assert (await c.delete("/api/study/focus/sess-1")).status_code == 204 and svc.focus_for("sess-1") is None
    assert (await c.put("/api/study/focus/sess-1", json={"course": "nope"})).status_code == 404
    assert (await c.patch(f"/api/study/courses/{cid}", json={"title": "My Docker Course"})).json()["title"] == "My Docker Course"
    assert (await c.patch(f"/api/study/courses/{cid}", json={"title": "x"})).status_code == 422
    assert (await c.delete(f"/api/study/courses/{cid}")).status_code == 204
    assert (await c.get(f"/api/study/courses/{cid}")).status_code == 404


async def test_export_formats_and_headers(api):
    c, svc, _ = api
    cid = await start(c, svc)
    md = await c.get(f"/api/study/courses/{cid}/export?fmt=md")
    assert md.status_code == 200 and md.text.startswith("# Docker Networking from Scratch") and "attachment" in md.headers["content-disposition"]
    html = await c.get(f"/api/study/courses/{cid}/export?fmt=html")
    assert "<h1>Docker Networking from Scratch</h1>" in html.text and "default-src 'none'" in html.headers["content-security-policy"] and "<script" not in html.text
    assert (await c.get(f"/api/study/courses/{cid}/export?fmt=pdf")).status_code == 409


async def test_pictures_are_served_with_a_locked_down_response(api, tmp_path):
    c, svc, _ = api
    cid = await start(c, svc)
    aid = svc.ss.add_asset(cid, None, "image", {"mime": "image/png"}, alt="x", status="ready")
    path = svc.assets.image_path(cid, aid)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(PNG)
    r = await c.get(f"/api/study/assets/{aid}")
    assert r.status_code == 200 and r.content == PNG and r.headers["content-type"] == "image/png" and r.headers["x-content-type-options"] == "nosniff"
    pending = svc.ss.add_asset(cid, None, "image", {}, status="pending")
    assert (await c.get(f"/api/study/assets/{pending}")).status_code == 404
    assert (await c.get("/api/study/assets/nope")).status_code == 404


async def test_mode_and_level_chosen_on_the_form_win_over_the_guess(api):
    c, svc, _ = api
    svc.llm.gw.script["study_scope"] = {"subject": "Stoicism", "mode": "", "level": "", "quick": False}
    r = (await c.post("/api/study/courses", json={"text": "Stoicism", "mode": "general", "level": "intermediate"})).json()
    assert r["outcome"] == "started"
    done = await svc.wait(r["id"])
    assert done["mode"] == "general" and done["level"] == "intermediate"


async def test_settings_are_read_and_saved_within_their_caps(api):
    c, svc, _ = api
    got = (await c.get("/api/study/settings")).json()
    assert got["budget_usd"] == 3.0 and got["images"] is False and got["image_backend"] is False and got["caps"]["budget_usd"] == 20.0
    saved = (await c.put("/api/study/settings", json={"budget_usd": 5, "images": True, "default_mode": "technical", "concurrency": 3})).json()
    assert saved["budget_usd"] == 5 and saved["images"] is True and saved["default_mode"] == "technical" and saved["concurrency"] == 3 and saved["max_lessons"] == 24
    assert (await c.put("/api/study/settings", json={"budget_usd": 500})).status_code == 422
    assert (await c.put("/api/study/settings", json={"default_mode": "weird"})).status_code == 422
    assert (await c.put("/api/study/settings", json={"concurrency": 0})).status_code == 422


async def test_usage_per_course_and_per_stage_from_the_ledger(api):
    c, svc, _ = api
    cid = await start(c, svc)
    svc.st.conn.executescript("create table if not exists usage(id integer primary key autoincrement, ts text, day text, provider text, model text, role text, feature text, external integer, in_tokens integer, out_tokens integer, cost_usd real, ms integer, ref text, estimated integer, ok integer);")
    with svc.st.conn:
        for role, cost in (("study_lesson", 0.05), ("study_lesson", 0.04), ("study_research", 0.02)):
            svc.st.conn.execute("insert into usage(ts,day,provider,model,role,feature,external,in_tokens,out_tokens,cost_usd,ref,estimated,ok) values('t','d','claude','m',?, 'study',1,100,50,?,?,0,1)", (role, cost, cid))
    one = (await c.get(f"/api/study/courses/{cid}/usage")).json()
    by = {s["kind"]: s for s in one["stages"]}
    assert by["study_lesson"]["calls"] == 2 and by["study_lesson"]["stage"] == "Writing lessons" and by["study_lesson"]["cost_usd"] == 0.09 and one["total_usd"] == 0.11
    allc = (await c.get("/api/study/usage")).json()
    assert allc["courses"][0]["title"] == "Docker Networking from Scratch" and allc["total_usd"] == 0.11
    assert (await c.get("/api/study/courses/nope/usage")).status_code == 404


async def test_archive_and_restore_over_http(api):
    c, svc, _ = api
    cid = await start(c, svc)
    assert (await c.post(f"/api/study/courses/{cid}/archive", json={"archived": True})).json()["flags"]["archived"] is True
    assert "archived" not in (await c.post(f"/api/study/courses/{cid}/archive", json={"archived": False})).json()["flags"]
    assert (await c.post("/api/study/courses/nope/archive", json={})).status_code == 404


async def test_narration_script_and_audio_endpoints(api):
    c, svc, _ = api
    cid = await start(c, svc)
    lid = (await c.get(f"/api/study/courses/{cid}")).json()["modules"][0]["lessons"][0]["id"]
    got = (await c.get(f"/api/study/courses/{cid}/lessons/{lid}/narration")).json()
    assert got["lesson"] == lid and got["sections"] and got["sections"][0]["chunks"][0].startswith("Let's begin with")
    assert all(s["text"] for s in got["sections"])
    assert (await c.get(f"/api/study/courses/{cid}/lessons/nope/narration")).status_code == 404

    calls = []

    async def fake_synth(text, voice, rate):
        calls.append((text, voice, rate))
        return b"ID3audio"
    svc.synth = fake_synth
    r = await c.post("/api/study/narration/audio", json={"text": "Hello class.", "voice": "male", "rate": 1.2})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg" and r.content == b"ID3audio" and calls == [("Hello class.", "male", 1.2)]
    assert (await c.post("/api/study/narration/audio", json={"text": "", "voice": "male"})).status_code == 422
    assert (await c.get("/api/study/narration/status")).json()["voices"]["female"] == "en-IN-NeerjaNeural"


async def test_speech_rejects_bad_input_and_degrades_without_the_package(monkeypatch):
    import builtins

    from kai.errors import ProviderDown, Validation
    from kai.study import speech
    assert speech.rate_string(1.0) == "+0%" and speech.rate_string(1.25) == "+25%" and speech.rate_string(9) == "+60%"
    with pytest.raises(Validation):
        await speech.synthesize("hi", voice="robot")
    with pytest.raises(Validation):
        await speech.synthesize("x" * (speech.MAX_CHARS + 1))
    real = builtins.__import__

    def no_edge(name, *a, **k):
        if name == "edge_tts":
            raise ImportError(name)
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_edge)
    assert speech.available() is False
    with pytest.raises(ProviderDown):
        await speech.synthesize("Hello there.")
