"""PST-03 / ST-5.5: a study course shows on the work board with its modules as the plan checklist and can be cancelled."""
from types import SimpleNamespace

from kai.work import study_rows


def fake(courses):
    return SimpleNamespace(board=lambda n=40: courses)


def course(**kw):
    base = {"id": "c1", "topic": "docker", "subject": "Docker networking", "status": "writing", "step": "Writing lesson 3 of 9", "session": "s1",
            "created": "2026-10-09T10:00:00+00:00", "updated": "2026-10-09T10:05:00+00:00", "finished": None, "progress": 0.3,
            "modules": [{"title": "Basics", "status": "ready"}, {"title": "Basics", "status": "writing"}, {"title": "Networks", "status": "todo"}]}
    return {**base, **kw}


def test_rows_show_module_plan_and_cancel():
    r = study_rows(fake([course()]))[0]
    assert r["source"] == "study" and r["status"] == "running" and r["link"] == "/study/c1" and r["cancel"] is True
    assert r["title"] == "Study course: Docker networking" and r["step"].startswith("Writing lesson 3")
    assert r["plan"] == ["Basics", "Basics (2)", "Networks"]
    assert r["plan_status"] == {"Basics": "done", "Basics (2)": "running", "Networks": "todo"}
    assert r["progress"] == 0.3


def test_status_words_map_to_the_board_vocabulary():
    got = {s: study_rows(fake([course(status=s, finished="2026-10-09T11:00:00+00:00")]))[0] for s in ("waiting", "done", "interrupted", "cancelled")}
    assert got["waiting"]["status"] == "waiting" and got["done"]["status"] == "done" and got["done"]["progress"] == 1.0
    assert got["interrupted"]["status"] == "failed" and got["cancelled"]["status"] == "cancelled" and got["done"]["cancel"] is False
