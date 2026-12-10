import pytest

from kai.cards import CardStore
from kai.errors import NotFound, Validation
from kai.store import Store


@pytest.fixture
def cs(tmp_path):
    return CardStore(Store(tmp_path / "d.db"))


def add(cs, **kw):
    d = dict(day="2026-09-25", kind="news", category="politics", title="T", body="B")
    d.update(kw)
    return cs.add(**d)


def test_add_get_roundtrip(cs):
    cid = add(cs, title="Budget passed", body="**Body** text", sources=[{"n": 1, "title": "The Hindu", "url": "https://h/1"}],
              tier="web", tokens=120)
    c = cs.get(cid)
    assert c["title"] == "Budget passed" and c["sources"][0]["url"] == "https://h/1"
    assert c["starred"] == 0 and c["read"] == 0 and c["tier"] == "web" and c["kind"] == "news"


def test_uid_makes_add_idempotent(cs):
    a = add(cs, uid="brief:2026-09-25:politics")
    b = add(cs, uid="brief:2026-09-25:politics", title="changed")
    assert a == b and len(cs.list()) == 1 and cs.get(a)["title"] == "T"  # first write wins
    assert cs.upsert(uid="brief:2026-09-25:politics", day="2026-09-25", kind="news", category="politics",
                     title="fresh", body="B") == a
    assert cs.get(a)["title"] == "fresh"


def test_list_filters_and_order(cs):
    add(cs, title="a", category="politics")
    add(cs, title="b", category="tech")
    add(cs, title="c", day="2026-09-24", category="tech")
    add(cs, title="g", kind="greeting", category="greeting")
    assert {c["title"] for c in cs.list(day="2026-09-25")} == {"a", "b", "g"}
    assert [c["title"] for c in cs.list(day="2026-09-25", category="tech")] == ["b"]
    assert [c["title"] for c in cs.list(kind="greeting")] == ["g"]
    # greeting first, then unread by id
    assert cs.list(day="2026-09-25")[0]["title"] == "g"


def test_read_star_dismiss(cs):
    cid = add(cs)
    cs.mark_read(cid)
    cs.star(cid, True)
    assert cs.get(cid)["read"] == 1 and cs.get(cid)["starred"] == 1
    assert cs.list(starred=True)[0]["id"] == cid
    cs.dismiss(cid)
    assert cs.list() == [] and len(cs.list(include_dismissed=True)) == 1
    assert cs.counts("2026-09-25")["unread"] == 0


def test_days_archive_with_counts(cs):
    add(cs, day="2026-09-25")
    add(cs, day="2026-09-25", title="x")
    add(cs, day="2026-09-23")
    days = cs.days()
    assert [d["day"] for d in days] == ["2026-09-25", "2026-09-23"] and days[0]["count"] == 2


def test_search_text(cs):
    add(cs, title="Monsoon delays in Kolkata", body="Heavy rain expected")
    add(cs, title="Sensex closes higher", body="Banks lead gains")
    assert [c["title"] for c in cs.list(q="kolkata")] == ["Monsoon delays in Kolkata"]
    assert len(cs.list(q="rain")) == 1 and cs.list(q="nothing-here") == []
    assert len(cs.list(q="100%_")) == 0  # LIKE wildcards are escaped


def test_validation_and_notfound(cs):
    with pytest.raises(Validation):
        add(cs, day="25-09-2026")
    with pytest.raises(Validation):
        add(cs, kind="bogus")
    with pytest.raises(Validation):
        add(cs, title="")
    with pytest.raises(NotFound):
        cs.get(999)
    with pytest.raises(NotFound):
        cs.star(999, True)


def test_body_length_capped(cs):
    cid = add(cs, body="x" * 100000)
    assert len(cs.get(cid)["body"]) <= 20000
