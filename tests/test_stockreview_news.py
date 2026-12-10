"""PS-14 / S-N4: dated news for a review - buckets, de-duplication, ordering, and a dead search never breaks the run."""
import datetime

from kai.stockreview.news import gather_news, newest_date, search_news

TODAY = datetime.date(2026, 10, 7)


class FakeDDGS:
    def __init__(self, rows=None, boom=None):
        self.rows, self.boom, self.calls = rows or {}, boom, []

    def news(self, query, region=None, safesearch=None, timelimit=None, max_results=None):
        self.calls.append({"q": query, "timelimit": timelimit, "n": max_results})
        if self.boom:
            raise self.boom
        return self.rows.get(query) or next(iter(self.rows.values()), [])


def item(title, date="2026-10-01T13:30:00+00:00", url=None, body="b" * 400, source="Src"):
    return {"title": title, "date": date, "url": url or f"https://x.test/{title}", "body": body, "source": source}


async def test_search_news_returns_trimmed_dated_items():
    d = FakeDDGS({"q": [item("A"), item("B", date="2026-09-01T00:00:00+00:00")]})
    rows = await search_news("q", n=5, ddgs=d)
    assert [r["title"] for r in rows] == ["A", "B"]                  # newest first
    assert rows[0]["date"] == "2026-10-01" and len(rows[0]["body"]) <= 260 and rows[0]["source"] == "Src"


async def test_a_failing_search_is_an_empty_list_not_an_exception():
    assert await search_news("q", ddgs=FakeDDGS(boom=RuntimeError("rate limited"))) == []


async def test_gather_news_builds_all_buckets_dedupes_urls_and_marks_bank_queries():
    shared = item("Same story", url="https://x.test/same")
    d = FakeDDGS({"x": [shared, item("Other")]})
    got = await gather_news("HDFC Bank", "bank", TODAY, ddgs=d)
    assert set(got) == {"company", "people", "results", "regulatory", "macro", "bank"}
    for bucket in got.values():
        urls = [i["url"] for i in bucket]
        assert len(urls) == len(set(urls))
    qs = " | ".join(c["q"] for c in d.calls)
    assert "HDFC Bank" in qs and "NPA" in qs and "2026" in qs


async def test_non_bank_has_no_bank_bucket_queries():
    d = FakeDDGS({"x": [item("A")]})
    got = await gather_news("Reliance Industries", "company", TODAY, ddgs=d)
    assert got["bank"] == [] and not any("NPA" in c["q"] for c in d.calls)


def test_newest_date_over_buckets():
    got = {"company": [{"date": "2026-10-01"}], "macro": [{"date": "2026-10-06"}, {"date": ""}], "people": []}
    assert newest_date(got["company"]) == datetime.date(2026, 10, 1)
    assert newest_date(got["macro"]) == datetime.date(2026, 10, 6)
    assert newest_date([]) is None


async def test_items_dated_after_tomorrow_are_dropped_as_untrustworthy():
    d = FakeDDGS({"x": [item("Reliance Fine", date="2026-10-06T00:00:00+00:00"), item("Reliance Mis-dated", date="2026-11-08T00:00:00+00:00", url="https://x.test/future")]})
    got = await gather_news("Reliance Industries", "company", TODAY, ddgs=d, fetch=_no_fetch)
    titles = {i["title"] for b in got.values() for i in b}
    assert "Reliance Fine" in titles and "Reliance Mis-dated" not in titles


async def _no_fetch(url):
    return ""


async def test_bank_and_results_articles_are_read_in_full_and_attached_as_text():
    pages = []

    async def fetch(url):
        pages.append(url)
        return "Gross NPA 1.17% and net NPA 0.34%. " * 3

    d = FakeDDGS({"x": [item("HDFC Bank A", url="https://x.test/1"), item("HDFC Bank B", url="https://x.test/2"), item("HDFC Bank C", url="https://x.test/3")]})
    got = await gather_news("HDFC Bank", "bank", TODAY, ddgs=d, fetch=fetch)
    assert all("NPA" in i.get("text", "") for i in got["bank"][:2]) and "text" not in got["bank"][2]
    assert got["company"] and "text" not in got["company"][0]            # company news is not read in full


async def test_a_page_that_cannot_be_read_just_has_no_text():
    async def fetch(url):
        raise RuntimeError("blocked")
    got = await gather_news("HDFC Bank", "bank", TODAY, ddgs=FakeDDGS({"x": [item("HDFC Bank A")]}), fetch=fetch)
    assert got["bank"] and "text" not in got["bank"][0]


async def test_news_that_does_not_name_the_company_is_dropped_but_macro_news_is_kept():
    d = FakeDDGS({"x": [item("Reliance Jio adds users"), item("DeepSeek launches a model"), item("Cricket squad announced")]})
    got = await gather_news("Reliance Industries Ltd", "company", TODAY, ddgs=d, fetch=_no_fetch)
    assert [i["title"] for i in got["company"]] == ["Reliance Jio adds users"]
    assert len(got["macro"]) == 3                                   # the world-news bucket is not about one company


async def test_every_distinctive_word_of_a_two_word_name_must_appear():
    d = FakeDDGS({"x": [item("Tata Motors sales rise"), item("Tata Steel profit falls")]})
    got = await gather_news("Tata Motors Ltd", "company", TODAY, ddgs=d, fetch=_no_fetch)
    assert [i["title"] for i in got["company"]] == ["Tata Motors sales rise"]


async def test_people_news_is_kept_when_it_names_a_role_even_if_it_never_says_the_company():
    d = FakeDDGS({"x": [item("Mukesh Ambani steps back as chairman"), item("Cricket squad announced")]})
    got = await gather_news("Reliance Industries Ltd", "company", TODAY, ddgs=d, fetch=_no_fetch)
    assert [i["title"] for i in got["people"]] == ["Mukesh Ambani steps back as chairman"]
    assert got["company"] == []                                          # the company bucket still needs the name
