from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.errors import install_handlers
from kai.security import install_token_guard

TOKEN = "s3cret-token-value"


def mk(token=TOKEN):
    app = FastAPI()
    install_handlers(app)
    if token:
        install_token_guard(app, token)

    @app.get("/api/data")
    def data():
        return {"ok": 1}

    @app.post("/api/change")
    def change():
        return {"changed": 1}

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    @app.get("/page")
    def page():
        from fastapi.responses import HTMLResponse
        return HTMLResponse("<html>hi</html>")

    return TestClient(app, base_url="http://127.0.0.1:8787")


def test_api_requires_token_header_or_cookie():
    c = mk()
    r = c.get("/api/data")
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"
    assert c.get("/api/data", headers={"X-Kai-Token": TOKEN}).status_code == 200
    assert c.get("/api/data", headers={"X-Kai-Token": "wrong"}).status_code == 401
    assert c.get("/api/data", cookies={"kk_token": TOKEN}).status_code == 200


def test_health_and_html_pages_stay_open_for_supervisors_and_navigation():
    c = mk()
    assert c.get("/api/health").status_code == 200
    assert c.get("/page").status_code == 200


def test_unsafe_methods_need_token_everywhere():
    c = mk()
    assert c.post("/api/change").status_code == 401
    assert c.post("/api/change", headers={"X-Kai-Token": TOKEN}).status_code == 200


def test_foreign_origin_is_rejected_even_with_valid_token():
    c = mk()
    h = {"X-Kai-Token": TOKEN}
    assert c.post("/api/change", headers={**h, "Origin": "https://evil.example"}).status_code == 403
    assert c.post("/api/change", headers={**h, "Origin": "http://127.0.0.1:8787"}).status_code == 200
    assert c.post("/api/change", headers={**h, "Origin": "http://localhost:8787"}).status_code == 200
    assert c.get("/api/data", headers={**h, "Origin": "https://evil.example"}).status_code == 403


def test_token_in_url_sets_httponly_strict_cookie_and_redirects_clean():
    c = mk()
    r = c.get(f"/page?token={TOKEN}&x=1", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/page?x=1"
    sc = r.headers["set-cookie"].lower()
    assert "kk_token=" in sc and "httponly" in sc and "samesite=strict" in sc
    assert c.get("/page?token=nope", follow_redirects=False).status_code == 200  # wrong token: no cookie, no redirect


def test_guard_is_off_when_no_token_configured():
    c = mk(token=None)
    assert c.get("/api/data").status_code == 200 and c.post("/api/change").status_code == 200


def test_timing_safe_compare_used():
    import inspect

    from kai import security
    assert "compare_digest" in inspect.getsource(security)


def test_ui_pages_are_desktop_only_without_the_cookie():
    c = mk()
    r = c.get("/app/")
    assert r.status_code == 401 and "desktop app" in r.text
    assert c.get("/app/chat").status_code == 401
    assert c.get("/app/", cookies={"kk_token": TOKEN}).status_code != 401
