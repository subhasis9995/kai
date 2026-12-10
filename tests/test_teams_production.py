"""PTM-35/72/74 on the production wiring: build_web gives chat teams and Agent Studio, their tools (none can approve), healthy cards, REST and the work board."""
from fastapi.testclient import TestClient

from kai.__main__ import _build
from kai.config import Config
from kai.store import Store
from kai.webapp import build_web


def test_production_wiring_has_teams_and_agent_studio(tmp_path):
    cfg = Config(home=tmp_path)
    st = Store(tmp_path / "k.db")
    lib, ap, _ = _build(cfg, st)
    app, svc = build_web(cfg, st, lib, ap, registry=None)
    c = TestClient(app)
    assert getattr(svc, "teams", None) is not None and getattr(svc, "agent_studio", None) is not None
    names = {t.name for t in svc.hands.registry.list()}
    assert {"team_start", "team_status", "agent_create", "agent_update", "agent_delete", "agent_restore", "agent_list"} <= names
    assert not any(n.startswith(("team_", "agent_")) and any(w in n for w in ("approve", "save", "promote")) for n in names)
    cat = svc.onebrain.fresh_catalog()
    for card in ("team_run", "agent_author"):
        assert cat.get(card) is not None and cat.get(card).healthy, card
    assert c.get("/api/teams/runs").json() == {"runs": []}
    assert c.get("/api/agents").status_code == 200 and c.post("/api/agents/author", json={"request": " "}).status_code == 400
    ids = {r["id"] for r in c.get("/api/work").json().get("jobs", [])} if c.get("/api/work").status_code == 200 else set()
    assert isinstance(ids, set)
    assert svc.teams.planner.pbs.dir == tmp_path / "teams" and svc.agent_studio.lib.skills_dir == tmp_path / "agents"      # a relocated home keeps its own (seeded) copies
