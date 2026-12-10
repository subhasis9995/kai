"""PSK-17: hash-bound verification and the approval gate that refuses an unverified or changed skill."""
import json

import pytest

from kai.approvals import Approvals
from kai.skills import SkillLibrary
from kai.skillstudio import verify
from kai.skillstudio.lint import LintReport
from kai.skillstudio.review import Review
from kai.skillstudio.routing_check import RoutingReport
from kai.skillstudio.trial import Check, TrialResult
from kai.store import Store

TEXT = "---\nname: standup\ndescription: x\n---\n1. read\n"


def reports(ok=True):
    lint = LintReport()
    if not ok:
        lint.add("error", "X", "bad")
    return lint, Review(verdict="pass"), RoutingReport(positives=[("a", True, "s")], negatives=[("b", True, "")]), TrialResult(status="done", final="f", checks=[Check("c", True)])


@pytest.fixture
def env(tmp_path):
    lib = SkillLibrary(tmp_path)
    st = Store(tmp_path / "k.db")
    lib.add_skill("standup", TEXT, source="studio", status="draft")
    return lib, st


def good_report(text=TEXT):
    lint, rv, rt, tr = reports()
    return verify.build_report(text, lint, rv, rt, tr, rounds=1)


def test_report_shape_and_pass_logic():
    r = good_report()
    assert r["passed"] and r["hash"] == verify.text_hash(TEXT) and r["rounds"] == 1
    assert r["routing"]["positives"] == "1/1" and r["trial"]["checks"][0]["spec"] == "c"
    lint, rv, rt, tr = reports(ok=False)
    assert not verify.build_report(TEXT, lint, rv, rt, tr)["passed"]
    assert not verify.build_report(TEXT, *reports()[:1], None, *reports()[2:])["passed"]    # no review -> not passed
    json.dumps(r)                                                                           # JSON-safe


def test_check_requires_a_report_a_matching_hash_and_a_pass(env):
    lib, _ = env
    assert verify.check(lib, "standup") == (False, "this skill has not been verified")
    verify.save_report(lib, "standup", good_report())
    assert verify.check(lib, "standup") == (True, "")
    lib.edit_skill("standup", TEXT + "2. more\n")                                        # changed after verification
    ok, why = verify.check(lib, "standup")
    assert not ok and "changed after it was verified" in why
    lint, rv, rt, tr = reports(ok=False)
    verify.save_report(lib, "standup", verify.build_report(lib.read_skill("standup"), lint, rv, rt, tr))
    assert verify.check(lib, "standup") == (False, "the skill did not pass every check")


def test_pending_reports_live_beside_the_staged_text(env):
    lib, _ = env
    assert verify.check(lib, "standup", pending=True)[0] is False
    lib.stage("standup", TEXT + "2. blockers\n")
    verify.save_report(lib, "standup", good_report(TEXT + "2. blockers\n"), pending=True)
    assert verify.check(lib, "standup", pending=True) == (True, "")
    assert not (lib.skills_dir / "standup" / "verification.json").exists()


def test_name_traversal_is_refused(env):
    lib, _ = env
    with pytest.raises(Exception):  # noqa: B017, PT011
        verify.load_report(lib, "../x")


def _pending(st, kind, ref):
    with st.conn:
        st.conn.execute("insert into approval(kind,ref) values(?,?)", (kind, ref))
    return st.conn.execute("select max(id) from approval").fetchone()[0]


def test_approval_gate_refuses_an_unverified_studio_skill(env):
    lib, st = env
    aid = _pending(st, "skill", "standup")
    with pytest.raises(ValueError, match="not been verified"):
        Approvals(st, lib).decide(aid, True)
    assert lib._meta("standup")["status"] == "draft"


def test_approval_gate_activates_a_verified_skill_and_refuses_a_changed_one(env):
    lib, st = env
    verify.save_report(lib, "standup", good_report())
    lib.edit_skill("standup", TEXT + "2. sneaky\n")
    lib.set_status("standup", "draft")
    aid = _pending(st, "skill", "standup")
    with pytest.raises(ValueError, match="changed after"):
        Approvals(st, lib).decide(aid, True)
    verify.save_report(lib, "standup", good_report(lib.read_skill("standup")))
    Approvals(st, lib).decide(aid, True)
    assert lib._meta("standup")["status"] == "active"


def test_old_style_draft_skills_keep_their_old_gate(tmp_path):
    lib = SkillLibrary(tmp_path)
    st = Store(tmp_path / "k.db")
    lib.add_skill("journey-x", TEXT.replace("standup", "journey-x"), source="journey:abc", status="draft")
    aid = _pending(st, "skill", "journey-x")
    Approvals(st, lib).decide(aid, True)
    assert lib._meta("journey-x")["status"] == "active"


def test_a_code_skill_is_not_activated_when_the_sandbox_is_offline(env):
    lib, st = env
    lint, rv, rt, tr = reports()
    tr.python = {"ok": False, "reason": "unverified"}
    verify.save_report(lib, "standup", verify.build_report(TEXT, lint, rv, rt, tr))
    aid = _pending(st, "skill", "standup")
    with pytest.raises(ValueError, match="did not pass"):
        Approvals(st, lib).decide(aid, True)


def test_skill_edit_approval_promotes_the_verified_staged_text(env):
    lib, st = env
    verify.save_report(lib, "standup", good_report())
    lib.set_status("standup", "active")
    new = TEXT + "2. blockers\n"
    lib.stage("standup", new)
    aid = _pending(st, "skill_edit", "standup")
    with pytest.raises(ValueError, match="not been verified"):
        Approvals(st, lib).decide(aid, True)
    verify.save_report(lib, "standup", good_report(new), pending=True)
    Approvals(st, lib).decide(aid, True)
    assert lib.read_skill("standup") == new and lib._meta("standup")["version"] == 2 and lib.pending_text("standup") is None


def test_skill_edit_rejection_discards_the_staged_text(env):
    lib, st = env
    verify.save_report(lib, "standup", good_report())
    lib.set_status("standup", "active")
    lib.stage("standup", TEXT + "2. x\n")
    aid = _pending(st, "skill_edit", "standup")
    Approvals(st, lib).decide(aid, False)
    assert lib.pending_text("standup") is None and lib.read_skill("standup") == TEXT


def test_no_road_to_active_skips_verification(env):
    from kai.skills import SkillError
    lib, _ = env
    with pytest.raises(SkillError, match="not been verified"):
        lib.set_status("standup", "active")
    with pytest.raises(SkillError):
        lib.enable_skill("standup")
    verify.save_report(lib, "standup", good_report())
    lib.set_status("standup", "active")
    lib.set_status("standup", "disabled")
    lib.set_status("standup", "active")      # switching a verified, once-active skill back on needs no new report
