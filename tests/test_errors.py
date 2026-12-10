import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai import errors as E


def test_codes_and_payload():
    e = E.BudgetStop("cap hit", hint="raise the cap")
    assert e.code == "BUDGET_STOP" and e.status == 402 and not e.retryable
    assert E.ProviderDown("x").retryable and E.Timeout("x").code == "TIMEOUT"
    assert E.to_payload(e, "c-1") == {"error": {"code": "BUDGET_STOP", "message": "cap hit",
                                                "hint": "raise the cap", "cid": "c-1"}}


def test_result():
    assert E.Result.success(3).value == 3 and E.Result.success(3).ok
    r = E.Result.failure(E.NoSources("none"))
    assert not r.ok and r.error.code == "NO_SOURCES"
    with pytest.raises(E.NoSources):
        r.unwrap()


def test_api_handlers():
    app = FastAPI()
    E.install_handlers(app)

    @app.get("/a")
    def a():
        raise E.Validation("bad", hint="fix")

    @app.get("/b")
    def b():
        raise RuntimeError("secret internals")

    c = TestClient(app, raise_server_exceptions=False)
    r = c.get("/a")
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION" and r.headers["x-correlation-id"]
    r = c.get("/b")
    assert r.status_code == 500 and r.json()["error"]["code"] == "INTERNAL"
    assert "secret internals" not in r.text and r.json()["error"]["cid"]
