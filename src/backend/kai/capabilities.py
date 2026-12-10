"""Capability probes (C-T3): cheap, side-effect-free availability checks that gate registration of
tools whose backend may not really be there. A probe returning False means the tool is skipped
entirely at registration time (ADR-008 D5) - a tool that cannot really act must never report
success. See `ToolRegistry.register(probe=...)`.
"""
import importlib.util
import logging

import httpx

log = logging.getLogger("kai.capabilities")


def desktop_uia_available() -> bool:
    """A real Windows UI Automation backend is importable (neither is a project dependency yet -
    see PC-31; today this is honestly False everywhere)."""
    return importlib.util.find_spec("uiautomation") is not None or importlib.util.find_spec("comtypes") is not None


def comfyui_reachable(endpoint: str, timeout: float = 0.5) -> bool:
    """A local ComfyUI/SD.cpp image endpoint answers."""
    try:
        r = httpx.get(endpoint.rstrip("/") + "/system_stats", timeout=timeout)
        return r.status_code < 500
    except Exception:  # noqa: BLE001 - unreachable/misconfigured endpoint: not available, not a crash
        return False


def gemini_image_available(cfg) -> bool:
    """A Gemini image-generation path is wired up. Honestly False until PC-24 (GeminiLLM tier) and
    PC-29 (image generation actually calling it) land - a placeholder must never resolve True."""
    return False


def image_backend_available(cfg, endpoint: str = "http://127.0.0.1:8188") -> bool:
    """Any real image-generation backend is available: local ComfyUI/SD.cpp, or the Gemini tier."""
    return comfyui_reachable(endpoint) or gemini_image_available(cfg)
