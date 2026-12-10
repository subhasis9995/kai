"""LIVE acceptance for Skill Studio (PSK-90). Opt-in: `KAI_LIVE_SKILLS=1 pytest -m live tests/test_live_skillstudio.py -s`.

Uses the real Claude CLI for the author and the independent reviewer (a few calls, roughly USD 0.2-1 in total) and the local model for the
trial loop. Walks one skill through create -> trial -> approve -> callable now -> change -> rollback -> delete -> restore and prints what
happened for docs/eval/ACCEPTANCE.md. Never runs in the normal suite."""
import dataclasses
import os

import pytest

pytestmark = pytest.mark.live
if os.environ.get("KAI_LIVE_SKILLS") != "1":
    pytest.skip("set KAI_LIVE_SKILLS=1 to author a real skill with the real Claude CLI (costs money)", allow_module_level=True)

from kai.__main__ import _build  # noqa: E402
from kai.config import load_config  # noqa: E402
from kai.store import Store  # noqa: E402
from kai.webapp import build_web  # noqa: E402

ASK = "make me a skill that turns pasted meeting notes into a list of decisions, action items with owners, and open questions"


async def test_one_skill_end_to_end(tmp_path):
    cfg = dataclasses.replace(load_config(), home=tmp_path)
    st = Store(tmp_path / "live.db")
    lib, approvals, _ = _build(cfg, st)
    _app, svc = build_web(cfg, st, lib, approvals, registry=None)
    studio = svc.skillstudio
    assert studio is not None, "Skill Studio is not wired in this install"

    out = await studio.create(ASK)
    print("\ncreate:", out.kind, "passed" if out.passed else "NOT passed", out.name, "\n", out.issues[:600])
    assert out.kind == "drafted" and out.name
    assert lib._meta(out.name)["status"] == "draft"                                   # nothing is live before approval
    assert out.report["lint"]["ok"] and out.report["review"]["ok"], out.report

    tried = await studio.try_run(out.name, "Decided: ship Friday. Bob will email the client. Who owns the budget?")
    print("trial:", tried.passed, tried.issues[:300])

    if not out.passed:
        pytest.skip("the draft did not pass every check (that is the system working); rerun or edit and approve by hand")
    ok = await studio.approve(out.name)
    assert ok.kind == "approved", ok.message
    assert svc.onebrain.fresh_catalog().get(f"skill:{out.name}").healthy                # callable on the very next message, no restart

    staged = await studio.revise(out.name, "also list who is absent")
    print("revise:", staged.kind, staged.passed, "\n", staged.diff[:500])
    assert staged.kind == "staged" and "absent" not in lib.read_skill(out.name)         # the live version keeps serving until approved
    await studio.discard(out.name)

    gone = await studio.delete(out.name, builtin_ok=True)
    assert gone.kind == "deleted" and svc.onebrain.fresh_catalog().get(f"skill:{out.name}") is None
    assert (await studio.restore(out.name)).kind == "restored"
