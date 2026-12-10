"""Tool output cache (RT-04 / PRT-04, AG-2): evict only above 70 % of the budget, store once per (run, index), keep the
newest RESULT and the newest page snapshot, leave a preview + ref the model can read back with `tool_output`."""
import datetime
import sqlite3

import pytest

from kai.memory_cortex import tool_output_tool
from kai.tool_cache import PREVIEW, ToolCache, focus_output

pytestmark = pytest.mark.fast


def test_tool_cache_store_and_get(tmp_path):
    cache = ToolCache(db_path=tmp_path / "tool_cache.db")
    ref_id = cache.store("web_search", "A" * 1500)
    assert ref_id.startswith("tc_")
    assert cache.get(ref_id) == "A" * 1500
    assert cache.get("tc_000000000000") is None
    assert cache.get("../../etc/passwd") is None


async def test_no_eviction_under_the_budget(tmp_path):
    cache = ToolCache(db_path=tmp_path / "tc.db")
    hist = ["ACTION a {}", "RESULT " + "X" * 1200, "ACTION b {}", "RESULT " + "Y" * 1200]
    assert await cache.evict(hist, run_key="r", budget_chars=10000) == hist
    assert not (tmp_path / "tc.db").exists()   # nothing stored, the db is not even created


async def test_eviction_keeps_newest_result_and_newest_snapshot_and_stores_once(tmp_path, monkeypatch):
    cache = ToolCache(db_path=tmp_path / "tc.db")
    stores = []
    real = cache.store
    monkeypatch.setattr(cache, "store", lambda name, body: stores.append(name) or real(name, body))
    snap = "RESULT <<<UNTRUSTED source=browser\nELEMENTS:\n[e1] button " + "s" * 3000 + "\n>>>"
    hist = ["ACTION web_search {}", "RESULT " + "X" * 3000,
            "ACTION browser_snapshot {}", snap,
            "ACTION browser_type {}", "RESULT typed 3 characters into e2 " + "t" * 3000]
    out = await cache.evict(hist, run_key="r1", budget_chars=6000)
    assert "read with tool_output ref=tc_" in out[1] and len(out[1]) < PREVIEW + 120
    assert out[3] == snap and out[5] == hist[5]           # newest snapshot and newest RESULT stay whole
    ref = out[1].split("ref=")[1].rstrip("]")
    assert cache.get(ref) == "X" * 3000
    again = await cache.evict(hist + ["ACTION x {}", "RESULT short"], run_key="r1", budget_chars=6000)
    assert again[1] == out[1] and stores.count("web_search") == 1   # memoised by (run, index): stored once
    cache.forget("r1")


async def test_untrusted_preview_keeps_its_delimiters(tmp_path):
    cache = ToolCache(db_path=tmp_path / "tc.db")
    hist = ["ACTION read_page {}", "RESULT <<<UNTRUSTED source=web\n" + "p" * 4000 + "\n>>>", "ACTION t {}", "RESULT ok"]
    out = await cache.evict(hist, run_key="r", budget_chars=3000)
    assert out[1].startswith("RESULT <<<UNTRUSTED source=web\n") and "\n>>>" in out[1]


def test_tool_output_reads_back_and_focuses(tmp_path):
    cache = ToolCache(db_path=tmp_path / "tc.db")
    ref = cache.store("read_page", "intro\nThe fare is Rs 450 for sleeper.\nfooter\n" + "noise\n" * 500)
    t = tool_output_tool(cache)
    assert t.risk.name == "READ" and t.untrusted_output
    assert "Rs 450" in t.handler(ref=ref, focus="fare sleeper") and "noise\nnoise\nnoise" not in focus_output(
        cache.get(ref), "fare")
    assert len(t.handler(ref=ref)) <= 6000


def test_tool_cache_purge_older_than(tmp_path):
    db_path = tmp_path / "tool_cache.db"
    cache = ToolCache(db_path=db_path)
    fresh_id = cache.store("web_search", "fresh result")
    old_date = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=10)).isoformat()
    with sqlite3.connect(db_path) as conn:
        conn.execute("INSERT INTO tool_cache (ref_id, tool_name, full_output, created_at) VALUES (?, ?, ?, ?)",
                     ("tc_0123456789ab", "web_search", "old result", old_date))
    assert cache.get("tc_0123456789ab") == "old result"
    assert cache.purge_older_than(days=7) == 1
    assert cache.get("tc_0123456789ab") is None and cache.get(fresh_id) == "fresh result"
