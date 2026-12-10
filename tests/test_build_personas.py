"""PTM-60/61/62: build phases get their persona from Kai's own role library; nothing reads a BMad skill folder for personas; the notice travels with them."""
import re
from pathlib import Path

import pytest

from kai.build import personas, prompts
from kai.paths import resource_root

pytestmark = pytest.mark.fast
ROOT = Path(resource_root())


@pytest.mark.parametrize("phase", sorted(personas.ROLE_OF_PHASE))
def test_every_phase_has_a_persona_and_it_reaches_the_prompt(phase):
    text = personas.persona_block(phase)
    assert text.startswith("Role for this phase (") and "{task}" not in text
    kw = {"idea": "a todo app", "ref": "T-1", "findings": "f"}
    assert text.strip() in prompts.render(phase, **kw)


def test_a_missing_role_file_leaves_the_prompt_working(tmp_path):
    assert personas.persona_block("brief", tmp_path) == ""
    assert prompts.render("setup").startswith(prompts.PREAMBLE)


def test_our_roles_use_our_names_not_the_trademark():
    for role in set(personas.ROLE_OF_PHASE.values()):
        text = (ROOT / "src" / "ai" / "agents" / role / "AGENT.md").read_text(encoding="utf-8")
        assert not re.search(r"bmad|bmad", text, re.IGNORECASE), role
    for f in ("agents/analyst/AGENT.md", "teams/build/TEAM.md"):
        assert not re.search(r"bmad", (ROOT / "src" / "ai" / f).read_text(encoding="utf-8"), re.IGNORECASE)


def test_the_licence_notice_sits_next_to_the_derived_files_without_endorsement_wording():
    for f in ("agents/SOURCE-build-roles.md", "teams/build/SOURCE.md"):
        t = (ROOT / "src" / "ai" / f).read_text(encoding="utf-8")
        assert "MIT" in t and "Copyright (c) BMad Code, LLC" in t and "not affiliated with or endorsed by" in t and "trademarks" in t


def test_personas_never_read_a_user_or_project_bmad_skill_folder():           # PTM-62 / TM-B3
    src = (ROOT / "src" / "backend" / "kai" / "build" / "personas.py").read_text(encoding="utf-8")
    code = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith(('"""', "#")))
    assert "skills/bmad" not in code and "skills/bmod" not in code and "Path.home" not in code and "expanduser" not in code
