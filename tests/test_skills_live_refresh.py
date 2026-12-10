"""PSK-02: a skill added, edited, disabled or deleted through the library is visible to the brain on its very next call (no 60 s TTL)."""
import json

from kai.onebrain.brain import Brain
from kai.onebrain.catalog import Catalog
from kai.skills import SkillLibrary

TEXT = "---\ndescription: summarise standup notes\nexamples: summarise my standup | standup summary\n---\n1. read notes\n"


def _brain(lib):
    return Brain(llm=None, catalog_fn=lambda: Catalog.build(skills_dir=lib.skills_dir))


def test_subscribe_fires_on_every_change(tmp_path):
    lib = SkillLibrary(tmp_path)
    calls = []
    lib.subscribe(lambda: calls.append(1))
    lib.add_skill("standup", TEXT)
    lib.edit_skill("standup", TEXT + "2. list blockers\n")
    lib.set_status("standup", "disabled")
    lib.enable_skill("standup")
    assert len(calls) == 4


def test_listener_failure_never_breaks_the_change(tmp_path):
    lib = SkillLibrary(tmp_path)

    def boom():
        raise RuntimeError("x")

    lib.subscribe(boom)
    lib.add_skill("standup", TEXT)
    assert lib._meta("standup")["status"] == "active"


def test_new_skill_is_in_the_catalog_without_waiting(tmp_path):
    lib = SkillLibrary(tmp_path)
    brain = _brain(lib)
    lib.subscribe(brain.refresh_now)
    assert brain.catalog().get("skill:standup") is None
    lib.add_skill("standup", TEXT)
    assert brain.catalog().get("skill:standup") is not None      # same instant, TTL (60 s) not elapsed
    lib.edit_skill("standup", TEXT.replace("read notes", "read the notes"))
    assert "read the notes" in brain.catalog().get("skill:standup").body
    lib.set_status("standup", "disabled")
    assert brain.catalog().get("skill:standup").healthy is False
    lib.set_status("standup", "active")
    assert brain.catalog().get("skill:standup").healthy is True


def test_refresh_now_also_rebuilds_the_selector(tmp_path):
    lib = SkillLibrary(tmp_path)
    brain = _brain(lib)
    lib.subscribe(brain.refresh_now)
    brain.selector()
    lib.add_skill("standup", TEXT)
    sel = brain.select("summarise my standup")
    assert "skill:standup" in sel.names


def test_meta_untouched_by_listeners(tmp_path):
    lib = SkillLibrary(tmp_path)
    lib.subscribe(lambda: None)
    lib.add_skill("standup", TEXT)
    assert json.loads((lib.skills_dir / "standup" / "meta.json").read_text(encoding="utf-8"))["version"] == 1
