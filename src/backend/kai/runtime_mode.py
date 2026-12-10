"""Where the models run: ONE global switch instead of a model picker in every feature.

- `hybrid`      (default) local model for light work, Claude for heavy work (ADR-008 D1).
- `claude_only` no local AI at all: every call goes to the Claude CLI (the user's token plan). Embeddings are the one
                job Claude cannot do, so recall degrades to keyword search unless an embeddings endpoint is configured.
- `local_only`  nothing leaves the PC and nothing is spent; heavy work runs on the local model (images/vision still use Gemini if set up).

The gateway (`GatewayLLM`) reads the mode on every call, so a change applies at once, to chat, study, research,
blog, browser and background jobs alike. Features no longer carry their own engine picker.
"""
import sqlite3

SETTING = "runtime.mode"
MODES = {
    "hybrid": {"label": "Local + Claude", "hint": "Light work (routing, short answers, titles) runs free on this PC; planning, long writing and review go to Claude.", "spends": True, "needs_local": True},
    "claude_only": {"label": "Claude only", "hint": "No local AI needed. Every call goes to the Claude CLI and counts against your Claude plan. Nothing to download or keep running.", "spends": True, "needs_local": False},
    "local_only": {"label": "Local only (free)", "hint": "Nothing leaves this PC and nothing is spent. Heavy work runs on the local model, so long or hard jobs are lighter.", "spends": False, "needs_local": True},
}
DEFAULT = "hybrid"


def get_mode(store) -> str:
    try:
        m = store.get_setting(SETTING, DEFAULT)
    except (sqlite3.Error, OSError, ValueError):   # a settings read must never break a model call
        return DEFAULT
    return m if m in MODES else DEFAULT


def set_mode(store, mode: str) -> str:
    if mode not in MODES:
        raise ValueError("mode must be one of: " + ", ".join(MODES))
    store.set_setting(SETTING, mode)
    return mode


def remap_tier(mode: str, tier: str, *, gemini_ready: bool = True) -> str:
    """The tier a call really uses under `mode`. Gemini (images, vision) is a separate modality and is left alone when it exists."""
    if mode == "claude_only":
        if tier == "local":
            return "claude"
        if tier == "gemini" and not gemini_ready:
            return "claude"
    elif mode == "local_only":
        if tier == "claude":
            return "local"
    return tier


def effective_view_mode(store, view: str) -> str:
    """Answer layout is automatic now. `smart` adds a background model relayout, which would spend Claude tokens when
    Claude is the only model, so that mode uses the free rules layout instead. `off` stays off."""
    if view != "smart":
        return view
    try:
        return "rules" if get_mode(store) == "claude_only" else view
    except AttributeError:   # bare test stores have no settings
        return view
