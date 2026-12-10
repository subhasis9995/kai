"""Fake UIA backend for desktop tests (PC-31/32/33). Never touches a real window/SendInput/SetForegroundWindow -
implements the exact same shape as `kai.desktop.uia.RealUiaBackend` so `DesktopManager` cannot tell the
difference, per the project's existing injectable-backend DI pattern (`Coder(run=...)`, `ClaudeLLM(run=...)`).

Not a `test_*.py` file on purpose: it is a shared fixture module, not a suite pytest should collect itself."""


class FakeUiaBackend:
    def __init__(self, windows, foreground_ok=True, on_click=None, on_send_text=None, on_send_key=None):
        """`windows`: list of dicts each shaped like a real window (`hwnd`, `title`, `class`, `rect`) plus
        an `elements` list (the recorded tree for that window - the fake's `walk()` return value).
        `on_click(backend, x, y)` / `on_send_text(backend, text)` / `on_send_key(backend, key)`, if given,
        let a test mutate `self.windows[...]["elements"]` in place to simulate an action's effect, so
        `DesktopManager`'s post-action re-perceive (C-D2) has something real to observe."""
        self.windows = windows
        self.foreground_ok = foreground_ok
        self.clicks: list[tuple[int, int]] = []
        self.typed: list[str] = []
        self.keys: list[str] = []
        self.foreground_hwnd = None
        self._on_click, self._on_send_text, self._on_send_key = on_click, on_send_text, on_send_key

    def list_windows(self):
        return [{k: v for k, v in w.items() if k != "elements"} for w in self.windows]

    def walk(self, window, max_depth=6, max_nodes=300):
        for w in self.windows:
            if w["hwnd"] == window["hwnd"]:
                return [dict(e) for e in w.get("elements", [])]
        return []

    def set_foreground(self, window):
        if self.foreground_ok:
            self.foreground_hwnd = window["hwnd"]
        return self.foreground_ok

    def click(self, x, y):
        self.clicks.append((x, y))
        if self._on_click:
            self._on_click(self, x, y)

    def send_text(self, text):
        self.typed.append(text)
        if self._on_send_text:
            self._on_send_text(self, text)

    def send_key(self, key):
        self.keys.append(key)
        if self._on_send_key:
            self._on_send_key(self, key)


def notepad_fixture():
    """A hand-authored recorded-tree fixture mirroring `uiautomation`'s real control/property shape
    (ControlTypeName, Name, AutomationId, BoundingRectangle, IsEnabled, GetRuntimeId(), ValuePattern.Value)
    for a plain Notepad window - see the module docstring in `tests/test_uia_tree.py` for why this is
    hand-authored rather than live-captured."""
    return [{
        "hwnd": 1001, "title": "Untitled - Notepad", "class": "Notepad", "process_id": 4242,
        "rect": [0, 0, 800, 600],
        "elements": [
            {"ref": "e_win", "role": "WindowControl", "name": "Untitled - Notepad", "automation_id": "",
             "rect": [0, 0, 800, 600], "enabled": True, "value": ""},
            {"ref": "e_edit", "role": "EditControl", "name": "Text Editor", "automation_id": "15",
             "rect": [10, 50, 780, 500], "enabled": True, "value": ""},
            {"ref": "e_file", "role": "MenuItemControl", "name": "File", "automation_id": "",
             "rect": [10, 10, 50, 30], "enabled": True, "value": ""},
            {"ref": "e_edit_menu", "role": "MenuItemControl", "name": "Edit", "automation_id": "",
             "rect": [55, 10, 95, 30], "enabled": True, "value": ""},
        ],
    }]
