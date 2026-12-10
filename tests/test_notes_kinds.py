"""PNT-12 / NT-5: what kind of intent a note is, and the day the user wants to do it."""
from __future__ import annotations

import datetime

import pytest

from kai.notes.kinds import classify_note, parse_do_on

MON = datetime.date(2026, 10, 12)       # a Monday


@pytest.mark.parametrize("text,kind", [
    ("I need to write a blog on AI agents", "blog"),
    ("draft a technical blog about Raft", "blog"),
    ("I want to study linear algebra", "study"),
    ("learn Rust ownership this month", "study"),
    ("look at Infosys stock before results", "stock"),
    ("check HDFC bank share price trend", "stock"),
    ("research vector databases and compare them", "research"),
    ("investigate why our p99 latency doubled", "research"),
    ("build an app that tracks my gym sets", "app"),
    ("write a Telegram bot for standup notes", "app"),
    ("buy milk", "other"),
    ("call mom", "other"),
])
def test_classify_note(text, kind):
    assert classify_note(text) == kind


@pytest.mark.parametrize("text,day", [
    ("not today, do it tomorrow", "2026-10-13"),
    ("no, remind me on friday", "2026-10-16"),
    ("later - next week", "2026-10-19"),
    ("let's do this on 2026-11-02", "2026-11-02"),
    ("monday", "2026-10-19"),                      # today is Monday: the next one
    ("today", "2026-10-12"),
    ("not now", ""),
    ("write a blog on tomorrowland", ""),           # a word inside another word is not a date
])
def test_parse_do_on(text, day):
    assert parse_do_on(text, today=MON) == day
