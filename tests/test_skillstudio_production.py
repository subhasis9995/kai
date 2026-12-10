"""PSK-21/23 on the production wiring: build_web gives chat a studio, the six tools, a healthy skill_author card and the REST routes."""
from fastapi.testclient import TestClient

from kai.__main__ import _build
from kai.config import Config
from kai.store import Store
from kai.webapp import build_web


def test_production_wiring_has_the_studio(tmp_path):
    cfg = Config(home=tmp_path)
    st = Store(tmp_path / "k.db")
    lib, ap, _ = _build(cfg, st)
    app, svc = build_web(cfg, st, lib, ap, registry=None)
    c = TestClient(app)
    assert getattr(svc, "skillstudio", None) is not None
    names = {t.name for t in svc.hands.registry.list()}
    assert {"skill_create", "skill_update", "skill_delete", "skill_restore", "skill_run", "skill_list"} <= names
    assert not any(n.startswith("skill_") and "approve" in n for n in names)
    cap = svc.onebrain.fresh_catalog().get("skill_author")
    assert cap is not None and cap.healthy
    assert c.get("/api/skill-trash").status_code == 200
    assert c.post("/api/skills/author", json={"request": " "}).status_code == 400
