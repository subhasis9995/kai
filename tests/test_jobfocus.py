from __future__ import annotations

import pytest

from kai.jobfocus import (
    BlogJobControl,
    JobControl,
    JobFocus,
    ResearchJobControl,
    StudyJobControl,
    ThreadControl,
)
from kai.onebrain.brain import Decision
from kai.onebrain.request import Request


class DummyControl:
    def __init__(self, source: str, result: Decision | None = None) -> None:
        self.source = source
        self.result = result
        self.called = False

    async def handle(self, session: str, text: str, req: Request) -> Decision | None:
        self.called = True
        return self.result


@pytest.mark.asyncio
async def test_job_focus_first_non_none_wins():
    req = Request.from_text("hello", session="s1")
    d1 = Decision(req, "shape1", "hello")
    c1 = DummyControl("source1", None)
    c2 = DummyControl("source2", d1)
    c3 = DummyControl("source3", Decision(req, "shape3", "hello"))

    focus = JobFocus([c1, c2, c3])
    res = await focus.handle("s1", "hello", req)

    assert res is d1
    assert c1.called is True
    assert c2.called is True
    assert c3.called is False  # stops at first non-None


@pytest.mark.asyncio
async def test_job_focus_all_none_returns_none():
    req = Request.from_text("hello", session="s1")
    c1 = DummyControl("source1", None)
    c2 = DummyControl("source2", None)

    focus = JobFocus([c1, c2])
    res = await focus.handle("s1", "hello", req)

    assert res is None
    assert c1.called is True
    assert c2.called is True


def test_control_protocol_and_sources():
    c = DummyControl("test")
    assert isinstance(c, JobControl)
    assert StudyJobControl.source == "study"
    assert BlogJobControl.source == "blog"
    assert ResearchJobControl.source == "research"
    assert ThreadControl.source == "thread"
