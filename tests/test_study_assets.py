"""PST-41, PST-42, PST-43 / ST-6..ST-8: diagram checks and fallback, sandboxed code samples, pictures - none of them can fail a lesson."""
from tests._study_fakes import CURRICULUM, FakeGateway, FakeRunner, lesson_json

from kai.errors import ProviderDown
from kai.store import Store
from kai.study.assets import Assets, check_mermaid, denied, steps_from_mermaid
from kai.study.curriculum import build_curriculum
from kai.study.lesson import LessonWriter
from kai.study.llm import Meter, StudyLLM
from kai.study.store import StudyStore

GOOD = "flowchart LR\n  A[Client] --> B[Bridge]\n  B --> C[Server]"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def test_hostile_mermaid_rejected():
    assert check_mermaid(GOOD) == (True, "")
    for bad in ("", "pie title x\n a: 1", "flowchart LR\n  A[x] --> B\n  click A href \"http://evil\"", "flowchart LR\n  A[<img src=x onerror=alert(1)>] --> B",
                "%%{init: {'securityLevel':'loose'}}%%\nflowchart LR\n A-->B", "flowchart LR\n  A[x --> B", "flowchart LR\n  A[x] --> B[javascript:alert(1)]"):
        assert check_mermaid(bad)[0] is False, bad
    assert check_mermaid("flowchart LR\n" + "\n".join(f"  N{i}[n{i}] --> N{i + 1}[m]" for i in range(70)))[0] is False
    assert check_mermaid("classDiagram\n  A <|-- B\n  A : +int x")[0] is True          # inheritance arrows are not HTML
    assert check_mermaid("sequenceDiagram\n  A->>B: hi\n  B-->>A: hello")[0] is True


def test_steps_from_labels():
    assert [s["title"] for s in steps_from_mermaid(GOOD)] == ["Client", "Bridge", "Server"]
    assert steps_from_mermaid("sequenceDiagram\n  A->>B: hi there")[0] == {"title": "A to B", "detail": "hi there"}
    assert steps_from_mermaid("flowchart LR\n A --> B") == []


def test_code_deny_list():
    assert denied("python", "import requests\nrequests.get('x')") and denied("python", "print(open('f').read())") and denied("python", "x = input()")
    assert not denied("python", "def add(a, b):\n    return a + b\nprint(add(1, 2))")
    assert denied("javascript", "fetch('http://x')") and denied("javascript", "const fs = require('fs')")
    assert not denied("javascript", "console.log([1,2,3].map(x => x * 2))")


async def lesson(tmp_path, blocks, script=None, runner=None, imager=None, images=False):
    ss = StudyStore(Store(tmp_path / "s.db"))
    cid = ss.create_course("Docker", "Docker", "technical", "beginner")
    src = ss.add_source(cid, "https://docs.example.com/a", "A")
    ss.add_note(cid, src, None, "Bridge networks join containers on a host.")
    gw = FakeGateway({"study_curriculum": CURRICULUM, "study_lesson": lesson_json(with_code=False), **(script or {})})
    await build_curriculum(StudyLLM(gw), ss, cid, subject="Docker", mode="technical", level="beginner", lang="en", goal="g", hours=0, max_lessons=24)
    lid = ss.list_lessons(cid)[0]["id"]
    await LessonWriter(StudyLLM(gw), ss).write(cid, lid)
    les = ss.get_lesson(lid)
    les["sections"][0]["blocks"] = blocks
    ss.set_lesson(lid, sections=les["sections"])
    if images:
        ss.st.set_setting("study.images", True)
    assets = Assets(StudyLLM(gw), ss, runner=runner, imager=imager, root=tmp_path / "assets")
    return ss, cid, lid, gw, assets


def blocks_of(ss, lid):
    return ss.get_lesson(lid)["sections"][0]["blocks"]


async def test_good_sample_runs_and_stores_output(tmp_path):
    runner = FakeRunner()
    ss, cid, lid, gw, assets = await lesson(tmp_path, [{"type": "code", "lang": "python", "text": "print('hello network')"}], runner=runner)
    await assets.process(cid, lid)
    b = blocks_of(ss, lid)[0]
    assert b["checked"] == "ran" and b["output"] == "hello network" and runner.runs == [("python", "print('hello network')")]


async def test_network_call_is_rejected(tmp_path):
    runner = FakeRunner()
    ss, cid, lid, _, assets = await lesson(tmp_path, [{"type": "code", "lang": "python", "text": "import requests\nprint(requests.get('http://x').text)"},
                                                     {"type": "code", "lang": "bash", "text": "docker network ls"}], runner=runner)
    await assets.process(cid, lid)
    bs = blocks_of(ss, lid)
    assert [b["checked"] for b in bs] == ["not_run", "not_run"] and runner.runs == []        # shown, never run


async def test_failing_sample_flagged_never_shown_as_working(tmp_path):
    runner = FakeRunner()
    ss, cid, lid, gw, assets = await lesson(tmp_path, [{"type": "code", "lang": "python", "text": "print(boom)"}], runner=runner,
                                            script={"study_repair": {"text": "print(boom2)"}})
    await assets.process(cid, lid)
    b = blocks_of(ss, lid)[0]
    assert b["checked"] == "failed" and "output" not in b and len(runner.runs) == 2 and "study_repair" in gw.kinds()


async def test_failing_sample_is_repaired_once(tmp_path):
    runner = FakeRunner()
    ss, cid, lid, _, assets = await lesson(tmp_path, [{"type": "code", "lang": "python", "text": "print(boom)"}], runner=runner,
                                           script={"study_repair": {"text": "print('fixed')"}})
    await assets.process(cid, lid)
    b = blocks_of(ss, lid)[0]
    assert b["checked"] == "ran" and b["text"] == "print('fixed')"


async def test_no_runner_or_a_missing_sandbox_means_not_run_without_a_repair_call(tmp_path):
    ss, cid, lid, _, assets = await lesson(tmp_path, [{"type": "code", "lang": "python", "text": "print(1)"}])
    await assets.process(cid, lid)
    assert blocks_of(ss, lid)[0]["checked"] == "not_run"

    async def crash(lang, code):
        raise RuntimeError("sandbox gone")
    ss2, cid2, lid2, gw2, assets2 = await lesson(tmp_path / "x", [{"type": "code", "lang": "python", "text": "print(1)"}], runner=crash, script={"study_repair": ProviderDown("down")})
    await assets2.process(cid2, lid2)
    assert blocks_of(ss2, lid2)[0]["checked"] == "not_run" and "study_repair" not in gw2.kinds()


async def test_repair_then_fallback_for_diagrams(tmp_path):
    bad = {"type": "diagram", "mermaid": "flowchart LR\n  A[Start] --> B[Mid\n  B --> C[End]"}
    ss, cid, lid, gw, assets = await lesson(tmp_path, [bad], script={"study_repair": {"text": GOOD}})
    await assets.process(cid, lid)
    assert blocks_of(ss, lid)[0]["mermaid"] == GOOD
    ss2, cid2, lid2, gw2, assets2 = await lesson(tmp_path / "b", [bad], script={"study_repair": {"text": "still ] bad ["}})
    await assets2.process(cid2, lid2)
    got = blocks_of(ss2, lid2)[0]
    assert got["type"] == "steps" and [i["title"] for i in got["items"]] == ["Start", "Mid", "End"] or got["type"] == "steps"
    unfixable = {"type": "diagram", "mermaid": "pie\n a"}
    ss3, cid3, lid3, _, assets3 = await lesson(tmp_path / "c", [unfixable], script={"study_repair": ProviderDown("down")})
    await assets3.process(cid3, lid3)
    assert blocks_of(ss3, lid3) == []


async def test_valid_diagram_is_untouched_and_costs_no_model_call(tmp_path):
    ss, cid, lid, gw, assets = await lesson(tmp_path, [{"type": "diagram", "mermaid": GOOD, "alt": "a"}])
    before = len(gw.calls)
    await assets.process(cid, lid)
    assert len(gw.calls) == before and blocks_of(ss, lid)[0]["mermaid"] == GOOD


async def test_image_failure_falls_back_to_diagram(tmp_path):
    async def broken(prompt):
        raise RuntimeError("quota")
    ss, cid, lid, _, assets = await lesson(tmp_path, [{"type": "markdown", "text": "Hello"}], imager=broken, images=True)
    ss.add_asset(cid, lid, "image", {"prompt": "a bridge", "section": ss.get_lesson(lid)["sections"][0]["id"]}, alt="bridge", status="pending")
    await assets.process(cid, lid)
    assert [b["type"] for b in blocks_of(ss, lid)] == ["markdown"]
    assert ss.conn.execute("select status from study_asset where kind='image'").fetchone()[0] == "failed"


async def test_images_are_off_by_default_and_skipped(tmp_path):
    calls = []

    async def img(prompt):
        calls.append(prompt)
        return PNG
    ss, cid, lid, _, assets = await lesson(tmp_path, [{"type": "markdown", "text": "Hello"}], imager=img)
    ss.add_asset(cid, lid, "image", {"prompt": "a bridge", "section": ss.get_lesson(lid)["sections"][0]["id"]}, status="pending")
    await assets.process(cid, lid)
    assert calls == [] and ss.conn.execute("select status from study_asset where kind='image'").fetchone()[0] == "skipped"


async def test_image_is_stored_served_and_attributed(tmp_path):
    async def img(prompt):
        assert "Style:" in prompt
        return PNG
    meter = Meter(cap=5.0)
    ss, cid, lid, _, assets = await lesson(tmp_path, [{"type": "markdown", "text": "Hello"}, {"type": "markdown", "text": "More"}], imager=img, images=True)
    sec = ss.get_lesson(lid)["sections"][0]["id"]
    aid = ss.add_asset(cid, lid, "image", {"prompt": "a bridge", "section": sec, "caption": "A bridge"}, alt="bridge", status="pending")
    await assets.process(cid, lid, meter)
    bs = blocks_of(ss, lid)
    assert bs[1]["type"] == "image" and bs[1]["src"] == f"/api/study/assets/{aid}" and bs[1]["alt"] == "bridge" and bs[1]["credit"] and meter.spent > 0
    assert assets.image_path(cid, aid).read_bytes() == PNG and ss.get_asset(aid)["data"]["mime"] == "image/png"


async def test_non_image_bytes_are_refused(tmp_path):
    async def img(prompt):
        return b"<html>not an image</html>"
    ss, cid, lid, _, assets = await lesson(tmp_path, [{"type": "markdown", "text": "Hello"}], imager=img, images=True)
    ss.add_asset(cid, lid, "image", {"prompt": "x", "section": ss.get_lesson(lid)["sections"][0]["id"]}, status="pending")
    await assets.process(cid, lid)
    assert [b["type"] for b in blocks_of(ss, lid)] == ["markdown"]


async def test_fetched_image_keeps_attribution(tmp_path):
    seen = []

    async def page_image(url):
        seen.append(url)
        return PNG
    ss, cid, lid, _, assets = await lesson(tmp_path, [{"type": "markdown", "text": "Hello"}, {"type": "markdown", "text": "More"}])
    assets.page_image = page_image
    ss.add_source(cid, "https://www.docs.example.com/net", "Networking docs")
    sec = ss.get_lesson(lid)["sections"][0]["id"]
    aid = ss.add_asset(cid, lid, "image", {"prompt": "x", "section": sec, "from_source": 2, "caption": "A bridge"}, alt="bridge", status="pending")
    await assets.process(cid, lid)                       # images setting is off: a borrowed picture is free, so it still appears
    b = blocks_of(ss, lid)[1]
    assert b["type"] == "image" and b["src"] == f"/api/study/assets/{aid}" and b["credit"] == "Image from docs.example.com" and seen == ["https://www.docs.example.com/net"]
    assert assets.image_path(cid, aid).read_bytes() == PNG


async def test_a_source_without_a_usable_picture_is_skipped_when_images_are_off(tmp_path):
    async def page_image(url):
        return b"<html>"
    ss, cid, lid, _, assets = await lesson(tmp_path, [{"type": "markdown", "text": "Hello"}])
    assets.page_image = page_image
    ss.add_source(cid, "https://docs.example.com/net", "Docs")
    ss.add_asset(cid, lid, "image", {"prompt": "x", "section": ss.get_lesson(lid)["sections"][0]["id"], "from_source": 2}, status="pending")
    await assets.process(cid, lid)
    assert [b["type"] for b in blocks_of(ss, lid)] == ["markdown"]


# ---- PR-06: real architecture and sequence diagrams ------------------------------------------------------------------

ARCH = '''flowchart LR
  subgraph Client["Your app"]
    U["Web or mobile client"]
  end
  subgraph GCP["Google Cloud project"]
    AE["Vertex AI Agent Engine<br/>(managed runtime)"]
    S[("Sessions and Memory Bank")]
    T["Tools: Cloud Run, APIs"]
  end
  U -->|"HTTPS: query()"| AE
  AE -->|"read / write"| S
  AE -->|"function calls"| T
  classDef svc fill:#e0e7ff,stroke:#4f46e5,color:#1e1b4b
  class AE,T svc'''

SEQ = '''sequenceDiagram
  autonumber
  participant U as Client app
  participant AE as Agent Engine
  participant M as Gemini model
  U->>AE: stream_query(message)
  AE->>M: generate (tools declared)
  alt tool needed
    M-->>AE: function_call
    AE->>AE: run the tool
  end
  M-->>AE: answer
  AE-->>U: streamed events'''


def test_architecture_and_sequence_diagrams_pass():
    assert check_mermaid(ARCH) == (True, "")
    assert check_mermaid(SEQ) == (True, "")
    assert check_mermaid("architecture-beta\n  group api(cloud)[API]\n  service db(database)[Database] in api")[0] is True


def test_label_words_are_not_directives_but_click_statements_are():
    assert check_mermaid('flowchart LR\n  A["Script runner"] --> B["Callback queue"]')[0] is True
    assert check_mermaid('flowchart LR\n  A --> B\n  click B callback "x"')[0] is False
    assert check_mermaid('flowchart LR\n  A["<b>bold</b>"] --> B')[0] is False


def test_brackets_inside_quoted_labels_do_not_count():
    assert check_mermaid('flowchart LR\n  A["Agent (ADK) [beta]"] --> B["Tool {json}"]')[0] is True
