import pytest

from kai import prompts


def test_all_prompt_files_load_and_nonempty():
    names = prompts.names()
    assert {"route", "chat", "plan", "claude.plan"} <= set(names)
    for n in names:
        assert prompts.load(n).strip()


def test_vars_and_missing():
    assert prompts.render("Hi {name}", name="A") == "Hi A"
    with pytest.raises(KeyError):
        prompts.load("nope-not-here")


def test_legacy_system_dicts_come_from_files():
    from kai import claude_llm, llm
    assert llm.SYSTEM["route"] == prompts.load("route")
    assert claude_llm.SYSTEM["plan"] == prompts.load("claude.plan")
