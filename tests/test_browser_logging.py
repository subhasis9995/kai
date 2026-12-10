"""PB-24 / BF-D4: one structured INFO line per browser step (no typed text), and the harmless Windows "connection lost on close" noise is not
an ERROR any more while real faults still are."""
import asyncio
import logging

import pytest
from tests.test_browser_flow_repro import (
    J,
    Script,
    cleanup,  # noqa: F401 - fixture
    make_flow,
    ref_in,
    site,  # noqa: F401 - fixture
    skip_if_no_browser,
)

from kai.runtime import loop_exception_handler


def ctx_of(records):
    return [r.ctx for r in records if getattr(r, "ctx", None) and r.getMessage() == "browser step"]


# ---- the loop exception handler -------------------------------------------------------------------------------------------

def handler_records(caplog, exc, message="Exception in callback _ProactorBasePipeTransport._call_connection_lost()"):
    with caplog.at_level(logging.DEBUG, logger="kai.runtime"):
        loop_exception_handler(asyncio.new_event_loop(), {"exception": exc, "message": message})
    return [r for r in caplog.records if r.name == "kai.runtime"]


@pytest.mark.parametrize("exc", [ConnectionResetError(10054, "forcibly closed"), ConnectionAbortedError("aborted"), BrokenPipeError("pipe")])
def test_the_windows_close_noise_is_demoted_to_debug(caplog, exc):
    recs = handler_records(caplog, exc)
    assert recs and all(r.levelno == logging.DEBUG for r in recs)


def test_a_connection_error_in_other_code_is_still_an_error(caplog):
    recs = handler_records(caplog, ConnectionResetError("boom"), message="Task exception was never retrieved")
    assert recs and recs[0].levelno == logging.ERROR


def test_other_exceptions_in_the_same_callback_are_still_errors(caplog):
    recs = handler_records(caplog, RuntimeError("real fault"))
    assert recs and recs[0].levelno == logging.ERROR


def test_cancellation_is_still_ignored(caplog):
    assert handler_records(caplog, asyncio.CancelledError()) == []


# ---- one line per browser step ------------------------------------------------------------------------------------------

def search_script(base, secret):
    return Script([J("browser_open", {"url": base + "/shop"}), J("browser_snapshot"),
                   lambda p: J("browser_type", {"ref": ref_in(p, r"(?:searchbox|textbox|combobox)", "Search shop"), "text": secret}),
                   J("browser_click", {"ref": "e999"}), J(final="done")])


def test_every_step_logs_one_structured_line_without_the_typed_text(tmp_path, site, cleanup, caplog):  # noqa: F811
    secret = "S3CRET-TEXT-9"
    b = make_flow(tmp_path, site, interact=True, asks=search_script(site.base, secret))
    cleanup.append(b)
    skip_if_no_browser(b)
    with caplog.at_level(logging.INFO, logger="kai.browser.runs"):
        rid = b.runs.start("search")["id"]
    lines = ctx_of(caplog.records)
    assert [c["tool"] for c in lines][:4] == ["browser_open", "browser_snapshot", "browser_type", "browser_click"]
    first = lines[0]
    assert first["run"] == rid and first["step"] == 1 and first["status"] == "ok" and first["host"] == "127.0.0.1" and isinstance(first["ms"], int)
    assert secret not in caplog.text and secret not in str(lines)


def test_a_failed_step_carries_its_error_code(tmp_path, site, cleanup, caplog):  # noqa: F811
    b = make_flow(tmp_path, site, interact=True, asks=search_script(site.base, "x"))
    cleanup.append(b)
    skip_if_no_browser(b)
    with caplog.at_level(logging.INFO, logger="kai.browser.runs"):
        b.runs.start("search")
    bad = [c for c in ctx_of(caplog.records) if c["tool"] == "browser_click"][0]
    assert bad["status"] == "error" and bad["code"] == "STALE_REF"


def test_a_step_waiting_for_review_logs_the_review_id(tmp_path, site, cleanup, caplog):  # noqa: F811
    script = Script([J("browser_open", {"url": site.base + "/shop"}), J("browser_snapshot"),
                     lambda p: J("browser_click", {"ref": ref_in(p, "link", "Today's Deals")})])
    b = make_flow(tmp_path, site, asks=script)
    cleanup.append(b)
    skip_if_no_browser(b)
    with caplog.at_level(logging.INFO, logger="kai.browser.runs"):
        rid = b.runs.start("deals")["id"]
    step = [c for c in ctx_of(caplog.records) if c["tool"] == "browser_click"][0]
    assert step["status"] == "review" and step["review_id"] == b.runs.get(rid)["review_id"]


def test_the_log_line_names_the_element_but_never_a_url_query(tmp_path, site, cleanup, caplog):  # noqa: F811
    script = Script([J("browser_open", {"url": site.base + "/shop/search?q=mobiles&token=ABC123"}), J(final="done")])
    b = make_flow(tmp_path, site, interact=True, asks=script)
    cleanup.append(b)
    skip_if_no_browser(b)
    with caplog.at_level(logging.INFO, logger="kai.browser.runs"):
        b.runs.start("open")
    assert "ABC123" not in caplog.text and "mobiles" not in caplog.text
