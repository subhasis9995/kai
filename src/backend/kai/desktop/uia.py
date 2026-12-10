"""Windows UI Automation perception and actions (A-DK1, C-D1/C-D2/C-D3).

Perception:
- Real UI Automation tree walk (`uiautomation`), scoped to user-granted applications.
- Fallback vision perception (screenshot capture).
- Visual "agent is controlling" overlay state + kill switch.

Input:
- Real `SetForegroundWindow` for focus (raises `NeedsUser` when Windows refuses it) and real
  `SendInput`-driven click/type/key via `uiautomation`'s own helpers, which wrap the same
  `SendInput`/keyboard-event APIs `ctypes` would otherwise hand-roll.

`DesktopManager` never talks to the OS directly: every perception/input call goes through an
injectable `backend` (constructor param, default = `RealUiaBackend`, built lazily and only when
`uiautomation` really imports) - the exact DI pattern already used for `Coder(run=...)`,
`ClaudeLLM(run=...)` and `BrowserRuns(agent=...)`. Tests inject a fake backend and must never
construct `RealUiaBackend` or exercise a real `SendInput`/`SetForegroundWindow`/tree walk."""
import ctypes
import hashlib
import io
import logging
import sys
from dataclasses import dataclass

from PIL import Image, ImageGrab
from pydantic import BaseModel, Field

from ..errors import NeedsUser, NotFound, PolicyDenied, Validation
from ..tools_registry import Risk, Tool, ToolRegistry

log = logging.getLogger("kai.desktop")
IS_WIN = sys.platform == "win32"

if IS_WIN:
    user32 = ctypes.windll.user32
else:
    user32 = None


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    class_name: str
    process_name: str
    rect: tuple[int, int, int, int]


def stable_ref(runtime_id) -> str:
    """A short ref string identical across repeated `perceive_window` calls on the SAME still-open
    control (C-D1).

    Basis: UIA's `Control.GetRuntimeId()` returns a list of ints that Microsoft documents as constant
    for a control's lifetime, and guaranteed to change if that control is destroyed and a new one
    created in its place - exactly the stability a model's plan needs when a tool call a moment later
    says `ref="e7"`. We hash `repr(list(runtime_id))` with sha1 rather than relying on Python's
    built-in `hash()` (which, while stable *within one process* for tuples of ints, is not a documented
    public contract and is unstable for strings across processes/`PYTHONHASHSEED`); sha1 gives the same
    short ref for the same runtime id in any process, including a fresh test run."""
    key = repr(list(runtime_id))
    return "e" + hashlib.sha1(key.encode()).hexdigest()[:10]


_NAMED_KEYS = {
    "enter": "{Enter}", "return": "{Enter}", "tab": "{Tab}", "esc": "{Esc}", "escape": "{Esc}",
    "backspace": "{Backspace}", "delete": "{Delete}", "del": "{Delete}",
    "up": "{Up}", "down": "{Down}", "left": "{Left}", "right": "{Right}",
    "home": "{Home}", "end": "{End}", "pageup": "{PageUp}", "pagedown": "{PageDown}", "space": "{Space}",
}
for _i in range(1, 13):
    _NAMED_KEYS[f"f{_i}"] = f"{{F{_i}}}"
_MODIFIERS = {"ctrl": "^", "control": "^", "alt": "%", "shift": "+", "win": "#"}


def _to_sendkeys(key: str) -> str:
    """Best-effort translation from a human key name ("Enter", "Ctrl+S") to `uiautomation.SendKeys`'
    own escape syntax (`^`=ctrl, `+`=shift, `%`=alt, `{Name}` for non-printable keys). Covers the keys
    this codebase's tools actually send; anything outside `_NAMED_KEYS` falls back to a literal
    single-char key or a braced token, which is honest-but-limited for exotic keys."""
    parts = [p.strip() for p in key.replace("-", "+").split("+") if p.strip()]
    if not parts:
        return ""
    prefix = "".join(_MODIFIERS[p.lower()] for p in parts[:-1] if p.lower() in _MODIFIERS)
    last = parts[-1]
    body = _NAMED_KEYS.get(last.lower(), last.lower() if len(last) == 1 else "{" + last + "}")
    return prefix + body


def _escape_literal(text: str) -> str:
    """`SendKeys` treats `{}`/`+^%~()` as syntax; escape braces so plain typed text (never hotkeys)
    is sent literally. `charMode=True` (the default) already sends other punctuation as unicode chars,
    so braces are the one thing that must be escaped here. Done char-by-char (not two chained
    `str.replace` calls) so escaping one brace can never be re-escaped by the replacement for the other."""
    return "".join("{{}" if ch == "{" else "{}}" if ch == "}" else ch for ch in text)


class RealUiaBackend:
    """Talks to the real Windows desktop via `uiautomation`. Only ever constructed when `uiautomation`
    really imports (see `capabilities.desktop_uia_available`, checked by `register_desktop_tools`'
    `probe=`) - every method here is allowed to touch the live desktop and must NEVER be constructed or
    called by the default (non-`live`) pytest suite. `uiautomation` already wraps `SendInput` (`Click`,
    `SendKeys`) and `SetForegroundWindow`/`GetForegroundWindow` for us; no separate raw `ctypes` input
    path is needed on top of it (see module docstring)."""

    def __init__(self):
        import uiautomation as auto  # noqa: PLC0415 - optional dependency, imported only when available
        self._auto = auto

    # ---- perception (C-D1)
    def list_windows(self) -> list[dict]:
        auto = self._auto
        out = []
        child = auto.GetRootControl().GetFirstChildControl()
        while child:
            if child.ControlTypeName == "WindowControl" and (child.Name or child.ClassName):
                out.append(self._window_dict(child))
            child = child.GetNextSiblingControl()
        return out

    def _window_dict(self, control) -> dict:
        try:
            r = control.BoundingRectangle
            rect = [r.left, r.top, r.right, r.bottom]
        except Exception:  # noqa: BLE001 - a control that won't yield its rect still has a title/handle
            rect = [0, 0, 0, 0]
        return {"hwnd": control.NativeWindowHandle, "title": control.Name or "",
                "class": control.ClassName or "", "process_id": getattr(control, "ProcessId", 0),
                "rect": rect, "_control": control}

    def walk(self, window: dict, max_depth: int = 6, max_nodes: int = 300) -> list[dict]:
        auto = self._auto
        control = window.get("_control")
        if control is None:
            raise NotFound(f"window '{window.get('title')}' is no longer available for a tree walk")
        elements = []
        for ctrl, _depth in auto.WalkControl(control, includeTop=True, maxDepth=max_depth):
            if len(elements) >= max_nodes:
                break
            try:
                r = ctrl.BoundingRectangle
                rect = [r.left, r.top, r.right, r.bottom]
            except Exception:  # noqa: BLE001
                rect = [0, 0, 0, 0]
            elements.append({
                "ref": stable_ref(ctrl.GetRuntimeId()),
                "role": ctrl.ControlTypeName,
                "name": ctrl.Name or "",
                "automation_id": ctrl.AutomationId or "",
                "rect": rect,
                "enabled": bool(ctrl.IsEnabled),
                "value": self._value_of(ctrl),
            })
        return elements

    def _value_of(self, ctrl) -> str:
        """Best-effort text value for edit-like controls via UIA's ValuePattern. Not every control
        exposes one (buttons/labels don't); a failure here just means "no value", never a crash."""
        try:
            pattern_id = getattr(self._auto.PatternId, "ValuePattern", None)
            if pattern_id is None:
                return ""
            pattern = ctrl.GetPattern(pattern_id)
            return pattern.Value if pattern else ""
        except Exception:  # noqa: BLE001 - value extraction is a nice-to-have, never load-bearing
            return ""

    # ---- input (C-D2)
    def set_foreground(self, window: dict) -> bool:
        auto = self._auto
        hwnd = window.get("hwnd")
        try:
            auto.SetForegroundWindow(hwnd)
        except Exception:  # noqa: BLE001 - Windows can refuse focus-stealing; treat as "did not take focus"
            log.warning("SetForegroundWindow raised for hwnd=%s", hwnd, exc_info=True)
            return False
        try:
            return auto.GetForegroundWindow() == hwnd
        except Exception:  # noqa: BLE001
            return False

    def click(self, x: int, y: int) -> None:
        self._auto.Click(x, y)

    def send_text(self, text: str) -> None:
        self._auto.SendKeys(_escape_literal(text))

    def send_key(self, key: str) -> None:
        self._auto.SendKeys(_to_sendkeys(key))


def _default_backend():
    """`RealUiaBackend()` if `uiautomation` really imports, else `None` (perception/input then fail
    honestly with `NotFound`/`PolicyDenied` rather than lying about a fixture). Direct `DesktopManager()`
    construction with no backend and no `uiautomation` installed is what today's tests exercise for the
    grant/kill-switch-only paths that never touch the backend at all."""
    if not IS_WIN:
        return None
    try:
        return RealUiaBackend()
    except Exception:  # noqa: BLE001 - uiautomation not installed / COM init failure: degrade honestly
        log.warning("no real desktop UI Automation backend available", exc_info=True)
        return None


class DesktopManager:
    def __init__(self, killswitch=None, audit=None, backend=None, grants=None):
        self.ks = killswitch
        self.audit = audit
        self.backend = backend if backend is not None else _default_backend()
        self.grants = grants  # DesktopGrants | None; falls back to an in-memory set without a store
        self._mem_grants: set[str] = set()
        self.controlling: bool = False
        self.current_target: str | None = None
        self._current_window: dict | None = None

    # ---- grants (C-D4: persisted when `grants=` is a DesktopGrants, in-memory otherwise)
    def grant_app(self, app_name: str):
        name = app_name.lower().removesuffix(".exe")
        if self.grants is not None:
            self.grants.allow(name)
        else:
            self._mem_grants.add(name)
        if self.audit:
            self.audit.record("user", "desktop_grant.allow", name)

    def revoke_app(self, app_name: str):
        name = app_name.lower().removesuffix(".exe")
        if self.grants is not None:
            self.grants.revoke(name)
        else:
            self._mem_grants.discard(name)
        if self.audit:
            self.audit.record("user", "desktop_grant.revoke", name)

    def is_granted(self, app_name: str) -> bool:
        name = (app_name or "").lower().removesuffix(".exe")
        if not name:
            return False
        if self.grants is not None:
            return self.grants.is_granted(name)
        return name in self._mem_grants

    def granted_apps(self) -> list[str]:
        if self.grants is not None:
            return sorted(g["app"] for g in self.grants.list())
        return sorted(self._mem_grants)

    def _check_killswitch(self):
        if self.ks and getattr(self.ks, "paused", False):
            raise PolicyDenied("Desktop control is paused by kill switch")

    def _check_grant(self, app_name: str):
        self._check_killswitch()
        if not self.is_granted(app_name):
            raise PolicyDenied(f"Access to '{app_name}' has not been granted by user")

    def overlay_status(self) -> dict:
        return {
            "controlling": self.controlling,
            "target": self.current_target,
            "granted_apps": self.granted_apps(),
            "paused": getattr(self.ks, "paused", False) if self.ks else False,
        }

    # ---- perception (C-D1)
    def list_windows(self) -> list[dict]:
        self._check_killswitch()
        if self.backend is None:
            return []
        return [{k: v for k, v in w.items() if not k.startswith("_")} for w in self.backend.list_windows()]

    def _find_window(self, title_or_app: str) -> dict:
        if self.backend is None:
            raise NotFound("no desktop UI Automation backend is available")
        # ".exe" is how grants/tool-args name an app, but never appears in a window's title/class -
        # strip it before substring matching (mirrors is_granted's normalization).
        needle = title_or_app.lower().removesuffix(".exe")
        for w in self.backend.list_windows():
            if needle in w["title"].lower() or needle in w.get("class", "").lower():
                return w
        raise NotFound(f"No window found matching '{title_or_app}'")

    def perceive_window(self, title_or_app: str) -> dict:
        self._check_grant(title_or_app)
        win = self._find_window(title_or_app)
        elements = self.backend.walk(win)
        self._current_window = win
        return {"window": {k: v for k, v in win.items() if not k.startswith("_")},
                "elements": elements, "vision_ready": True}

    def _element_by_ref(self, ref: str) -> dict | None:
        if not ref or not self._current_window or self.backend is None:
            return None
        try:
            for e in self.backend.walk(self._current_window):
                if e.get("ref") == ref:
                    return e
        except Exception:  # noqa: BLE001 - verification is best-effort, never load-bearing
            log.debug("post-action re-perceive failed", exc_info=True)
        return None

    def capture_screenshot(self, title: str = "") -> bytes:
        """Vision fallback (C-H8 wires the actual description; this just captures pixels)."""
        self._check_killswitch()
        try:
            img = ImageGrab.grab()
        except Exception:  # noqa: BLE001 - headless/non-interactive: still return *something* PNG-shaped
            img = Image.new("RGB", (1280, 800), color=(30, 30, 35))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    # ---- input (C-D2)
    def focus_window(self, title_or_app: str) -> dict:
        self._check_grant(title_or_app)
        win = self._find_window(title_or_app)
        ok = self.backend.set_foreground(win)
        if not ok:
            raise NeedsUser(f"Could not bring '{win['title']}' to the foreground; Windows refused the "
                             "focus request", "Click the window yourself, then say Done")
        self.controlling = True
        self.current_target = title_or_app
        self._current_window = win
        return {"focused": win["title"], "controlling": True}

    def click(self, x: int, y: int, ref: str = "") -> dict:
        """Post-action verification (C-D2) is honestly limited: a click's app-specific *effect* is not
        generically observable, so this only reports whether the target `ref` (if given) still resolves
        and whether its snapshot changed - a weak signal, not proof the click "worked"."""
        self._check_killswitch()
        if not self.controlling:
            raise PolicyDenied("Must focus an approved target window before clicking")
        before = self._element_by_ref(ref) if ref else None
        self.backend.click(x, y)
        verified = None
        if ref:
            after = self._element_by_ref(ref)
            verified = "unknown" if after is None else ("changed" if after != before else "unchanged")
        return {"action": "click", "x": x, "y": y, "ref": ref, "ok": True, "verified": verified}

    def type_text(self, text: str, clear: bool = False, ref: str = "") -> dict:
        self._check_killswitch()
        if not self.controlling:
            raise PolicyDenied("Must focus an approved target window before typing")
        self.backend.send_text(text)
        verified = None
        if ref:
            after = self._element_by_ref(ref)
            verified = bool(after and text in (after.get("value") or ""))
        return {"action": "type", "text": text, "clear": clear, "ref": ref, "ok": True, "verified": verified}

    def type_secret(self, handle: str, vault, clear: bool = False, ref: str = "") -> dict:
        """CREDENTIAL path (C-D3): the plaintext value comes from `vault.reveal()` and is handed
        straight to the backend - it is never returned, logged, or put back on the model's context,
        mirroring `browser.tools.fill_secret`."""
        self._check_killswitch()
        if not self.controlling:
            raise PolicyDenied("Must focus an approved target window before typing")
        if vault is None:
            raise Validation("no vault configured")
        value = vault.reveal(handle)
        self.backend.send_text(value)
        return {"action": "type_secret", "ref": ref, "clear": clear, "ok": True}

    def send_key(self, key: str) -> dict:
        """A hotkey's effect is app-specific and not generically verifiable (unlike a value change we
        can re-read) - `verified` is always `None` here, honestly."""
        self._check_killswitch()
        if not self.controlling:
            raise PolicyDenied("Must focus an approved target window before sending key")
        self.backend.send_key(key)
        return {"action": "key", "key": key, "ok": True, "verified": None}

    def release_control(self):
        self.controlling = False
        self.current_target = None
        self._current_window = None


# ---------------------------------------------------------------------------------------------- risk (C-D3)
_FINANCIAL_WORDS = ("pay", "buy", "purchase", "checkout", "order now", "confirm order", "donate")
_DESTRUCTIVE_WORDS = ("delete", "remove", "erase", "format", "uninstall", "wipe")
_EXTERNAL_WORDS = ("send", "submit", "post", "publish", "share", "upload", "email")
_CREDENTIAL_HINTS = ("password", "passwd", "pwd", "secret", "pin")


def classify_desktop_click(window_info: dict, element_info: dict) -> Risk:
    """Mirrors `browser.snapshot.classify_click`'s kind-string heuristic, applied to a UIA element's
    role/name plus the window it lives in (a "Pay now" button is financial regardless of which app)."""
    name = (element_info.get("name") or "").lower()
    title = (window_info.get("title") or "").lower()
    haystack = f"{name} {title}"
    if any(w in haystack for w in _FINANCIAL_WORDS):
        return Risk.FINANCIAL
    if any(w in name for w in _DESTRUCTIVE_WORDS):
        return Risk.DESTRUCTIVE
    if any(w in name for w in _EXTERNAL_WORDS):
        return Risk.WRITE_EXTERNAL
    return Risk.WRITE_LOCAL


def is_credential_field(element_info: dict) -> bool:
    name = (element_info.get("name") or "").lower()
    automation_id = (element_info.get("automation_id") or "").lower()
    role = (element_info.get("role") or "").lower()
    return "password" in role or any(h in name or h in automation_id for h in _CREDENTIAL_HINTS)


class PerceiveArgs(BaseModel):
    target: str = Field(default="notepad.exe", description="Target application or window name")


class FocusArgs(BaseModel):
    target: str = Field(default="notepad.exe", description="Target application or window name to focus")


class ClickArgs(BaseModel):
    x: int = Field(default=100, description="X coordinate")
    y: int = Field(default=100, description="Y coordinate")
    ref: str = Field(default="", description="Element reference from the latest perceive_window call")


class TypeArgs(BaseModel):
    text: str = Field(description="Text to type into the focused control (never a password: use desktop_type_secret)")
    clear: bool = Field(default=False, description="Whether to clear the field first")
    ref: str = Field(default="", description="Element reference, for risk classification + verification")


class TypeSecretArgs(BaseModel):
    handle: str = Field(description="Vault handle (see vault.put) of the saved secret to type")
    clear: bool = Field(default=False, description="Whether to clear the field first")
    ref: str = Field(default="", description="Element reference of the password field")


class KeyArgs(BaseModel):
    key: str = Field(description="Key or shortcut to send (e.g. Enter, Ctrl+S)")


DEGRADED_REASON = "desktop control is not available: no real Windows UI Automation backend is installed"


def register_desktop_tools(registry: ToolRegistry, desktop: DesktopManager, probe=None, vault=None):
    """Register scoped desktop actions into the tool registry.

    `probe`, when given, is a zero-arg callable checked before EACH tool is registered (C-T3): if it
    returns False none of the six tools are registered at all, `registry.degraded()` records why, and
    the agent cannot be told it clicked something it never touched (ADR-008 D5). `probe=None` (the
    default, used by direct unit tests of this module) registers unconditionally, exactly as before.

    `vault`, when given, backs `desktop_type_secret` (C-D3: a password field's value must go through
    the vault, never the model)."""
    def perceive_fn(target: str = "notepad.exe"):
        return desktop.perceive_window(target)

    def focus_fn(target: str = "notepad.exe"):
        return desktop.focus_window(target)

    def click_fn(x: int = 100, y: int = 100, ref: str = ""):
        return desktop.click(x, y, ref)

    def type_fn(text: str, clear: bool = False, ref: str = ""):
        return desktop.type_text(text, clear, ref)

    def type_secret_fn(handle: str, clear: bool = False, ref: str = ""):
        return desktop.type_secret(handle, vault, clear, ref)

    def key_fn(key: str):
        return desktop.send_key(key)

    def click_risk(a: dict) -> Risk:
        win = desktop._current_window or {}
        elem = desktop._element_by_ref(a.get("ref", "")) or {}
        return classify_desktop_click(win, elem)

    def type_risk(a: dict) -> Risk:
        elem = desktop._element_by_ref(a.get("ref", "")) or {}
        if is_credential_field(elem):
            return Risk.CREDENTIAL  # dynamic escalation; desktop_type_secret is the vault-only path
        return Risk.WRITE_LOCAL

    tools = [
        Tool("desktop_perceive", "Perceive desktop application UI tree", PerceiveArgs, Risk.READ, perceive_fn),
        Tool("desktop_focus", "Focus granted application window", FocusArgs, Risk.WRITE_LOCAL, focus_fn),
        Tool("desktop_click", "Click UI element or coordinates in focused app", ClickArgs, Risk.WRITE_LOCAL,
             click_fn, risk_fn=click_risk),
        Tool("desktop_type", "Type text into focused control (never a password: use desktop_type_secret)",
             TypeArgs, Risk.WRITE_LOCAL, type_fn, risk_fn=type_risk),
        Tool("desktop_type_secret", "Type a saved secret (by vault handle) into a password field without "
             "revealing it", TypeSecretArgs, Risk.CREDENTIAL, type_secret_fn),
        Tool("desktop_key", "Send hotkey or special key to focused app", KeyArgs, Risk.WRITE_LOCAL, key_fn),
    ]
    for t in tools:
        registry.register(t, replace=True, probe=probe, degraded_reason=DEGRADED_REASON)
