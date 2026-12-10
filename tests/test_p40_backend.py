from fastapi.testclient import TestClient

from kai.__main__ import _build
from kai.config import Config
from kai.errors import Validation
from kai.identity import Identity, clean
from kai.store import Store
from kai.webapp import build_web


class FakeReg:
    def __init__(self):
        self.v = {}

    def get(self, n):
        return self.v.get(n)

    def set(self, n, x):
        self.v[n] = x

    def delete(self, n):
        self.v.pop(n, None)


def app(tmp_path):
    cfg = Config(home=tmp_path)
    st = Store(tmp_path / "k.db")
    lib, ap, _ = _build(cfg, st)
    a, svc = build_web(cfg, st, lib, ap, registry=FakeReg())
    return TestClient(a), svc


def test_identity_validation_default_prompt_unchanged_and_persona_when_customised(tmp_path):
    c, svc = app(tmp_path)
    before = svc.profile.context()
    assert "You are" not in before
    r = c.put("/api/identity", json={"name": "Muse", "tone": "concise", "color": "lilac", "avatar": "🦫"}).json()
    assert r["name"] == "Muse" and r["color"] == "lilac" and "colors" not in Identity(svc.st).get()
    ctx = svc.profile.context()
    assert "You are Muse" in ctx and "short and to the point" in ctx
    for bad in ({"name": ""}, {"name": "x" * 31}, {"name": "a<b>"}, {"color": "neon"}, {"avatar": ""}, {"tone": "x" * 200}):
        assert c.put("/api/identity", json=bad).status_code == 400
    c.put("/api/identity", json={"name": "Kai", "tone": ""})
    assert svc.profile.context() == before                     # back to default: identical prompt


def test_identity_terse_switch_roundtrips_and_defaults_off(tmp_path):
    """P45-07: the 'terse replies' switch is a plain persisted bool, separate from tone."""
    c, svc = app(tmp_path)
    assert c.get("/api/identity").json()["terse"] is False
    r = c.put("/api/identity", json={"terse": True}).json()
    assert r["terse"] is True and Identity(svc.st).get()["terse"] is True
    assert c.get("/api/identity").json()["terse"] is True
    c.put("/api/identity", json={"terse": False})
    assert c.get("/api/identity").json()["terse"] is False


def test_identity_put_reply_has_the_get_shape_and_answer_view(tmp_path):
    """The settings page caches the PUT reply in place of GET: it must carry `colors` too (was a crash on save)."""
    c, svc = app(tmp_path)
    assert c.get("/api/identity").json()["answer_view"] == "smart"
    r = c.put("/api/identity", json={"answer_view": "rules"}).json()
    assert r["answer_view"] == "rules" and r["colors"] and "colors" not in Identity(svc.st).get()
    assert c.put("/api/identity", json={"answer_view": "fancy"}).status_code == 400


def test_threads_main_archive_restore_export_search_and_guarded_delete(tmp_path):
    c, svc = app(tmp_path)
    main = c.post("/api/chat/main").json()["id"]
    assert c.post("/api/chat/main").json()["id"] == main
    other = c.post("/api/chat/sessions", json={"title": "Trip plan"}).json()["id"]
    svc.st.add_chat(other, "user", "text", "Plan a trip to Darjeeling")
    svc.st.add_chat(other, "assistant", "text", "Sure: day 1 tea gardens")
    ths = c.get("/api/chat/threads").json()
    assert ths["threads"][0]["id"] == main and ths["threads"][0]["is_main"] and ths["main"] == main
    assert c.put(f"/api/chat/sessions/{other}/main").json()["main"] == other
    md = c.get(f"/api/chat/sessions/{other}/export.md")
    assert md.headers["content-disposition"].startswith("attachment") and "# Trip plan" in md.text and "**You**" in md.text and "tea gardens" in md.text
    assert [m["content"] for m in c.get(f"/api/chat/sessions/{other}/search?q=darj").json()["messages"]] == ["Plan a trip to Darjeeling"]
    assert c.delete(f"/api/chat/sessions/{other}").status_code == 204              # archive (existing behaviour)
    assert [t["id"] for t in c.get("/api/chat/archived").json()["threads"]] == [other]
    assert c.post(f"/api/chat/sessions/{other}/restore").json()["archived"] == 0
    assert c.post(f"/api/chat/sessions/{other}/restore").status_code == 409
    assert c.delete(f"/api/chat/sessions/{other}/permanent?confirm=true").status_code == 409     # must archive first
    c.delete(f"/api/chat/sessions/{other}")
    assert c.delete(f"/api/chat/sessions/{other}/permanent").status_code == 400                  # no confirm
    gone = c.delete(f"/api/chat/sessions/{other}/permanent?confirm=true").json()
    assert gone["messages"] == 2
    assert svc.st.get_session(other) is None


def test_card_commands_answer_with_structured_cards_and_readable_errors(tmp_path):
    c, svc = app(tmp_path)
    sid = c.post("/api/chat/sessions", json={}).json()["id"]

    def ask(text):
        r = c.post(f"/api/chat/sessions/{sid}/messages", json={"text": text, "client_id": text})
        assert r.status_code == 200
        return [m for m in c.get(f"/api/chat/sessions/{sid}/messages").json()["messages"] if m["role"] == "assistant"][-1]
    m = ask("/mail from:boss")
    assert "could not run /mail" in m["content"].lower()


def test_activity_aggregate_states_and_task_controls(tmp_path):
    c, svc = app(tmp_path)
    a = c.get("/api/agent/activity").json()
    assert a["status"] == "idle" and a["headline"] == "Ready" and a["needs_you"] == [] and a["reviews"] == []
    tid = svc.st.create_task("web", "me", "write hello.py")
    a = c.get("/api/agent/activity").json()
    assert a["status"] == "working" and a["running"][0]["kind"] == "task" and a["running"][0]["id"] == tid
    svc.hands.reviews.create("mail_send", "WRITE_EXTERNAL", {"to": ["a@b.co"]}, summary="send")
    a = c.get("/api/agent/activity").json()
    assert a["status"] == "needs_you" and a["needs_you"][0]["kind"] == "review" and a["reviews"][0]["tool"] == "mail_send"
    c.post("/api/agent/pause", json={"reason": "test"})
    assert c.get("/api/agent/activity").json()["status"] == "paused"
    c.post("/api/agent/resume")
    done = c.post(f"/api/tasks/{tid}/cancel").json()
    assert done["status"] == "Failed" and done["result"] == "Cancelled by you."
    assert c.post(f"/api/tasks/{tid}/cancel").status_code == 409
    new = c.post(f"/api/tasks/{tid}/retry").json()
    assert new["id"] != tid and new["message"] == "write hello.py" and new["status"] == "Queued"
    assert c.post(f"/api/tasks/{new['id']}/retry").status_code == 409                 # still running: nothing to retry
    assert c.post("/api/tasks/999/cancel").status_code == 404


def test_apps_catalogue_and_test_buttons(tmp_path):
    c, svc = app(tmp_path)
    apps = {a["id"]: a for a in c.get("/api/apps").json()["apps"]}
    assert {"browser", "computer", "google", "documents", "finance", "automation"} <= set(apps)
    assert apps["google"]["status"] == "needs_setup" and apps["documents"]["status"] == "ready"
    assert any(cap["risk"] == "WRITE_EXTERNAL" for cap in apps["google"]["capabilities"])
    assert apps["browser"]["manage_link"] == "/browser"
    t = c.post("/api/apps/documents/test").json()
    assert t["ok"] and t["ms"] >= 0
    assert c.post("/api/apps/google/test").json()["ok"] is False
    assert c.post("/api/apps/nope/test").status_code == 404


def test_identity_clean_rejects_bad_values():
    for bad in ({"name": "  "}, {"avatar": "toolongavatar"}):
        try:
            clean(bad)
            assert False
        except Validation:
            pass
