"""PSK-11: before anything is written, is a skill even needed? Deterministic, no model call."""
import pytest

from kai.onebrain.catalog import Catalog
from kai.skills import SkillLibrary
from kai.skillstudio.need import check_need, strip_lead

STANDUP = "---\ndescription: summarise my daily standup notes into done, next and blockers\nexamples: summarise my standup | standup summary\n---\n1. read notes\n"


@pytest.fixture
def lib(tmp_path):
    lib = SkillLibrary(tmp_path)
    lib.add_skill("standup", STANDUP)
    return lib


def cat(lib):
    return Catalog.build(skills_dir=lib.skills_dir)


@pytest.mark.parametrize("text,expected", [
    ("make me a skill that summarises standup notes", "summarises standup notes"),
    ("Create a new skill for weekly reports", "weekly reports"),
    ("I want a skill to draft replies", "draft replies"),
    ("add a skill: tidy my downloads", "tidy my downloads"),
    ("summarise standup notes", "summarise standup notes"),
])
def test_strip_lead(text, expected):
    assert strip_lead(text) == expected


def test_existing_skill_is_offered_instead_of_a_duplicate(lib):
    n = check_need("make me a skill that summarises my standup notes into done, next and blockers", cat(lib))
    assert n.verdict == "exists_skill" and n.capability == "skill:standup"
    assert "standup" in n.message and "change" in n.message.lower()


def test_a_builtin_capability_that_already_does_it(lib):
    n = check_need("create a skill to do a full stock analysis of a company", cat(lib))
    assert n.verdict == "tool_covers" and n.capability == "stock_analysis"
    assert "no skill" in n.message.lower()


def test_one_off_request_is_not_a_skill(lib):
    n = check_need("make a skill to rename the three photos in my Desktop folder, just this once", cat(lib))
    assert n.verdict == "one_off" and "once" in n.message.lower()


def test_recurring_request_is_new(lib):
    n = check_need("create a skill that every Monday collects my invoices from mail and lists the totals", cat(lib))
    assert n.verdict == "new" and n.capability == ""


def test_recurring_wins_over_one_off_words(lib):
    n = check_need("make a skill: just sort my receipts into folders, every time I say 'sort receipts'", cat(lib))
    assert n.verdict == "new"


def test_too_short_to_act_on_asks_what_it_should_do(lib):
    n = check_need("make a skill", cat(lib))
    assert n.verdict == "unclear" and "what" in n.message.lower()


def test_disabled_skill_that_matches_is_offered_for_enabling(lib):
    lib.set_status("standup", "disabled")
    n = check_need("make a skill that summarises my standup notes into done, next and blockers", cat(lib))
    assert n.verdict == "disabled_skill" and n.capability == "skill:standup"
    assert "enable" in n.message.lower()


def test_generic_matches_do_not_block_a_new_skill(lib):
    n = check_need("create a skill that searches the web for hotel prices every week and compares them", cat(lib))
    assert n.verdict == "new"


def test_empty_catalog_is_fine():
    n = check_need("make a skill that files my invoices every month", Catalog([]))
    assert n.verdict == "new"
