"""PCH-07: follow-ups on jobs started from chat stay on that job."""
from types import SimpleNamespace

from kai.jobfocus import StockJobControl, stock_follow_up
from kai.onebrain.request import Request

DONE = {"id": "s1", "query": "HDFC Bank", "symbol": "HDFCBANK", "name": "HDFC Bank Ltd", "status": "done", "session": "c1",
        "finished_at": "2026-11-30T10:00:00+00:00"}


class Reviews:
    def __init__(self, rows):
        self.rows = rows

    def list(self, limit=30):
        return self.rows

    def get(self, rid, full=False):
        return {**DONE, "markdown": "## HDFC Bank\nDebt to equity 0.9. Verdict HOLD."}


def test_follow_up_detection():
    r = DONE
    assert stock_follow_up(r, "what about its debt?")
    assert stock_follow_up(r, "why is HDFC Bank a hold?")
    assert stock_follow_up(r, "should I buy this stock now?")
    assert not stock_follow_up(r, "review it again with the latest news")      # a new review
    assert not stock_follow_up(r, "what is the weather in Puri?")              # unrelated
    assert not stock_follow_up(r, "write a blog about kafka")


async def test_stock_question_is_answered_from_the_report():
    chat = SimpleNamespace(stocks=Reviews([DONE]))
    d = await StockJobControl(chat).handle("c1", "what about its debt?", Request.from_text("what about its debt?"))
    assert d is not None and d.shape == "grounded" and "Debt to equity 0.9" in d.arg and d.capability == "stock_analysis"


async def test_other_chats_review_is_ignored():
    chat = SimpleNamespace(stocks=Reviews([{**DONE, "session": "other"}]))
    assert await StockJobControl(chat).handle("c1", "what about its debt?", Request.from_text("what about its debt?")) is None


async def test_running_review_is_not_answered_from():
    chat = SimpleNamespace(stocks=Reviews([{**DONE, "status": "running"}]))
    assert await StockJobControl(chat).handle("c1", "what about its debt?", Request.from_text("what about its debt?")) is None
