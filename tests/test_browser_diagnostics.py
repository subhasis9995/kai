"""PB-24 / BF-D5: `GET /api/browser/runs/{id}/diagnostics` - everything needed for a bug report about one run, typed text and secrets redacted."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.test_browser_flow_repro import (
    J,
    Script,
    approve_and_resume,
    cleanup,  # noqa: F401 - fixture
    make_flow,
    ref_in,
    site,  # noqa: F401 - fixture
    skip_if_no_browser,
)

from kai.browser_api import make_browser_api
from kai.errors import install_handlers


def client(b):
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_browser_api(b, b.svc.audit))
    return TestClient(app)


def script(base, text="S3CRET-QUERY"):
    return Script([J("browser_open", {"url": base + "/shop?session=TOPSECRET&q=1"}), J("browser_snapshot"),
                   lambda p: J("browser_type", {"ref": ref_in(p, r"(?:searchbox|textbox|combobox)", "Search shop"), "text": text}),
                   lambda p: J("browser_click", {"ref": ref_in(p, "link", "Today's Deals")}), J("browser_snapshot"), J(final="done")])


@pytest.fixture
def finished(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, asks=script(site.base))
    cleanup.append(b)
    skip_if_no_browser(b)
    rid = b.runs.start("look at the deals")["id"]
    approve_and_resume(b, rid)           # the first typing is reviewed, then the allowance covers the click
    return b, rid


def test_it_summarises_the_run_with_its_counters(finished):
    b, rid = finished
    d = client(b).get(f"/api/browser/runs/{rid}/diagnostics").json()
    run = d["run"]
    assert run["id"] == rid and run["goal"] == "look at the deals" and run["status"] == "done"
    assert run["steps"] >= 5 and run["cycles"] >= 2 and run["approvals"] == 1 and run["start_tier"] == "local"
    assert run["allowed_domains"] == ["127.0.0.1"]
    assert d["timings"]["agent_seconds"] >= 0 and d["timings"]["created"]


def test_the_timeline_lists_every_step_with_its_target(finished):
    b, rid = finished
    d = client(b).get(f"/api/browser/runs/{rid}/diagnostics").json()
    tools = [t["tool"] for t in d["timeline"]]
    assert tools[:3] == ["browser_open", "browser_snapshot", "browser_type"]
    click = next(t for t in d["timeline"] if t["tool"] == "browser_click")
    assert click["target"]["name"] == "Today's Deals"


def test_typed_text_and_url_secrets_are_redacted(finished):
    b, rid = finished
    raw = client(b).get(f"/api/browser/runs/{rid}/diagnostics").text
    assert "S3CRET-QUERY" not in raw and "TOPSECRET" not in raw
    d = client(b).get(f"/api/browser/runs/{rid}/diagnostics").json()
    typed = next(t for t in d["timeline"] if t["tool"] == "browser_type")
    assert typed["args"]["text_len"] == len("S3CRET-QUERY") and "text" not in typed["args"]


def test_the_reviews_of_the_run_are_included(finished):
    b, rid = finished
    d = client(b).get(f"/api/browser/runs/{rid}/diagnostics").json()
    assert len(d["reviews"]) == 1
    rv = d["reviews"][0]
    assert rv["tool"] == "browser_type" and rv["status"] == "executed" and "first 'interact'" in rv["reason"] and rv["domain"] == "127.0.0.1"
    assert "Search shop" in rv["summary"] and "chars" in rv["summary"] and "S3CRET" not in rv["summary"]


def test_grants_and_escalation_are_reported(finished):
    b, rid = finished
    d = client(b).get(f"/api/browser/runs/{rid}/diagnostics").json()
    assert d["grants"]["run_allowance"] == ["127.0.0.1"] and d["grants"]["stored"] == []
    assert d["escalation"] == {"start_tier": "local", "escalated": False}


def test_the_history_tail_is_bounded_and_redacted(finished):
    b, rid = finished
    d = client(b).get(f"/api/browser/runs/{rid}/diagnostics").json()
    assert len(d["history_tail"]) <= 20 and all(len(line) <= 300 for line in d["history_tail"])
    assert "TOPSECRET" not in " ".join(d["history_tail"])


def test_an_unknown_run_is_a_404(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, asks=lambda k, p: J(final="x"))
    cleanup.append(b)
    skip_if_no_browser(b)
    assert client(b).get("/api/browser/runs/nope/diagnostics").status_code == 404


def test_a_run_that_is_still_waiting_can_be_diagnosed_too(tmp_path, site, cleanup):  # noqa: F811
    b = make_flow(tmp_path, site, asks=script(site.base))
    cleanup.append(b)
    skip_if_no_browser(b)
    rid = b.runs.start("look at the deals")["id"]
    d = client(b).get(f"/api/browser/runs/{rid}/diagnostics").json()
    assert d["run"]["status"] == "awaiting_review" and d["reviews"][0]["status"] == "pending"
