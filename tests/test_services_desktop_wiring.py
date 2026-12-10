"""C-T3 / ADR-008 D5: desktop control and image generation are wired into the live app for the
first time, but strictly behind capability probes - a backend that is not really there must never
be offered as a working tool."""
from types import SimpleNamespace

from kai import capabilities, services
from kai.store import Store
from kai.tools_registry import ToolRegistry
from kai.vault import MemoryBackend, Vault


def _svc(tmp_path):
    hands = SimpleNamespace(registry=ToolRegistry(), killswitch=None, vault=Vault(MemoryBackend()))
    # PC-34: DesktopGrants persists into svc.st (a real Store), not the in-memory set anymore.
    svc = SimpleNamespace(hands=hands, audit=None, ledger=None, st=Store(str(tmp_path / "store.db")))
    cfg = SimpleNamespace(home=tmp_path)
    return svc, cfg


def test_desktop_and_imagegen_register_nothing_without_real_backends(tmp_path, monkeypatch):
    monkeypatch.setattr(capabilities, "desktop_uia_available", lambda: False)
    monkeypatch.setattr(capabilities, "image_backend_available", lambda cfg, **k: False)
    svc, cfg = _svc(tmp_path)

    services._build_desktop_hands(svc, cfg)

    assert svc.desktop is not None       # the manager/service objects exist
    assert svc.imagegen is not None
    reg = svc.hands.registry
    for name in ("desktop_perceive", "desktop_focus", "desktop_click", "desktop_type", "desktop_key", "image_generate"):
        assert not reg.has(name), f"{name} must not be registered without a real backend"
    degraded = reg.degraded()
    assert "desktop_click" in degraded and "no real Windows UI Automation backend" in degraded["desktop_click"]
    assert "image_generate" in degraded and "not configured" in degraded["image_generate"]


def test_desktop_registers_when_uia_backend_is_available(tmp_path, monkeypatch):
    monkeypatch.setattr(capabilities, "desktop_uia_available", lambda: True)
    monkeypatch.setattr(capabilities, "image_backend_available", lambda cfg, **k: False)
    svc, cfg = _svc(tmp_path)

    services._build_desktop_hands(svc, cfg)

    reg = svc.hands.registry
    for name in ("desktop_perceive", "desktop_focus", "desktop_click", "desktop_type", "desktop_key"):
        assert reg.has(name)
    assert not reg.has("image_generate")


def test_imagegen_registers_when_image_backend_is_available(tmp_path, monkeypatch):
    monkeypatch.setattr(capabilities, "desktop_uia_available", lambda: False)
    monkeypatch.setattr(capabilities, "image_backend_available", lambda cfg, **k: True)
    svc, cfg = _svc(tmp_path)

    services._build_desktop_hands(svc, cfg)

    assert svc.hands.registry.has("image_generate")
    assert not svc.hands.registry.has("desktop_click")
