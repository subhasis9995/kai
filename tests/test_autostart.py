import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.autostart import Autostart, make_autostart_api
from kai.errors import install_handlers
from kai.store import Store


class FakeReg:
    def __init__(self):
        self.vals = {}

    def get(self, name):
        return self.vals.get(name)

    def set(self, name, value):
        self.vals[name] = value

    def delete(self, name):
        self.vals.pop(name, None)


def mk(tmp_path):
    reg = FakeReg()
    au = Audit(Store(tmp_path / "d.db"))
    return Autostart(reg, au, exe=r"C:\py\pythonw.exe", args=["-m", "kai", "app"]), reg, au


def test_enable_disable_roundtrip_and_audit(tmp_path):
    a, reg, au = mk(tmp_path)
    assert a.status()["enabled"] is False
    a.enable()
    assert reg.vals["Kai"] == a.command and a.command.endswith("-m kai app") and "pythonw.exe" in a.command
    s = a.status()
    assert s["enabled"] is True and s["current"] is True
    a.disable()
    assert a.status()["enabled"] is False and "Kai" not in reg.vals
    a.disable()  # idempotent
    acts = [x["action"] for x in au.query()]
    assert acts.count("autostart.enable") == 1 and acts.count("autostart.disable") == 2


def test_status_detects_stale_command(tmp_path):
    a, reg, _ = mk(tmp_path)
    reg.vals["Kai"] = '"C:\\old\\pythonw.exe" -m kai app'
    s = a.status()
    assert s["enabled"] is True and s["current"] is False  # moved venv: offer to re-enable
    a.enable()
    assert a.status()["current"] is True


def test_registry_failure_is_typed(tmp_path):
    a, reg, _ = mk(tmp_path)

    def boom(name, value):
        raise PermissionError("denied")

    reg.set = boom
    with pytest.raises(Exception) as ei:
        a.enable()
    assert getattr(ei.value, "code", "") == "PROVIDER_DOWN"
    assert a.audit.query(outcome="fail")[0]["action"] == "autostart.enable"


def test_api_requires_confirmation_flag_to_disable(tmp_path):
    a, reg, au = mk(tmp_path)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_autostart_api(a))
    c = TestClient(app)
    assert c.get("/api/autostart").json()["enabled"] is False
    assert c.put("/api/autostart", json={"value": True}).json()["enabled"] is True
    assert c.put("/api/autostart", json={"value": False}).json()["enabled"] is False


def test_real_winreg_roundtrip_with_throwaway_name():
    import sys
    if sys.platform != "win32":
        pytest.skip("windows only")
    from kai.autostart import WinRegistry
    r = WinRegistry()
    name = "KaiTestEntryDeleteMe"
    try:
        r.set(name, "cmd /c echo test")
        assert r.get(name) == "cmd /c echo test"
    finally:
        r.delete(name)
    assert r.get(name) is None


def test_tauri_app_exe_is_registered_instead_of_python(tmp_path, monkeypatch):
    app = tmp_path / "Kai.exe"
    app.write_text("x")
    monkeypatch.setenv("KAI_APP_EXE", str(app))
    reg = FakeReg()
    a = Autostart(reg, Audit(Store(tmp_path / "d.db")))
    a.enable()
    assert reg.vals["Kai"] == str(app) and "kai app" not in reg.vals["Kai"]
    assert a.status()["current"] is True
