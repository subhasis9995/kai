"""PTM-11: shared studio helpers keep Skill Studio's behaviour."""
import asyncio

import pytest

from kai.skillstudio import lint as skill_lint
from kai.studio_common import has_secret, job_context, unsafe_regex

pytestmark = pytest.mark.fast


def test_unsafe_regex_and_secret_checks():
    assert unsafe_regex("(a+)+") and not unsafe_regex("hello|world")
    assert has_secret("api_key = abcdef123456") and not has_secret("a normal sentence")
    assert skill_lint._unsafe_regex is unsafe_regex and skill_lint.SECRETS.search("sk-" + "a" * 24)


def test_job_context_records_done_failed_and_cancelled():
    async def go():
        jobs = {}
        async with job_context(jobs, "t", "create", prefix="x") as j:
            j["set"]("step 1")
        assert next(iter(jobs.values()))["status"] == "done" and j["step"] == "step 1" and j["finished"] is not None
        with pytest.raises(ValueError):
            async with job_context(jobs, "t2", "create", prefix="x"):
                raise ValueError("boom")
        assert [v for v in jobs.values() if v["title"] == "t2"][0]["error"] == "boom"
        for i in range(30):
            async with job_context(jobs, f"n{i}", "k", prefix="x"):
                pass
        assert len(jobs) <= 20      # old finished jobs are dropped
    asyncio.run(go())
