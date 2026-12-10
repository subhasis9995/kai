"""PST-01 / ST-3.8: study settings have safe defaults and hard caps; the estimate grows with the course."""
from kai.store import Store
from kai.study import settings


def test_defaults_and_caps(tmp_path):
    st = Store(tmp_path / "s.db")
    assert settings.get(st, "study.budget_usd") == 3.0
    assert settings.get(st, "study.images") is False
    st.set_setting("study.budget_usd", 999)
    assert settings.get(st, "study.budget_usd") == settings.HARD["study.budget_usd"]
    st.set_setting("study.max_lessons", "lots")
    assert settings.get(st, "study.max_lessons") == 24
    st.set_setting("study.concurrency", -3)
    assert settings.get(st, "study.concurrency") == 1


def test_estimate_scales_with_lessons():
    assert settings.estimate_usd(20, 5) > settings.estimate_usd(10, 5) > settings.estimate_usd(5, 2)
    assert settings.estimate_usd(10, 3, with_images=True, images=10) > settings.estimate_usd(10, 3)
