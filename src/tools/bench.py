"""Benchmark local model tool-calling via ADK. Usage: python tools/bench.py [model] -> docs/decisions/bench-<model>.json"""
import json, sys, time
from pathlib import Path
from kai.config import load_config
from kai.manager import build_manager, run_agent

CALLS = []
def list_skills(query: str) -> list[dict]:
    """Return active skills matching the query."""
    CALLS.append("list_skills")
    return [{"name": "python-tdd", "description": "write python code test first with pytest"},
            {"name": "git-branch-task", "description": "create git branch per task"}]
def load_skill(name: str) -> str:
    """Return full SKILL.md for the named skill."""
    CALLS.append("load_skill")
    return "1. write failing test 2. make it pass 3. refactor"

PROMPTS = [
 "Add a fizzbuzz function to my python project with tests.", "Refactor the parser module in python, keep tests green.",
 "I need a new git branch for this bugfix task.", "Write python code test-first for a stack class.",
 "Fix failing pytest in utils.py.", "Set up an isolated branch before editing config files.",
 "Implement a python CSV reader using TDD.", "Add unit tests for the date helper in python.",
 "Prepare a branch per task for the login change.", "Write a python retry decorator with tests first."]

if __name__ == "__main__":
    cfg = load_config()
    if len(sys.argv) > 1:
        cfg = type(cfg)(**{**cfg.__dict__, "local_model": sys.argv[1]})
    res = []
    for p in PROMPTS:
        CALLS.clear(); t0 = time.time()
        try:
            text, called = run_agent(build_manager(cfg, [list_skills, load_skill]), p, timeout=600)
            ok = "list_skills" in called
            err = None
        except Exception as e:
            text, called, ok, err = "", [], False, str(e)[:200]
        res.append({"prompt": p, "called": called, "ok": ok, "secs": round(time.time() - t0, 1), "err": err})
        print(res[-1], flush=True)
    score = sum(r["ok"] for r in res)
    out = Path("docs/decisions") / f"bench-{cfg.local_model.replace(':','_')}.json"
    out.write_text(json.dumps({"model": cfg.local_model, "score": f"{score}/10", "runs": res}, indent=1), encoding="utf-8")
    print("SCORE", score, "/10")
