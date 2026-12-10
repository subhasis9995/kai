"""PX-32 / X-Q3: perf budgets measured offline (fake CLI, fixture site). Numbers are printed with -s and recorded in
docs/decisions/PX-32-perf-budgets.md; the asserts are generous ceilings to catch regressions, not benchmarks."""
import os
import statistics
import sys
import time

import pytest

from kai.config import Config
from kai.delegate import Delegate
from kai.store import Store

FAKE_CLI = '''import json, sys
print(json.dumps({"type": "system", "subtype": "init", "session_id": "s"}), flush=True)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok", "session_id": "s",
                  "total_cost_usd": 0.0, "usage": {"input_tokens": 1, "output_tokens": 1}}), flush=True)
'''


async def test_delegate_spawn_overhead_with_a_real_subprocess(tmp_path, capsys):
    script = tmp_path / "fakeclaude.py"
    script.write_text(FAKE_CLI)
    wrapper = tmp_path / ("fakeclaude.cmd" if os.name == "nt" else "fakeclaude")
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n' if os.name != "nt" else f'@"{sys.executable}" "{script}" %*\n')
    wrapper.chmod(0o755)
    st = Store(tmp_path / "d.db")
    root = tmp_path / "proj"
    root.mkdir()
    st.set_setting("delegate.roots", [str(root)])
    d = Delegate(Config(claude_bin=str(wrapper)), st)
    # bare interpreter start-up is the floor: what the delegate adds on top is the overhead
    floor = []
    for _ in range(5):
        t = time.perf_counter()
        os.system(f'"{sys.executable}" -c pass')  # noqa: S605
        floor.append(time.perf_counter() - t)
    runs = []
    for _ in range(5):
        t = time.perf_counter()
        job = await d.submit("x", str(root))
        done = await d.wait(job["id"])
        runs.append(time.perf_counter() - t)
        assert done["status"] == "done"
    med_run, med_floor = statistics.median(runs), statistics.median(floor)
    with capsys.disabled():
        print(f"\nPX-32 delegate: job round trip median {med_run * 1000:.0f} ms vs bare python start {med_floor * 1000:.0f} ms "
              f"(overhead {max(0.0, med_run - med_floor * 2) * 1000:.0f} ms over two interpreter starts)")
    assert med_run < 5.0


pytest.importorskip("playwright.async_api")


def test_replay_disk_use_per_minute_of_recording(tmp_path, capsys):
    from kai.browser.fixtures import FixtureSite
    from kai.browser.manager import BrowserManager
    from kai.browser.replay import ReplayRecorder
    site = FixtureSite().start()
    m = BrowserManager(tmp_path / "b", allow_hosts=["127.0.0.1"])
    try:
        sid = m.open(site.base + "/scroll")["id"]
    except Exception as e:  # noqa: BLE001
        m.close_all()
        site.stop()
        pytest.skip(f"no usable browser: {e}")
    try:
        rec = ReplayRecorder(m.root / "replays", m, min_interval=0.5)
        rec.start("perf", sid)
        t0 = time.monotonic()
        while time.monotonic() - t0 < 6:  # keep the page changing so frames keep coming
            m.scroll(sid, 700)
            time.sleep(0.25)
            m.scroll(sid, -700)
            time.sleep(0.25)
        info = rec.stop("perf")
        d = m.root / "replays" / "perf"
        size = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
        secs = time.monotonic() - t0
        per_min = size / secs * 60
        with capsys.disabled():
            print(f"\nPX-32 replay: {info['frames']} frames in {secs:.0f}s = {size / 1024:.0f} KiB -> {per_min / 1e6:.1f} MB per recorded minute "
                  f"(~{size / max(1, info['frames']) / 1024:.0f} KiB/frame)")
        assert info["frames"] >= 2 and per_min < 30_000_000  # <= 2 fps JPEG must stay far below 30 MB/min
    finally:
        m.close_all()
        site.stop()
