
import pytest
from fastapi.testclient import TestClient

from kai.approvals import Approvals
from kai.chat import ChatEngine
from kai.gateway import create_app
from kai.output_api import safe_rel, validate_folder
from kai.skills import SkillLibrary
from kai.store import Store
from kai.workspace import ensure_workspace, finish_task, prepare_task_branch


class LLM:
    def __call__(self, kind, prompt):
        return '{"intent":"chat"}'


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "k.db")
    st.default_root = tmp_path / "default"
    lib = SkillLibrary(tmp_path)
    app = create_app(st, {"cli:me"}, tmp_path / "d.log", skills=lib, approvals=Approvals(st, lib),
                     chat=ChatEngine(st, LLM(), lambda q: []))
    return TestClient(app), st, tmp_path


def test_output_root_default_set_reset(env):
    c, st, tmp = env
    d = c.get("/api/settings/output").json()
    assert d == {"path": str(tmp / "default"), "custom": False}
    target = tmp / "my out"
    assert c.put("/api/settings/output", json={"path": str(target)}).json()["custom"] is True
    assert target.is_dir()
    assert st.create_task("web", "me", "x") == 1 and st.task_workspace(1) == target  # new tasks use it
    assert c.put("/api/settings/output", json={}).json()["custom"] is False
    assert st.task_workspace(1) == target  # existing task keeps its folder


def test_output_root_rejects_relative_and_file(env, tmp_path):
    c, _, _ = env
    assert c.put("/api/settings/output", json={"path": "rel/dir"}).status_code == 400
    f = tmp_path / "afile"
    f.write_text("x")
    assert c.put("/api/settings/output", json={"path": str(f)}).status_code == 400
    with pytest.raises(ValueError):
        validate_folder("")


def test_legacy_task_uses_default_root(env):
    _, st, tmp = env
    with st.conn:
        st.conn.execute("insert into task(channel,sender,message,created_at) values('c','s','m','t')")
    assert st.task_workspace(1) == tmp / "default"


def test_picker_returns_chosen_path_or_null(tmp_path):
    st = Store(tmp_path / "k.db")
    from fastapi import FastAPI

    from kai.output_api import make_output_api
    app = FastAPI()
    app.include_router(make_output_api(st, picker=lambda initial: "C:\\picked"))
    assert TestClient(app).post("/api/fs/pick", json={}).json() == {"path": "C:\\picked"}
    app2 = FastAPI()
    app2.include_router(make_output_api(st, picker=lambda initial: ""))
    assert TestClient(app2).post("/api/fs/pick").json() == {"path": None}


def test_chat_location_flow_uses_chosen_folder(env):
    c, st, tmp = env
    sid = c.post("/api/chat/sessions", json={}).json()["id"]
    r = c.post(f"/api/chat/sessions/{sid}/messages", json={"text": "/task write blog"})
    assert '"ask_location"' in r.text and st.conn.execute("select count(*) from task").fetchone()[0] == 0
    mid = st.get_chat(sid)[-1]["id"]
    chosen = tmp / "blogs"
    assert c.post(f"/api/chat/messages/{mid}/start", json={"path": str(chosen)}).json() == {"task_id": 1}
    assert st.task_workspace(1) == chosen and chosen.is_dir()
    assert c.post(f"/api/chat/messages/{mid}/start", json={}).json() == {"task_id": 1}  # idempotent
    assert c.post(f"/api/chat/messages/{mid}/start", json={"path": "rel"}).status_code in (200, 400)


def test_start_default_uses_settings_folder(env):
    c, st, tmp = env
    sid = c.post("/api/chat/sessions", json={}).json()["id"]
    c.post(f"/api/chat/sessions/{sid}/messages", json={"text": "/task x"})
    c.post(f"/api/chat/messages/{st.get_chat(sid)[-1]['id']}/start", json={})
    assert st.task_workspace(1) == tmp / "default"


# ------------------------------------------------------------------ approvals
def test_task_snapshot_carries_pending_approval_and_decides(env):
    c, st, _ = env
    sid = c.post("/api/chat/sessions", json={}).json()["id"]
    c.post(f"/api/chat/sessions/{sid}/messages", json={"text": "/task rm -rf things"})
    c.post(f"/api/chat/messages/{st.get_chat(sid)[-1]['id']}/start", json={})
    for s in ("Planning", "Running", "AwaitingApproval"):
        st.transition(1, s)
    with st.conn:
        st.conn.execute("insert into approval(kind,ref) values('action','task:1:rm -rf things')")
    snap = c.get(f"/api/chat/sessions/{sid}/messages").json()["tasks"]["1"]
    assert snap["status"] == "AwaitingApproval" and snap["approval"] == {"id": 1, "kind": "action"}
    assert c.post("/api/approvals/1", json={"approve": True}).status_code == 200
    assert st.get_task(1)["status"] == "Running"
    snap = c.get(f"/api/chat/sessions/{sid}/messages").json()["tasks"]["1"]
    assert snap["approval"] is None


# ------------------------------------------------------------------ files
def _make_task_output(tmp, tid, files):
    ws = ensure_workspace(tmp / f"ws{tid}")
    prepare_task_branch(ws, tid)
    for name, data in files.items():
        p = ws / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    finish_task(ws, tid)
    return ws


@pytest.fixture
def filesenv(env):
    c, st, tmp = env
    ws = _make_task_output(tmp, 1, {"blog.md": b"# Hello\n\nworld", "src/app.py": b"print('hi')\n",
                                    "img.png": b"\x89PNG\r\n\x1a\n\0\0", "page.html": b"<h1>x</h1><script>1</script>"})
    st.create_task("web", "me", "t", workspace=ws)
    prepare_task_branch(ws, 99)  # working tree now on another task's branch
    return c, st, ws


def test_file_tree_reads_finished_task_from_its_branch(filesenv):
    c, _, ws = filesenv
    d = c.get("/api/tasks/1/files").json()
    paths = [f["path"] for f in d["files"]]
    assert {"blog.md", "src/app.py", "img.png", "page.html"} <= set(paths)
    assert d["workspace"] == str(ws) and d["branch"] == "task/1"
    assert not (ws / "blog.md").exists()  # proves it did not read the working tree


def test_file_kinds(filesenv):
    c, _, _ = filesenv
    md = c.get("/api/tasks/1/file", params={"path": "blog.md"}).json()
    assert md["kind"] == "markdown" and "# Hello" in md["content"]
    py = c.get("/api/tasks/1/file", params={"path": "src/app.py"}).json()
    assert py["kind"] == "text" and py["content"] == "print('hi')\n"
    assert c.get("/api/tasks/1/file", params={"path": "img.png"}).json()["kind"] == "image"
    assert c.get("/api/tasks/1/file", params={"path": "page.html"}).json()["kind"] == "html"
    assert c.get("/api/tasks/1/file", params={"path": "nope.txt"}).status_code == 404


def test_raw_is_sandboxed(filesenv):
    c, _, _ = filesenv
    r = c.get("/api/tasks/1/raw", params={"path": "page.html"})
    assert r.headers["content-type"].startswith("text/html")
    assert "sandbox" in r.headers["content-security-policy"] and r.headers["x-content-type-options"] == "nosniff"
    assert c.get("/api/tasks/1/raw", params={"path": "img.png"}).content.startswith(b"\x89PNG")


@pytest.mark.parametrize("bad", ["../secret", "..\\secret", "/etc/passwd", "C:/Windows/win.ini", "a/../../x", ""])
def test_path_traversal_rejected(filesenv, bad):
    c, _, _ = filesenv
    assert c.get("/api/tasks/1/file", params={"path": bad}).status_code in (400, 422)
    assert c.get("/api/tasks/1/raw", params={"path": bad}).status_code in (400, 422)
    with pytest.raises(ValueError):
        safe_rel(bad)


def test_running_task_reads_disk_and_blocks_symlink_escape(env):
    c, st, tmp = env
    ws = ensure_workspace(tmp / "live")
    st.create_task("web", "me", "t", workspace=ws)
    prepare_task_branch(ws, 1)
    (ws / "a.txt").write_text("live", encoding="utf-8")
    outside = tmp / "secret.txt"
    outside.write_text("secret", encoding="utf-8")
    try:
        (ws / "link.txt").symlink_to(outside)
    except OSError:
        pytest.skip("symlinks unavailable")
    assert c.get("/api/tasks/1/file", params={"path": "a.txt"}).json()["content"] == "live"
    assert c.get("/api/tasks/1/file", params={"path": "link.txt"}).status_code == 404


def test_unknown_task_and_empty_workspace(env):
    c, st, _ = env
    assert c.get("/api/tasks/9/files").status_code == 404
    tid = st.create_task("web", "me", "t")
    assert c.get(f"/api/tasks/{tid}/files").json()["files"] == []


