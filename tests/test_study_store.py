"""PST-02 / ST-2: the study tables round-trip typed rows and only allow legal status moves."""
import pytest

from kai.errors import Conflict, NotFound, Validation
from kai.store import Store
from kai.study.store import StudyStore


def make(tmp_path):
    st = Store(tmp_path / "s.db")
    return StudyStore(st), st


def course(ss, **kw):
    return ss.create_course(topic=kw.pop("topic", "Docker networking"), subject="Docker networking", mode="technical", level="beginner", lang="en", **kw)


def test_roundtrip_and_status_transitions(tmp_path):
    ss, _ = make(tmp_path)
    cid = course(ss, session="s1", budget=3.0)
    c = ss.get_course(cid)
    assert c["status"] == "scoping" and c["objectives"] == [] and c["outline"] is None and c["session"] == "s1"
    ss.update_course(cid, summary="Learn it", objectives=["a", "b"], outline={"modules": [1]})
    c = ss.get_course(cid)
    assert c["objectives"] == ["a", "b"] and c["outline"] == {"modules": [1]}
    m = ss.add_module(cid, 0, "Basics", "intro")
    lid = ss.add_lesson(cid, m, 0, "What is a bridge", "understand bridges")
    ss.set_lesson(lid, status="ready", sections=[{"id": "s1", "title": "Why", "blocks": [{"type": "prose", "text": "hi"}]}], words=3)
    les = ss.get_lesson(lid)
    assert les["status"] == "ready" and les["sections"][0]["blocks"][0]["text"] == "hi" and les["words"] == 3 and les["version"] == 1
    assert [x["title"] for x in ss.list_lessons(cid)] == ["What is a bridge"]
    for st in ("researching", "outlining", "writing", "practice", "done"):
        ss.move(cid, st)
    assert ss.get_course(cid)["status"] == "done"


def test_only_legal_status_moves(tmp_path):
    ss, _ = make(tmp_path)
    cid = course(ss)
    ss.move(cid, "researching")
    with pytest.raises(Conflict):
        ss.move(cid, "scoping")            # no going back while active
    with pytest.raises(Validation):
        ss.move(cid, "nonsense")
    ss.move(cid, "cancelled")
    ss.move(cid, "researching")            # a stopped course can be resumed
    ss.move(cid, "failed")
    assert ss.get_course(cid)["status"] == "failed"


def test_lesson_status_is_validated_and_missing_rows_are_not_found(tmp_path):
    ss, _ = make(tmp_path)
    cid = course(ss)
    m = ss.add_module(cid, 0, "M", "")
    lid = ss.add_lesson(cid, m, 0, "L", "g")
    with pytest.raises(Validation):
        ss.set_lesson(lid, status="weird")
    with pytest.raises(NotFound):
        ss.get_lesson("nope")
    with pytest.raises(NotFound):
        ss.get_course("nope")


def test_sources_notes_quiz_cards_progress_events(tmp_path):
    ss, _ = make(tmp_path)
    cid = course(ss)
    m = ss.add_module(cid, 0, "M", "")
    lid = ss.add_lesson(cid, m, 0, "L", "g")
    sid = ss.add_source(cid, "https://example.com/a", "A", trust="official", text="body")
    assert ss.add_source(cid, "https://example.com/a", "A") == sid       # same url is one source
    nid = ss.add_note(cid, sid, m, "A bridge joins containers.", kind="definition")
    assert ss.list_notes(cid, module=m)[0]["id"] == nid and ss.list_sources(cid)[0]["trust"] == "official"
    ss.add_quiz(cid, m, lid, {"question": "q", "options": ["a", "b"], "answer": 1, "why": "w"})
    assert ss.list_quiz(cid, module=m)[0]["q"]["answer"] == 1
    card = ss.add_card(cid, lid, "front", "back")
    assert ss.list_cards(cid)[0]["id"] == card and ss.list_cards(cid)[0]["reps"] == 0
    ss.save_progress(cid, lid, section_idx=2, done=False)
    ss.save_progress(cid, lid, section_idx=4, done=True, quiz_score=0.8)
    p = ss.get_progress(cid)
    assert p[lid]["section_idx"] == 4 and p[lid]["done"] and p[lid]["quiz_score"] == 0.8
    ss.add_event(cid, lid, "ask", "why?")
    assert ss.list_events(cid)[0]["kind"] == "ask"
    ss.delete_course(cid)
    with pytest.raises(NotFound):
        ss.get_course(cid)
    assert ss.list_lessons(cid) == [] and ss.list_sources(cid) == []


def test_restart_marks_active_courses_interrupted_but_keeps_waiting_ones(tmp_path):
    ss, _ = make(tmp_path)
    a, b, c = course(ss), course(ss), course(ss)
    ss.move(a, "writing")
    ss.move(b, "waiting")
    ss.move(c, "done")
    m = ss.add_module(a, 0, "M", "")
    lid = ss.add_lesson(a, m, 0, "L")
    ss.set_lesson(lid, status="writing")
    assert ss.mark_interrupted() == 1
    assert ss.get_course(a)["status"] == "interrupted" and ss.get_course(b)["status"] == "waiting" and ss.get_course(c)["status"] == "done"
    assert ss.get_lesson(lid)["status"] == "todo"
