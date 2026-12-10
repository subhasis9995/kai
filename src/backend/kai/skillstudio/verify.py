"""PSK-17: the verification report, bound to the exact SKILL.md text it was made for.

`verification.json` sits next to the skill (or in `pending/` for a staged edit) and records what passed. Activation asks `check()`: the
report must say passed AND its hash must equal the hash of the text about to go live, so an edit after the trial can never ride on it."""
import datetime
import hashlib
import json

from ..skills import SkillLibrary

STUDIO_SOURCE = "studio"   # meta.json `source` of a skill made by Skill Studio: only these need a verification report to go live


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_report(text: str, lint, review, routing, trial, *, rounds: int = 0) -> dict:
    """A JSON-safe summary of every check. `passed` is the AND of lint, review, routing and the trial."""
    checks = {
        "lint": {"ok": lint.ok, "max_risk": lint.max_risk, "findings": [{"level": f.level, "code": f.code, "message": f.message} for f in lint.findings]},
        "review": ({"ok": review.passed, "verdict": review.verdict, "unmet": review.unmet_requirements, "ambiguities": review.ambiguities,
                    "risky_steps": review.risky_steps, "error": review.error} if review is not None else {"ok": False, "skipped": True}),
        "routing": {"ok": routing.ok, "positives": f"{routing.positives_passed}/{len(routing.positives)}",
                    "negatives": f"{routing.negatives_passed}/{len(routing.negatives)}", "regressions": len(routing.regressions), "probes": routing.probes,
                    "failures": routing.failures()},
        "trial": {"ok": trial.ok, "status": trial.status, "final": trial.final[:500],
                  "steps": trial.steps, "checks": [{"spec": c.spec, "ok": c.ok, "detail": c.detail} for c in trial.checks],
                  "python": trial.python, "error": trial.error},
    }
    return {"hash": text_hash(text), "created_at": datetime.datetime.now(datetime.UTC).isoformat(), "rounds": rounds,
            "passed": all(c["ok"] for c in checks.values()), **checks}


def _path(lib: SkillLibrary, name: str, pending: bool):
    d = lib._dir(name)   # validates the name (no traversal) and that the skill exists
    return (d / "pending" if pending else d) / "verification.json"


def save_report(lib: SkillLibrary, name: str, report: dict, *, pending: bool = False) -> None:
    p = _path(lib, name, pending)
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(report, indent=2), encoding="utf-8")


def load_report(lib: SkillLibrary, name: str, *, pending: bool = False) -> dict | None:
    p = _path(lib, name, pending)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def check(lib: SkillLibrary, name: str, *, pending: bool = False) -> tuple[bool, str]:
    """(ok, reason): is the text that would go live exactly the text that passed every check?"""
    text = lib.pending_text(name) if pending else lib.read_skill(name)
    if text is None:
        return False, "there is no staged change to activate"
    rep = load_report(lib, name, pending=pending)
    if rep is None:
        return False, "this skill has not been verified"
    if rep.get("hash") != text_hash(text):
        return False, "the skill was changed after it was verified; verify it again"
    if not rep.get("passed"):
        return False, "the skill did not pass every check"
    return True, ""
