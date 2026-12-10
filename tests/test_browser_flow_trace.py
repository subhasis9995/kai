"""PB-03 / BF-Q2: the real Amazon run (analysis section 1), replayed with a scripted model against the "shop" fixture.

The model's choices are copied from the recorded trace, with refs replaced by element names: open, snapshot x2, type the query
WITHOUT submitting, click a nav link, snapshot, click the same link three times, type the query again (four times, with snapshots
between), a variant query, then snapshots forever. A human approves every review that comes up, like the user did."""
from tests.test_browser_flow_repro import (
    J,
    Script,
    actions,
    approve_and_resume,
    cleanup,  # noqa: F401 - fixture
    make_flow,
    ref_in,
    site,  # noqa: F401 - fixture
    skip_if_no_browser,
)

SEARCH = r"(?:searchbox|textbox|combobox)"


def named(tool, role, name, **args):
    """A step that targets an element by role+name from the newest snapshot; if it is not on the page, takes a snapshot instead
    (what a model does when it cannot find what it wants)."""
    def step(prompt):
        try:
            return J(tool, {"ref": ref_in(prompt, role, name), **args})
        except AssertionError:
            return J("browser_snapshot")
    return step


def amazon_trace(base):
    snap, full = J("browser_snapshot"), J("browser_snapshot", {"mode": "full"})
    return [J("browser_open", {"url": base + "/shop"}), full, full,
            named("browser_type", SEARCH, "Search shop", text="mobiles", clear=True),
            named("browser_click", "link", "Today's Deals"), snap,
            named("browser_click", "link", "All categories"), snap,
            named("browser_click", "link", "All categories"), named("browser_click", "link", "All categories"), snap,
            named("browser_type", SEARCH, "Search shop", text="mobiles", clear=True), snap, snap,
            J("browser_snapshot", {"mode": "tree"}), J("browser_snapshot", {"mode": "tree"}),
            named("browser_type", SEARCH, "Search shop", text="mobiles", clear=True), snap, snap,
            named("browser_type", SEARCH, "Search shop", text="mobiles for sale", clear=True)]


def test_amazon_trace_replay_needs_few_approvals_and_stops_early(tmp_path, site, cleanup):  # noqa: F811
    script = Script(amazon_trace(site.base), tail=lambda p, i: J("browser_snapshot", {"mode": "tree"}))
    b = make_flow(tmp_path, site, asks=script)
    cleanup.append(b)
    skip_if_no_browser(b)
    run = b.runs.start("open the shop and search latest offers on mobiles")
    approvals = approve_and_resume(b, run["id"], limit=40)
    got = b.runs.get(run["id"])
    n = len(actions(got["history"]))
    summary = f"status={got['status']} approvals={approvals} actions={n} steps_field={got['steps']}"
    assert got["status"] in ("done", "stalled", "needs_user", "max_steps") and approvals <= 2 and n <= 30, summary
