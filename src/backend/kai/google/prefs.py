"""Per-mailbox preferences (`mail.account_prefs`) and account-namespaced key helpers (MB-1.2, MB-3.2, MB-3.3)."""
from ..errors import Validation

ACCESS_LEVELS = ("off", "read", "draft", "send")
_ACCESS_RANK = {lvl: i for i, lvl in enumerate(ACCESS_LEVELS)}

DEFAULT_PREFS: dict = {
    "label": "",
    "color": "",
    "agent_access": "send",
    "triage_enabled": True,
    "is_default_sender": False,
}


def is_namespaced_key(key: str) -> bool:
    """Return True if *key* already carries an account prefix (``google:...`` or ``imap:...``)."""
    return bool(key) and key.startswith(("google:", "imap:"))


def namespace_key(account_id: str, item_id: str) -> str:
    """Prefix *item_id* with *account_id* unless it is already namespaced or *account_id* is empty."""
    s = str(item_id or "")
    if not account_id or not s:
        return s
    if s.startswith(f"{account_id}:") or is_namespaced_key(s):
        return s
    return f"{account_id}:{s}"


def normalize_prefs(raw: dict | None) -> dict:
    """Merge *raw* account prefs with defaults."""
    out = dict(DEFAULT_PREFS)
    if not isinstance(raw, dict):
        return out
    if "label" in raw:
        out["label"] = str(raw["label"] or "")
    if "color" in raw:
        out["color"] = str(raw["color"] or "")
    if "agent_access" in raw:
        acc = "send" if raw["agent_access"] == "send-with-approval" else str(raw["agent_access"] or "send")
        out["agent_access"] = acc if acc in _ACCESS_RANK else "send"
    if "triage_enabled" in raw:
        out["triage_enabled"] = bool(raw["triage_enabled"])
    if "is_default_sender" in raw:
        out["is_default_sender"] = bool(raw["is_default_sender"])
    return out


def validate_prefs_patch(patch: dict) -> dict:
    """Validate and normalize a partial prefs update dict."""
    if not isinstance(patch, dict):
        raise Validation("prefs patch must be an object")
    out: dict = {}
    if "label" in patch:
        out["label"] = str(patch["label"] or "").strip()[:40]
    if "color" in patch:
        out["color"] = str(patch["color"] or "").strip()[:24]
    if "agent_access" in patch:
        acc = "send" if patch["agent_access"] == "send-with-approval" else str(patch["agent_access"] or "")
        if acc not in _ACCESS_RANK:
            raise Validation(f"agent_access must be one of {ACCESS_LEVELS}")
        out["agent_access"] = acc
    if "triage_enabled" in patch:
        out["triage_enabled"] = bool(patch["triage_enabled"])
    if "is_default_sender" in patch:
        out["is_default_sender"] = bool(patch["is_default_sender"])
    return out


def can_access(prefs: dict, required: str) -> bool:
    """Return True if *prefs['agent_access']* meets or exceeds *required*."""
    cur = normalize_prefs(prefs)["agent_access"]
    return _ACCESS_RANK.get(cur, 0) >= _ACCESS_RANK[required]


def _dedupe_tail(items: list[str], limit: int = 500) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out[-limit:]


def migrate_mail_keys(st, account_id: str) -> dict:
    """One-time idempotent migration that namespaces legacy ``automation.mail_seen`` and ``mail.dismissed`` keys."""
    seen_raw = st.get_setting("automation.mail_seen")
    dismissed_raw = st.get_setting("mail.dismissed")
    if st.get_setting("mail.keys_migrated_v1"):
        return {
            "migrated": False,
            "seen": list(seen_raw or []),
            "dismissed": list(dismissed_raw or []),
        }

    seen_list = [str(x) for x in (seen_raw or []) if x]
    dismissed_list = [str(x) for x in (dismissed_raw or []) if x]
    has_legacy = any(not is_namespaced_key(x) for x in (*seen_list, *dismissed_list))

    if not account_id:
        if not has_legacy:
            st.set_setting("mail.keys_migrated_v1", True)
        return {"migrated": False, "seen": seen_list, "dismissed": dismissed_list}

    new_seen = _dedupe_tail([namespace_key(account_id, x) for x in seen_list])
    new_dismissed = _dedupe_tail([namespace_key(account_id, x) for x in dismissed_list])
    if seen_raw is not None:
        st.set_setting("automation.mail_seen", new_seen)
    if dismissed_raw is not None:
        st.set_setting("mail.dismissed", new_dismissed)
    st.set_setting("mail.keys_migrated_v1", True)
    return {"migrated": True, "seen": new_seen, "dismissed": new_dismissed}
