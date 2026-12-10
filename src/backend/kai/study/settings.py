"""Study settings (PST-01 / ST-3.8): stored in the shared `setting` table under `study.*`, read with safe defaults and hard caps."""
DEFAULTS = {
    "study.enabled": True,
    "study.budget_usd": 3.0,          # hard cap for one course; the pipeline stops cleanly and ships a partial course
    "study.confirm_usd": 1.5,         # an estimate above this asks the user before starting
    "study.max_lessons": 24,
    "study.concurrency": 2,           # lessons written at the same time
    "study.images": False,            # off until the image pipeline is live-tested (PST-43)
    "study.default_mode": "",
    "study.default_level": "",
    "study.default_engine": "auto",   # auto = Claude with local fallback | claude = Claude only, deeper research | local = free, on this machine
}
FLOOR = {"study.concurrency": 1, "study.max_lessons": 1}
HARD = {"study.budget_usd": 20.0, "study.max_lessons": 60, "study.concurrency": 4}
# Rough price of one model call by stage (USD), used for the estimate before a course starts. Real spend comes from the ledger.
PRICE = {"scope": 0.0, "research": 0.15, "curriculum": 0.08, "lesson": 0.07, "practice": 0.05, "image": 0.04}


def get(store, key: str):
    """One setting with its default; numbers are clamped to the hard cap and fall back to the default when malformed."""
    default = DEFAULTS[key]
    try:
        v = store.get_setting(key, default)
    except Exception:  # noqa: BLE001 - a broken settings table must not stop a course from being read
        return default
    if isinstance(default, bool):
        return bool(v)
    if isinstance(default, (int, float)):
        try:
            v = float(v)
        except (TypeError, ValueError):
            return default
        v = max(float(FLOOR.get(key, 0.0)), v)
        if key in HARD:
            v = min(v, HARD[key])
        return int(v) if isinstance(default, int) else v
    return v if isinstance(v, str) else default


def estimate_usd(lessons: int, modules: int, with_images: bool = False, images: int = 0) -> float:
    """Cost estimate for a course of `lessons` lessons in `modules` modules (research + curriculum + lessons + practice [+ images])."""
    total = PRICE["research"] + PRICE["curriculum"] + lessons * PRICE["lesson"] + modules * PRICE["practice"]
    if with_images:
        total += images * PRICE["image"]
    return round(total, 2)
