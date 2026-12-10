"""Bind rule: an unguarded API is only allowed on loopback; the UI can read the security state."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.security import InsecureBind, ensure_bind_token, is_loopback, make_security_api, security_status


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1", "[::1]", "127.0.0.5"])
def test_loopback_hosts(host):
    assert is_loopback(host)


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.10", "kai.example.com", ""])
def test_non_loopback_hosts(host):
    assert not is_loopback(host)


def test_loopback_without_token_stays_open(tmp_path):
    assert ensure_bind_token("127.0.0.1", None, tmp_path) is None
    assert not (tmp_path / "runtime" / "api_token").exists()


def test_configured_token_is_kept(tmp_path):
    assert ensure_bind_token("0.0.0.0", "given", tmp_path) == "given"


def test_non_loopback_without_token_refuses_when_auto_off(tmp_path):
    with pytest.raises(InsecureBind, match="KAI_TOKEN"):
        ensure_bind_token("0.0.0.0", None, tmp_path, auto=False)


def test_non_loopback_without_token_generates_and_reuses_one(tmp_path, capsys):
    tok = ensure_bind_token("0.0.0.0", "", tmp_path)
    path = tmp_path / "runtime" / "api_token"
    assert tok and len(tok) > 20 and path.read_text(encoding="utf-8") == tok
    err = capsys.readouterr().err
    assert str(path) in err and tok not in err            # where it is, never the secret itself
    assert ensure_bind_token("192.168.1.10", None, tmp_path) == tok


def test_security_status_levels():
    assert security_status("127.0.0.1", "t")["level"] == "ok"
    s = security_status("127.0.0.1", "")
    assert s["level"] == "notice" and s["loopback"] and not s["token_required"]
    s = security_status("0.0.0.0", "")
    assert s["level"] == "danger" and "network" in s["warning"]


def test_security_endpoint_reads_env(monkeypatch):
    monkeypatch.setenv("KAI_BIND_HOST", "0.0.0.0")
    monkeypatch.setenv("KAI_TOKEN", "abc")
    app = FastAPI()
    app.include_router(make_security_api())
    body = TestClient(app).get("/api/health/security").json()
    assert body == {"host": "0.0.0.0", "loopback": False, "token_required": True, "level": "ok", "warning": None}
