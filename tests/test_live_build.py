"""LIVE acceptance for the BMAD build job (PBD-30). Opt-in: `KAI_LIVE_BUILD=1 pytest -m live tests/test_live_build.py -s`.

Spends REAL money on the user's Claude subscription/API: a small app costs roughly 3 to 6 USD (planning about 0.8, each story
about 0.9, verify a little more); the caps below stop it at 8 USD. Needs `claude`, `node` (npx), `uv` and `git` on PATH and
network access (BMAD is installed with npx). Works in a scratch folder under pytest's tmp dir, never in a real project, and never
pushes. Prints results for docs/eval/ACCEPTANCE.md."""
import os

import pytest

from kai.build.deliver import DELIVERY
from kai.build.runner import ClaudeRunner
from kai.build.service import BuildService
from kai.config import load_config
from kai.store import Store
from kai.usage import Ledger

pytestmark = pytest.mark.live
if os.environ.get("KAI_LIVE_BUILD") != "1":
    pytest.skip("set KAI_LIVE_BUILD=1 to run a real BMAD build (costs money)", allow_module_level=True)

IDEA = "A command line todo tool in Python: add, list, done and delete tasks, stored in a local JSON file, with tests."


@pytest.fixture
def live(tmp_path):
    root = tmp_path / "projects"
    root.mkdir()
    st = Store(tmp_path / "b.db")
    st.set_setting("delegate.roots", [str(root)])
    runner = ClaudeRunner(load_config(), st, ledger=Ledger(st))
    if missing := runner.missing():
        pytest.skip(f"missing tools: {', '.join(missing)}")
    svc = BuildService(st, runner, preflight=runner.missing)
    return svc, st, root


async def drive(svc, jid, approvals=8):
    """Play the human: approve every gate (the first one with a change request, to prove the loop), stop at anything else."""
    j = await svc.wait(jid)
    for n in range(approvals):
        if j["status"] != "awaiting_approval":
            break
        if n == 0:
            await svc.request_changes(jid, "Keep it very small: no more than 3 stories in total.")
        else:
            await svc.approve(jid)
        j = await svc.wait(jid)
    return j


async def test_a_small_app_goes_from_idea_to_a_delivered_branch(live):
    svc, st, root = live
    svc.set_settings(budget_usd=8, run_usd=4, wall_minutes=90)
    jid = await svc.start(IDEA, str(root / "todo"), session="live")
    j = await drive(svc, jid)
    spent = st.conn.execute("select coalesce(sum(cost_usd),0) from usage where feature='build'").fetchone()[0]
    s = j["flags"].get("summary", {})
    print(f"\nPBD-30 full: status={j['status']} phase={j['phase']} cost=${j['cost']:.2f} ledger=${spent:.2f} "
          f"stories={s.get('done')}/{s.get('stories')} branch={s.get('branch')} run={s.get('run')} error={j['error']!r}")
    assert j["status"] == "done", j["error"]
    assert s["stories"] >= 1 and s["done"] == s["stories"]
    assert abs(spent - j["cost"]) < 1e-6                                    # every run is in the usage ledger
    ws = root / "todo"
    assert (ws / DELIVERY).is_file() and (ws / "_bmad-output").is_dir()
    assert (ws / ".git").is_dir() and "pushed" not in j["flags"]            # nothing left the machine
    assert j["flags"]["counters"].get("rev:prd", 0) == 1                     # the one change request was used, not more


async def test_a_tiny_budget_stops_the_job_with_a_reason_instead_of_overspending(live):
    svc, st, root = live
    svc.set_settings(budget_usd=0.5, run_usd=0.3)
    jid = await svc.start(IDEA, str(root / "capped"), session="live")
    j = await svc.wait(jid)
    print(f"\nPBD-30 budget: status={j['status']} cost=${j['cost']:.2f} error={j['error']!r}")
    assert j["status"] in ("blocked", "failed") and j["error"]
    assert j["cost"] <= 0.5 + 0.35                                          # one run may end a little past its cap; never a second
