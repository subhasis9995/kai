from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.errors import install_handlers
from kai.profile import ProfileStore
from kai.profile_api import make_profile_api
from kai.store import Store


def client(tmp_path):
    st = Store(tmp_path / "d.db")
    app = FastAPI()
    install_handlers(app)
    au = Audit(st)
    app.include_router(make_profile_api(ProfileStore(st), au))
    return TestClient(app), au


def test_get_put_roundtrip_and_audit(tmp_path):
    c, au = client(tmp_path)
    assert c.get("/api/profile").json()["country"] == "India"
    r = c.put("/api/profile", json={"city": "Kolkata", "languages": ["en", "bn"]})
    assert r.status_code == 200 and r.json()["city"] == "Kolkata"
    assert c.get("/api/profile").json()["city"] == "Kolkata"
    a = au.query(action="profile.update")[0]
    assert a["meta"] == {"fields": 2} and "Kolkata" not in str(a)


def test_invalid_rejected_with_typed_error(tmp_path):
    c, au = client(tmp_path)
    r = c.put("/api/profile", json={"languages": ["hi"]})
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION"
    assert c.get("/api/profile").json()["languages"] == ["en", "bn"]


def test_options_and_page(tmp_path):
    c, _ = client(tmp_path)
    o = c.get("/api/profile/options").json()
    assert o["languages"] == {"en": "English", "bn": "Bengali"} and "warm" in o["tones"] and "Asia/Kolkata" in o["timezones"]
