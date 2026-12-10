import datetime

import pytest

from kai.errors import Validation
from kai.profile import ProfileStore, detect_lang
from kai.store import Store


def test_defaults(tmp_path):
    p = ProfileStore(Store(tmp_path / "d.db")).get()
    assert p.country == "India" and p.timezone == "Asia/Kolkata" and p.languages == ["en", "bn"]
    assert p.brief_time == "07:30" and p.city == ""


def test_update_persists_and_validates(tmp_path):
    ps = ProfileStore(Store(tmp_path / "d.db"))
    p = ps.update({"name": "Sam", "city": " Kolkata ", "state": "West Bengal", "interests": ["ai", " cricket ", ""],
                   "topics": ["politics", "business", "tech"], "brief_time": "06:45", "tone": "warm"})
    assert p.city == "Kolkata" and p.interests == ["ai", "cricket"] and ps.get().brief_time == "06:45"
    for bad in ({"languages": ["en", "hi"]}, {"timezone": "Mars/Base"}, {"brief_time": "25:00"}, {"brief_time": "7am"},
                {"tone": "rude"}, {"city": "x" * 200}, {"bogus": 1}):
        with pytest.raises(Validation):
            ps.update(bad)
    assert ps.get().brief_time == "06:45"  # failed updates change nothing


def test_language_detection_and_reply_language():
    assert detect_lang("আজ কলকাতার আবহাওয়া কেমন?") == "bn"
    assert detect_lang("What is the weather?") == "en"
    assert detect_lang("kal ki holo? আজ") == "bn"  # any Bengali script wins
    assert detect_lang("") == "en"


def test_context_block_for_prompts(tmp_path):
    ps = ProfileStore(Store(tmp_path / "d.db"))
    ps.update({"name": "Sub", "city": "Kolkata", "state": "West Bengal", "interests": ["ai"], "tone": "concise"})
    d = datetime.date(2026, 9, 25)
    c = ps.context(today=d, user_text="আজকের খবর")
    assert "Sub" in c and "Kolkata" in c and "2026-09-25" in c and "Friday" in c
    assert "Bengali" in c and "concise" in c
    assert "reply in Bengali" not in ps.context(today=d, user_text="hello")
    assert "Hindi" not in c


def test_now_in_profile_timezone(tmp_path):
    ps = ProfileStore(Store(tmp_path / "d.db"))
    utc = datetime.datetime(2026, 9, 25, 20, 0, tzinfo=datetime.UTC)
    assert ps.today(now=utc) == datetime.date(2026, 9, 26)  # 01:30 IST next day
