"""C-T3: capability probes gate registration of tools that cannot really act (ADR-008 D5)."""
import httpx

from kai import capabilities


def test_desktop_uia_available_returns_a_bool():
    # environment-dependent (no uiautomation/comtypes dependency yet - see PC-31); must not crash either way
    assert isinstance(capabilities.desktop_uia_available(), bool)


def test_comfyui_reachable_false_when_nothing_listens():
    assert capabilities.comfyui_reachable("http://127.0.0.1:1") is False


def test_comfyui_reachable_true_when_endpoint_answers(monkeypatch):
    def fake_get(url, timeout=0.5):
        assert url.endswith("/system_stats")
        return httpx.Response(200)
    monkeypatch.setattr(capabilities.httpx, "get", fake_get)
    assert capabilities.comfyui_reachable("http://127.0.0.1:8188") is True


def test_comfyui_reachable_false_on_server_error(monkeypatch):
    monkeypatch.setattr(capabilities.httpx, "get", lambda url, timeout=0.5: httpx.Response(500))
    assert capabilities.comfyui_reachable("http://127.0.0.1:8188") is False


def test_gemini_image_available_is_honestly_false_until_pc24_pc29():
    assert capabilities.gemini_image_available(cfg=object()) is False


def test_image_backend_available_false_with_no_backend(monkeypatch):
    monkeypatch.setattr(capabilities, "comfyui_reachable", lambda endpoint, timeout=0.5: False)
    monkeypatch.setattr(capabilities, "gemini_image_available", lambda cfg: False)
    assert capabilities.image_backend_available(cfg=object()) is False


def test_image_backend_available_true_if_either_backend_is_up(monkeypatch):
    monkeypatch.setattr(capabilities, "comfyui_reachable", lambda endpoint, timeout=0.5: True)
    monkeypatch.setattr(capabilities, "gemini_image_available", lambda cfg: False)
    assert capabilities.image_backend_available(cfg=object()) is True
