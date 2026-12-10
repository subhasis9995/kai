from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.grounding_api import make_grounding_api
from kai.grounding_dual import DualStreamGrounding
from kai.grounding_google import GoogleGrounding
from kai.store import _AsyncView


class FakeStore:
    def __init__(self):
        self.settings = {}
        self.a = _AsyncView(self)

    def get_setting(self, k, default=None):
        return self.settings.get(k, default)

    def set_setting(self, k, v):
        self.settings[k] = v


class FakeAudit:
    def record(self, *args, **kwargs):
        pass


def test_grounding_config_get_and_put():
    st = FakeStore()
    audit = FakeAudit()
    google = GoogleGrounding(api_key=None)
    dual = DualStreamGrounding(google=google)

    api = make_grounding_api(st, dual, audit)
    app = FastAPI()
    app.include_router(api)
    client = TestClient(app)

    # Initially no key
    r = client.get("/api/grounding/config")
    assert r.status_code == 200
    data = r.json()
    assert not data["google_available"]
    assert not data["has_api_key"]
    assert data["duckduckgo_enabled"] is True

    # Update with an API key and toggle
    r = client.put("/api/grounding/config", json={
        "google_api_key": "AIzaSyTestKey123",
        "google_enabled": True,
        "duckduckgo_enabled": True
    })
    assert r.status_code == 200
    updated = r.json()
    assert updated["google_available"] is True
    assert updated["has_api_key"] is True
    assert updated["google_enabled"] is True

    # Check that dual grounding has updated api_key
    assert dual.google.api_key == "AIzaSyTestKey123"
    assert st.get_setting("grounding.google_enabled") is True
