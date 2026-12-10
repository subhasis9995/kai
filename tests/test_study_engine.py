"""Study engine choice: Claude only, local only, or auto; deep research for Claude."""
from tests._study_fakes import FakeGateway, lesson_json
from tests.test_study_lesson import course

from kai.errors import ProviderDown
from kai.study.lesson import LessonWriter
from kai.study.llm import StudyLLM, tiers_for
from kai.study.research import plan_queries


def test_tiers_for_pins_one_tier_or_keeps_default():
    assert tiers_for("claude", ("local", "claude")) == ("claude",)
    assert tiers_for("local", ("claude", "local")) == ("local",)
    assert tiers_for("auto", ("claude", "local")) == ("claude", "local")
    assert tiers_for("", ("claude", "local")) == ("claude", "local")


def test_deep_queries_add_current_docs_and_release_notes():
    lean, deep = plan_queries("Docker", "technical", "beginner", 2026), plan_queries("Docker", "technical", "beginner", 2026, deep=True)
    assert len(lean) == 8 and len(deep) == 12
    assert any("release notes" in q and "2026" in q for q in deep) and any("breaking changes" in q for q in deep)


async def test_claude_engine_never_falls_back_to_local(tmp_path):
    ss, cid, gw = await course(tmp_path, {"study_lesson": ProviderDown("claude down")})
    ss.update_course(cid, flags={"engine": "claude"})
    out = await LessonWriter(StudyLLM(gw), ss).write(cid, ss.list_lessons(cid)[0]["id"])
    assert out["status"] == "failed"
    assert {c["tier"] for c in gw.calls if c["kind"] == "study_lesson"} == {"claude"}


async def test_local_engine_only_asks_local(tmp_path):
    ss, cid, gw = await course(tmp_path, {"study_lesson": lesson_json(cite=1)})
    ss.update_course(cid, flags={"engine": "local"})
    out = await LessonWriter(StudyLLM(gw), ss).write(cid, ss.list_lessons(cid)[0]["id"])
    assert out["status"] == "ready" and {c["tier"] for c in gw.calls if c["kind"] == "study_lesson"} == {"local"}


def test_mojibake_is_repaired_and_real_text_left_alone():
    from kai.study.research import demojibake
    assert demojibake("a â€” b") == "a — b"
    assert demojibake("plain — dash and café") == "plain — dash and café"


def test_code_notes_keep_line_breaks_and_unknown_kinds_become_fact():
    import json

    from kai.study.research import parse_notes
    txt = json.dumps({"notes": [{"s": 1, "kind": "code", "text": "from strands import Agent\nagent = Agent()\nagent('hi')"},{"s": 1, "kind": "weird", "text": "A long enough fact about the thing."}]})
    notes = parse_notes(txt, 1)
    assert notes[0]["kind"] == "code" and "\n" in notes[0]["text"] and notes[1]["kind"] == "fact"


def test_third_party_python_is_sdk_code_not_run():
    from kai.study.assets import uses_sdk
    assert uses_sdk("python", "import json\nfrom strands import Agent") and not uses_sdk("python", "import json\nimport re") and not uses_sdk("javascript", "import x from 'y'")


async def test_sdk_code_is_labelled_not_run_without_touching_the_sandbox():
    from kai.study.assets import Assets
    ran = []

    async def runner(lang, code):
        ran.append(code)
        return {"ok": True, "stdout": ""}
    a = Assets(StudyLLM(FakeGateway()), None, runner=runner)
    out = await a.check_code({"type": "code", "lang": "python", "text": "import boto3\nboto3.client('x')"}, "c", None)
    assert out["checked"] == "not_run" and out["sdk"] is True and not ran


def test_layered_architecture_diagram_is_accepted():
    from kai.study.assets import check_mermaid
    src = "flowchart TB\n  subgraph Clients\n    Web[Web app]\n  end\n  subgraph Platform\n    RT[Runtime]\n    MEM[Memory]\n  end\n  Web -->|invoke| RT\n  RT -->|read write| MEM"
    assert check_mermaid(src) == (True, "")
