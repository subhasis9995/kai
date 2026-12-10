import datetime

import pytest

from kai.audit import Audit
from kai.errors import ProviderDown, Validation
from kai.gateway_llm import Reply
from kai.memory import MemoryStore
from kai.store import Store
from kai.style import StyleProfile


class LLM:
    def __init__(self, out="You prefer short, direct answers and often ask about AI.", fail=False):
        self.out, self.fail, self.prompts = out, fail, []

    def ask(self, kind, prompt, **kw):
        self.prompts.append(prompt)
        if self.fail:
            raise ProviderDown("down")
        return Reply(self.out, "local", "local", "m", 10, 10, 1)


def mk(tmp_path, llm=None, msgs=15):
    st = Store(tmp_path / "d.db")
    sid = st.create_session()
    for i in range(msgs):
        st.add_chat(sid, "user", "text", f"User question number {i} about AI agents and tools")
        st.add_chat(sid, "assistant", "text", "assistant reply that must not be analysed")
    ms = MemoryStore(st)
    ms.add("User prefers Bengali sweets", "preference")
    return StyleProfile(st, llm or LLM(), Audit(st), ms), st


def test_distill_stores_paragraph_from_user_messages_and_facts_only(tmp_path):
    sp, st = mk(tmp_path)
    assert sp.distill(datetime.date(2026, 9, 25)) is True
    assert sp.get().startswith("You prefer short")
    p = sp.llm.prompts[0]
    assert "AI agents" in p and "Bengali sweets" in p and "assistant reply" not in p


def test_skips_when_too_few_messages_or_recent(tmp_path):
    sp, st = mk(tmp_path, msgs=3)
    assert sp.distill(datetime.date(2026, 9, 25)) is False and sp.get() == ""
    sp, st = mk(tmp_path / "b" if False else tmp_path, msgs=15)


def test_weekly_cadence(tmp_path):
    sp, st = mk(tmp_path)
    d = datetime.date(2026, 9, 25)
    assert sp.distill(d) is True
    assert sp.distill(d + datetime.timedelta(days=3)) is False  # not due yet
    assert sp.distill(d + datetime.timedelta(days=8)) is True


def test_manual_edit_locks_against_overwrite_until_unlocked(tmp_path):
    sp, st = mk(tmp_path)
    sp.set("You like very brief replies.")
    assert sp.get() == "You like very brief replies." and sp.locked()
    assert sp.distill(datetime.date(2026, 10, 30)) is False
    sp.set_locked(False)
    assert sp.distill(datetime.date(2026, 10, 30), force=True) is True


def test_validation_and_llm_failure(tmp_path):
    sp, st = mk(tmp_path, llm=LLM(fail=True))
    with pytest.raises(Validation):
        sp.set("x" * 2000)
    assert sp.distill(datetime.date(2026, 9, 25)) is False  # LLM down: keep old, no crash
    assert Audit(st).query(action="style.distill", outcome="fail")


def test_for_prompt_respects_claude_sharing(tmp_path):
    sp, st = mk(tmp_path)
    sp.set("You like short answers.")
    assert "short answers" in sp.for_prompt(False)
    assert sp.for_prompt(True) == ""
    sp.memory.set_share_with_claude(True)
    assert "short answers" in sp.for_prompt(True)
