from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.spa import make_spa_router


def dist(tmp_path):
    d = tmp_path / "dist"
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text("<!doctype html><title>Kai</title><div id=root></div>", encoding="utf-8")
    (d / "assets" / "app-abc123.js").write_text("console.log(1)", encoding="utf-8")
    return d


def client(d):
    app = FastAPI()
    app.include_router(make_spa_router(d))
    return TestClient(app)


def test_index_and_spa_fallback_for_client_routes(tmp_path):
    c = client(dist(tmp_path))
    for p in ("/app", "/app/", "/app/chat", "/app/settings/models", "/app/chat/abc123"):
        r = c.get(p)
        assert r.status_code == 200 and "<div id=root>" in r.text, p
    assert "no-cache" in c.get("/app/chat").headers["cache-control"]


def test_assets_served_immutable_with_correct_type(tmp_path):
    r = client(dist(tmp_path)).get("/app/assets/app-abc123.js")
    assert r.status_code == 200 and "javascript" in r.headers["content-type"]
    assert "immutable" in r.headers["cache-control"]


def test_missing_asset_is_404_not_index(tmp_path):
    assert client(dist(tmp_path)).get("/app/assets/missing.js").status_code == 404


def test_path_traversal_is_blocked(tmp_path):
    d = dist(tmp_path)
    (tmp_path / "secret.txt").write_text("nope", encoding="utf-8")
    c = client(d)
    for p in ("/app/../secret.txt", "/app/%2e%2e/secret.txt", "/app/..%5csecret.txt", "/app/assets/../../secret.txt"):
        r = c.get(p)
        assert "nope" not in r.text, p


def test_strict_csp_and_security_headers(tmp_path):
    h = client(dist(tmp_path)).get("/app/").headers
    csp = h["content-security-policy"]
    assert "default-src 'self'" in csp and "script-src 'self'" in csp and "object-src 'none'" in csp and "frame-ancestors 'none'" in csp
    assert h["x-content-type-options"] == "nosniff" and h["referrer-policy"] == "no-referrer"


def test_not_built_gives_clear_message(tmp_path):
    r = client(tmp_path / "nothing").get("/app/")
    assert r.status_code == 503 and "pnpm build" in r.text
