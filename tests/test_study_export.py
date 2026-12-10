"""PST-70 / ST-5.6: Markdown and HTML export of a whole course."""
from tests._study_fakes import FakeGateway, FakeWeb, lesson_json
from tests.test_study_service import script

from kai.store import Store
from kai.study.export import block_html, block_md, to_html, to_markdown
from kai.study.service import StudyCourses


async def finished(tmp_path):
    svc = StudyCourses(Store(tmp_path / "s.db"), FakeGateway(script(study_lesson=lesson_json(cite=1))), FakeWeb().search, FakeWeb().fetch)
    cid = (await svc.start("I want to study Docker networking"))["id"]
    await svc.wait(cid)
    c = svc.ss.get_course(cid)
    return svc, c, svc.ss.list_modules(cid), svc.ss.list_lessons(cid), svc.ss.list_sources(cid)


async def test_markdown_has_sections_code_and_sources(tmp_path):
    _, c, mods, lessons, sources = await finished(tmp_path)
    md = to_markdown(c, mods, lessons, sources)
    assert md.startswith("# Docker Networking from Scratch") and "## Module 1: Basics" in md and "### 1.1 What is a container network" in md and "#### Why it matters" in md
    assert "```mermaid\nflowchart LR" in md and "```python\nprint('hello network')\n```" in md and "**Try it:** List the networks" in md
    assert "## Sources" in md and "1. " in md.split("## Sources")[1] and "https://docs.example.com/networking" in md


async def test_html_is_escaped_and_has_no_scripts(tmp_path):
    svc, c, mods, lessons, sources = await finished(tmp_path)
    svc.ss.set_lesson(lessons[0]["id"], sections=[{"id": "x", "title": "<script>alert(1)</script>", "blocks": [
        {"type": "markdown", "text": "Hi <img src=x onerror=alert(1)> **bold** and `code`"}, {"type": "code", "lang": "html", "text": "<b>x</b>"},
        {"type": "exercise", "prompt": "<i>p</i>", "solution": "<u>s</u>"}]}])
    html = to_html(c, mods, svc.ss.list_lessons(c["id"]), [{"title": "<b>t</b>", "url": "javascript:alert(1)"}, {"title": "ok", "url": "https://a.example/x"}])
    assert "<script>" not in html and "onerror=alert" not in html.replace("&quot;", "") .replace("&lt;img src=x onerror=alert(1)&gt;", "") and "&lt;script&gt;" in html
    assert "<strong>bold</strong>" in html and "<code>code</code>" in html and "&lt;b&gt;x&lt;/b&gt;" in html
    assert 'href="javascript:' not in html and 'href="https://a.example/x"' in html


def test_unwritten_lessons_are_marked():
    course = {"subject": "X", "outline": None, "summary": "s", "objectives": [], "lang": "en"}
    mods = [{"id": "m", "title": "M", "summary": ""}]
    les = [{"module": "m", "title": "L", "status": "todo", "sections": []}]
    assert "has not been written yet" in to_markdown(course, mods, les, []) and "has not been written yet" in to_html(course, mods, les, [])


def test_every_block_type_exports():
    blocks = [{"type": "table", "columns": ["a", "b|c"], "rows": [["1", "2"]]}, {"type": "timeline", "items": [{"date": "1990", "title": "t"}]}, {"type": "steps", "items": [{"title": "s"}]},
              {"type": "image", "src": "/api/x", "alt": "pic", "caption": "cap"}, {"type": "math", "tex": "x^2"}, {"type": "callout", "tone": "warn", "text": "l1\nl2"},
              {"type": "quote", "text": "q", "who": "w"}, {"type": "checklist", "items": [{"text": "a", "done": True}]}, {"type": "list", "items": [{"title": "a", "subtitle": "b"}]}]
    for b in blocks:
        assert block_md(b).strip() and block_html(b).strip()
    assert "b\\|c" in block_md(blocks[0]) and "> l2" in block_md(blocks[5])
