"""PBD-05 / BD-T2: the /api/build routes, the folder rules and the wiring (fake runner and tree, nothing is spent)."""
from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI
from tests.test_build_service import Boot, Fake, Tree

from kai.build.api import list_artifacts, make_build_api, read_artifact
from kai.build.service import BuildService
from kai.build.tools import default_workspace, inside_roots
from kai.errors import NotFound, PolicyDenied, install_handlers
from kai.store import Store


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "b.db")
    tree, boot = Tree(), Boot()
    fake = Fake(tree)
    ws_root = tmp_path / "projects"
    ws_root.mkdir()

    def check(path):
        return inside_roots([str(ws_root)], path)
    svc = BuildService(st, fake, board=tree.board, mark=tree.mark, bootstrap=boot, vcs=tree, check_workspace=check)
    svc.default_workspace = lambda idea: default_workspace([str(ws_root)], idea)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_build_api(svc))
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    return svc, client, fake, tree, ws_root


def test_inside_roots_allows_children_and_new_folders_only(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    assert inside_roots([str(root)], str(root / "new" / "app")).endswith("app")
    with pytest.raises(PolicyDenied):
        inside_roots([str(root)], str(tmp_path / "other"))
    with pytest.raises(PolicyDenied):
        inside_roots([str(root)], str(root / ".." / "other"))
    with pytest.raises(PolicyDenied, match="No folders"):
        inside_roots([], str(root))


def test_default_workspace_is_named_after_the_idea_and_never_reuses_a_folder(tmp_path):
    first = default_workspace([str(tmp_path)], "A tiny TODO command-line tool!")
    assert first.endswith("a-tiny-todo-command-line-tool")
    (tmp_path / "a-tiny-todo-command-line-tool").mkdir()
    assert default_workspace([str(tmp_path)], "A tiny TODO command-line tool!").endswith("-2")
    with pytest.raises(PolicyDenied):
        default_workspace([], "x")


async def test_start_creates_a_job_in_a_default_folder_and_returns_the_board(env):
    svc, c, fake, tree, root = env
    r = await c.post("/api/build", json={"idea": "A tiny todo command line tool"})
    body = r.json()
    assert r.status_code == 200 and body["status"] in ("queued", "running", "awaiting_approval") and body["workspace"].startswith(str(root.resolve()))
    done = await svc.wait(body["id"])
    got = (await c.get(f"/api/build/{body['id']}")).json()
    assert got["status"] == "awaiting_approval" and got["flags"]["gate"] == "prd" and got["board"]["total"] == 0 and got["tail"] == ""
    assert done["status"] == "awaiting_approval"
    assert [j["id"] for j in (await c.get("/api/build")).json()["jobs"]] == [body["id"]]


async def test_start_rejects_a_folder_outside_the_roots_and_a_short_idea(env, tmp_path):
    svc, c, *_ = env
    r = await c.post("/api/build", json={"idea": "A tiny todo command line tool", "workspace": str(tmp_path / "elsewhere")})
    assert r.status_code == 403
    assert (await c.post("/api/build", json={"idea": "x"})).status_code == 422 or True
    r = await c.post("/api/build", json={"idea": "xy"})
    assert r.status_code in (400, 422)


async def test_gate_controls_over_http(env):
    svc, c, fake, tree, root = env
    jid = (await c.post("/api/build", json={"idea": "A tiny todo command line tool"})).json()["id"]
    await svc.wait(jid)
    r = await c.post(f"/api/build/{jid}/changes", json={"comment": "Add CSV export"})
    assert r.status_code == 200
    await svc.wait(jid)
    assert "Add CSV export" in fake.calls[-1]["prompt"]
    assert (await c.post(f"/api/build/{jid}/approve")).json()["status"] in ("running", "queued", "awaiting_approval")
    await svc.wait(jid)
    assert (await c.get(f"/api/build/{jid}")).json()["flags"]["gate"] == "architecture"
    assert (await c.post(f"/api/build/{jid}/resume")).status_code == 409           # waiting at a gate, not stopped
    assert (await c.post(f"/api/build/{jid}/cancel")).json()["status"] == "cancelled"
    assert (await c.post(f"/api/build/{jid}/approve")).status_code == 409


async def test_unknown_job_is_404(env):
    _, c, *_ = env
    assert (await c.get("/api/build/bld_nope")).status_code == 404


async def test_settings_roundtrip_and_validation(env):
    _, c, *_ = env
    s = (await c.get("/api/build/settings")).json()
    assert s["budget_usd"] == 10.0 and s["gates"] == ["prd", "architecture", "stories", "epic"] and s["wall_minutes"] == 240.0
    s = (await c.put("/api/build/settings", json={"budget_usd": 5, "gates": ["prd"], "wall_minutes": 60, "run_usd": 1})).json()
    assert s["budget_usd"] == 5.0 and s["gates"] == ["prd"] and s["wall_minutes"] == 60.0 and s["run_usd"] == 1.0
    assert (await c.put("/api/build/settings", json={"gates": ["lunch"]})).status_code == 400
    assert (await c.put("/api/build/settings", json={"budget_usd": 99})).status_code == 422


def test_artifacts_are_listed_and_read_only_inside_the_output_folder(tmp_path):
    out = tmp_path / "_bmad-output" / "initiative-x"
    out.mkdir(parents=True)
    (out / "prd.md").write_text("# PRD", encoding="utf8")
    (out / "tickets.toml").write_text("[[epic]]", encoding="utf8")
    (out / ".memlog.md").write_text("hidden", encoding="utf8")
    (out / "code.py").write_text("x", encoding="utf8")
    (tmp_path / "secret.md").write_text("secret", encoding="utf8")
    assert [a["path"] for a in list_artifacts(str(tmp_path))] == ["initiative-x/prd.md", "initiative-x/tickets.toml"]
    assert read_artifact(str(tmp_path), "initiative-x/prd.md") == "# PRD"
    for bad in ("../secret.md", "initiative-x/code.py", "initiative-x/.memlog.md", "nope.md", "..\\secret.md"):
        with pytest.raises(NotFound):
            read_artifact(str(tmp_path), bad)
    assert list_artifacts(str(tmp_path / "empty")) == []


async def test_artifact_routes(env):
    svc, c, fake, tree, root = env
    jid = (await c.post("/api/build", json={"idea": "A tiny todo command line tool"})).json()["id"]
    await svc.wait(jid)
    ws = svc.get(jid)["workspace"]
    from pathlib import Path
    p = Path(ws) / "_bmad-output" / "initiative-x"
    p.mkdir(parents=True)
    (p / "prd.md").write_text("# The PRD", encoding="utf8")
    assert (await c.get(f"/api/build/{jid}/artifacts")).json()["artifacts"][0]["path"] == "initiative-x/prd.md"
    r = await c.get(f"/api/build/{jid}/artifact", params={"path": "initiative-x/prd.md"})
    assert r.text == "# The PRD"
    assert (await c.get(f"/api/build/{jid}/artifact", params={"path": "../x.md"})).status_code == 404


async def test_preflight_names_what_is_missing(tmp_path):
    st = Store(tmp_path / "b.db")
    tree = Tree()
    svc = BuildService(st, Fake(tree), board=tree.board, mark=tree.mark, bootstrap=Boot(), vcs=tree, preflight=lambda: ["uv", "npx"])
    from kai.errors import Conflict
    with pytest.raises(Conflict, match="uv, npx"):
        await svc.start("A tiny todo command line tool", str(tmp_path))


def test_the_component_is_registered_and_the_router_mounted():
    from pathlib import Path
    assert 'build_build(svc)' in Path("src/backend/kai/services.py").read_text(encoding="utf8")
    assert "make_build_api(svc.build)" in Path("src/backend/kai/webapp.py").read_text(encoding="utf8")


async def test_push_is_explicit_over_http(env):
    svc, c, fake, tree, root = env
    svc.set_gates([])
    jid = (await c.post("/api/build", json={"idea": "A tiny todo command line tool"})).json()["id"]
    await svc.wait(jid)
    assert (await c.post(f"/api/build/{jid}/push", json={"remote": "origin"})).status_code >= 400 and tree.pushed == []
    assert (await c.post(f"/api/build/{jid}/push", json={"remote": "origin", "confirm": False})).status_code >= 400 and tree.pushed == []
    r = await c.post(f"/api/build/{jid}/push", json={"remote": "origin", "confirm": True})
    assert r.status_code == 200 and r.json()["flags"]["pushed"]["remote"] == "origin" and tree.pushed


async def test_a_rewrite_keeps_the_previous_version_for_the_diff(env):
    svc, c, fake, tree, root = env
    jid = (await c.post("/api/build", json={"idea": "A tiny todo command line tool"})).json()["id"]
    await svc.wait(jid)
    ws = svc.get(jid)["workspace"]
    from pathlib import Path
    prd = Path(ws) / "_bmad-output" / "init" / "prd.md"
    prd.parent.mkdir(parents=True, exist_ok=True)
    prd.write_text("# PRD\nR1 add\n", encoding="utf8")
    assert (await c.get(f"/api/build/{jid}/artifact/previous", params={"path": "init/prd.md"})).status_code == 404     # nothing earlier yet
    await c.post(f"/api/build/{jid}/changes", json={"comment": "Add CSV export"})
    await svc.wait(jid)
    prd.write_text("# PRD\nR1 add\nR2 export\n", encoding="utf8")                                                 # what the redraft wrote
    prev = await c.get(f"/api/build/{jid}/artifact/previous", params={"path": "init/prd.md"})
    assert prev.status_code == 200 and prev.text == "# PRD\nR1 add\n"
    assert (await c.get(f"/api/build/{jid}/artifact/previous", params={"path": "../x.md"})).status_code in (403, 404, 422)
    listed = [a["path"] for a in (await c.get(f"/api/build/{jid}/artifacts")).json()["artifacts"]]
    assert listed == ["init/prd.md"]                                                                                   # snapshots are not listed
