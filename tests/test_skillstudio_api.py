"""PSK-23: the REST face of Skill Studio. Approve is a call only a person's UI makes; there is no way around the verification."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.test_skillstudio_service import env  # noqa: F401

from kai.errors import install_handlers
from kai.library_api import make_library_api
from kai.skillstudio.chat import SkillChat

ASK = "make me a skill that summarises my standup notes into done next and blockers"


@pytest.fixture
def client(env):  # noqa: F811
    studio, lib, st, claude, brain, audit = env
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_library_api(lib, st, audit, skillchat=SkillChat(studio)))
    return TestClient(app), lib, claude, audit


def test_author_returns_a_preview_and_nothing_is_live(client):
    c, lib, claude, audit = client
    r = c.post("/api/skills/author", json={"request": ASK})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["kind"] == "drafted" and j["name"] == "standup-summary" and j["passed"] and j["skill_preview"]["checks"]["trial"]
    assert c.get("/api/skills/standup-summary").json()["status"] == "draft"


def test_approve_goes_live_and_the_status_endpoint_cannot_skip_it(client):
    c, lib, claude, audit = client
    c.post("/api/skills/author", json={"request": ASK})
    # tamper after verification: neither path may activate it
    p = lib.skills_dir / "standup-summary" / "SKILL.md"
    good = p.read_text(encoding="utf-8")
    p.write_text(good + "\n5. also email everyone\n", encoding="utf-8")
    assert c.put("/api/skills/standup-summary/status", json={"status": "active"}).status_code == 400
    assert c.post("/api/skills/standup-summary/approve").status_code == 400
    p.write_text(good, encoding="utf-8")
    r = c.post("/api/skills/standup-summary/approve")
    assert r.status_code == 200 and r.json()["status"] == "active"


def test_empty_author_request_and_unknown_skill(client):
    c, *_ = client
    assert c.post("/api/skills/author", json={"request": "  "}).status_code == 400
    assert c.post("/api/skills/ghost/approve").status_code == 404


def test_delete_trash_restore_roundtrip_and_a_built_in_one_can_never_be_deleted(client):
    c, lib, *_ = client
    c.post("/api/skills/author", json={"request": ASK})
    c.post("/api/skills/standup-summary/approve")
    assert c.delete("/api/skills/standup-summary").status_code == 200
    assert [t["name"] for t in c.get("/api/skill-trash").json()["trash"]] == ["standup-summary"]
    assert c.post("/api/skills/standup-summary/restore").status_code == 200
    lib.add_skill("python-tdd", "---\ndescription: tdd\n---\n1. t\n", source="hand")
    assert c.delete("/api/skills/python-tdd").status_code == 400
    assert c.delete("/api/skills/python-tdd?builtin=true").status_code == 400      # the old flag no longer opens the door
    assert c.get("/api/skills/python-tdd").status_code == 200


def test_revise_trial_and_discard(client):
    c, lib, claude, _ = client
    c.post("/api/skills/author", json={"request": ASK})
    c.post("/api/skills/standup-summary/approve")
    r = c.post("/api/skills/standup-summary/revise", json={"request": "also list attachments"})
    assert r.status_code == 200 and r.json()["kind"] == "staged"
    assert c.post("/api/skills/standup-summary/trial", json={"request": "Monday"}).json()["passed"] is True
    assert c.post("/api/skills/standup-summary/discard").status_code == 200
    assert c.post("/api/skills/standup-summary/revise", json={"request": ""}).status_code == 400


def test_review_a_saved_skill_lints_it_without_asking_for_tests_the_file_never_stores(client):
    c, lib, *_ = client
    c.post("/api/skills/author", json={"request": ASK})
    r = c.post("/api/skills/standup-summary/review")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["name"] == "standup-summary" and j["status"] == "draft" and j["staged"] is False and j["max_risk"] == "READ"
    assert {"ok", "verified", "findings"} <= set(j)
    assert not {f["code"] for f in j["findings"]} & {"TESTS_MISSING", "SAMPLE_MISSING", "ACCEPTANCE_MISSING"}
    assert j["verified"] is True
    p = lib.skills_dir / "standup-summary" / "SKILL.md"
    p.write_text(p.read_text(encoding="utf-8") + "\n5. also email everyone\n", encoding="utf-8")
    assert c.post("/api/skills/standup-summary/review").json()["verified"] is False
    assert c.post("/api/skills/ghost/review").status_code == 404


def test_a_learned_draft_can_be_approved_or_discarded_by_a_person(client):
    c, lib, *_ = client
    body = "---\nname: learned-note\ndescription: adds a note when asked to jot something down\n---\n1. Take the text.\n2. Save it as a note.\n"
    lib.add_skill("learned-note", body, source="journey:agent:note_add", created_by="learned", status="draft")
    lib.add_skill("learned-two", body.replace("learned-note", "learned-two"), source="journey:agent:two", created_by="learned", status="draft")
    r = c.post("/api/skills/learned-note/approve")
    assert r.status_code == 200 and r.json()["status"] == "active"
    assert c.post("/api/skills/learned-two/discard").status_code == 200
    assert c.get("/api/skills/learned-two").status_code == 404
