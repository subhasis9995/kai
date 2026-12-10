import asyncio

import httpx
import pytest

from kai.llama_server import LlamaServer
from kai.local_models import LocalModels


class FakePopen:
    """asyncio.subprocess.Process-like fake: pid, returncode, terminate/kill, awaitable wait()."""
    instances = []

    def __init__(self, cmd, **kw):
        self.cmd, self.kw = cmd, kw
        self.pid = 4000 + len(FakePopen.instances)
        self.returncode = None
        self.terminated = self.killed = False
        FakePopen.instances.append(self)
        out = kw.get("stdout")
        if out is not None and hasattr(out, "write"):
            out.write(b"llama-server starting" + bytes([10]))
            out.flush()

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def kill(self):
        self.killed = True
        self.returncode = -9

    async def wait(self):
        while self.returncode is None:
            await asyncio.sleep(0.001)
        return self.returncode


class StubbornPopen(FakePopen):
    def terminate(self):
        self.terminated = True          # ignores SIGTERM: stays alive until kill()


@pytest.fixture(autouse=True)
def _reset():
    FakePopen.instances = []
    yield


def env(tmp_path, binary=True, health=(503, 200), popen=FakePopen, die_on_start=False):
    models = LocalModels(tmp_path / "models")
    (tmp_path / "models").mkdir()
    for n in ("a.gguf", "b.gguf"):
        (tmp_path / "models" / n).write_bytes(b"GGUF")
    exe = tmp_path / "rt" / "llama-server.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    seq = list(health)
    calls = {"health": 0}

    def handler(req):
        assert req.url.host == "127.0.0.1"
        calls["health"] += 1
        return httpx.Response(seq.pop(0) if len(seq) > 1 else seq[0])
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def make(cmd, **kw):
        p = popen(cmd, **kw)
        if die_on_start:
            p.returncode = 1
        return p

    async def nosleep(s):
        return None
    srv = LlamaServer(lambda: exe if binary else None, models, tmp_path / "data" / "llama-server.log", client=client,
                      spawn=make, free_port=lambda: 18080, sleep=nosleep)
    return srv, calls, exe


async def test_start_builds_a_localhost_only_command_and_returns_base_url(tmp_path):
    srv, _, exe = env(tmp_path)
    url = await srv.start("a.gguf", ctx=4096)
    p = FakePopen.instances[0]
    assert url == "http://127.0.0.1:18080"
    c = p.cmd
    assert c[0] == str(exe) and c[c.index("-m") + 1].endswith("a.gguf")
    assert c[c.index("--host") + 1] == "127.0.0.1" and c[c.index("--port") + 1] == "18080"
    assert c[c.index("-c") + 1] == "4096" and c[c.index("-ngl") + 1] == "99" and "--jinja" in c
    assert p.kw["cwd"] == str(exe.parent)                       # DLLs next to the exe are found


async def test_start_waits_through_loading_503s(tmp_path):
    srv, calls, _ = env(tmp_path, health=(503, 503, 503, 200))
    await srv.start("a.gguf")
    assert calls["health"] == 4
    st = await srv.status()
    assert st["running"] and st["model"] == "a.gguf" and st["port"] == 18080 and st["pid"] == FakePopen.instances[0].pid


async def test_status_when_idle(tmp_path):
    srv, _, _ = env(tmp_path)
    st = await srv.status()
    assert st["running"] is False and st["model"] is None and st["base_url"] is None


async def test_process_dying_during_start_reports_the_log(tmp_path):
    srv, _, _ = env(tmp_path, die_on_start=True)
    with pytest.raises(RuntimeError, match="llama-server starting"):
        await srv.start("a.gguf")
    assert (await srv.status())["running"] is False


async def test_start_timeout_kills_the_process(tmp_path):
    srv, _, _ = env(tmp_path, health=(503,))
    with pytest.raises(RuntimeError, match="did not become ready"):
        await srv.start("a.gguf", timeout=0.0)
    p = FakePopen.instances[0]
    assert (p.terminated or p.killed) and (await srv.status())["running"] is False


async def test_runtime_not_installed_gives_actionable_error(tmp_path):
    srv, _, _ = env(tmp_path, binary=False)
    with pytest.raises(RuntimeError, match="install"):
        await srv.start("a.gguf")
    assert FakePopen.instances == []


async def test_unknown_or_unsafe_model_never_spawns(tmp_path):
    srv, _, _ = env(tmp_path)
    with pytest.raises(FileNotFoundError):
        await srv.start("missing.gguf")
    with pytest.raises(ValueError):
        await srv.start("../evil.gguf")
    assert FakePopen.instances == []


async def test_ensure_reuses_running_server_for_same_model(tmp_path):
    srv, _, _ = env(tmp_path)
    assert await srv.ensure("a.gguf") == await srv.ensure("a.gguf")
    assert len(FakePopen.instances) == 1


async def test_ensure_swaps_models_by_stopping_the_first(tmp_path):
    srv, _, _ = env(tmp_path)
    await srv.ensure("a.gguf")
    await srv.ensure("b.gguf")
    first, second = FakePopen.instances
    assert first.terminated and (await srv.status())["model"] == "b.gguf" and not second.terminated


async def test_ensure_restarts_a_crashed_server(tmp_path):
    srv, _, _ = env(tmp_path)
    await srv.ensure("a.gguf")
    FakePopen.instances[0].returncode = 139            # segfault
    await srv.ensure("a.gguf")
    assert len(FakePopen.instances) == 2 and (await srv.status())["running"]


async def test_ensure_restarts_when_context_size_changes(tmp_path):
    srv, _, _ = env(tmp_path)
    await srv.ensure("a.gguf", ctx=4096)
    await srv.ensure("a.gguf", ctx=8192)
    assert len(FakePopen.instances) == 2
    await srv.ensure("a.gguf")                                # no ctx given: keep whatever is running
    assert len(FakePopen.instances) == 2


async def test_concurrent_ensure_starts_exactly_one_process(tmp_path):
    srv, _, _ = env(tmp_path)
    urls = await asyncio.gather(*[srv.ensure("a.gguf") for _ in range(6)])
    assert len(FakePopen.instances) == 1 and len(set(urls)) == 1


async def test_stop_terminates_our_process_and_is_idempotent(tmp_path):
    srv, _, _ = env(tmp_path)
    await srv.start("a.gguf")
    await srv.stop()
    await srv.stop()
    assert FakePopen.instances[0].terminated and (await srv.status())["running"] is False


async def test_stop_escalates_to_kill_when_terminate_is_ignored(tmp_path):
    srv, _, _ = env(tmp_path, popen=StubbornPopen)
    await srv.start("a.gguf")
    await srv.stop(grace=0.0)
    assert FakePopen.instances[0].killed


async def test_log_tail_is_returned_in_status(tmp_path):
    srv, _, _ = env(tmp_path)
    await srv.start("a.gguf")
    assert "llama-server starting" in "\n".join((await srv.status())["log_tail"])
    assert (tmp_path / "data" / "llama-server.log").exists()


async def test_start_while_running_replaces_the_process(tmp_path):
    srv, _, _ = env(tmp_path)
    await srv.start("a.gguf")
    await srv.start("a.gguf")
    assert FakePopen.instances[0].terminated and len(FakePopen.instances) == 2


async def test_cancelling_start_kills_and_reaps_the_child(tmp_path):
    srv, _, _ = env(tmp_path, health=(503,))
    real_sleep = asyncio.sleep

    async def slow(s):
        await real_sleep(0.01)
    srv._sleep = slow
    t = asyncio.create_task(srv.start("a.gguf", timeout=30))
    for _ in range(200):
        await real_sleep(0.01)
        if FakePopen.instances:
            break
    await real_sleep(0.05)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    p = FakePopen.instances[0]
    assert (p.terminated or p.killed) and srv.proc is None
    assert not (tmp_path / "data" / "llama-server.json").exists()


async def test_start_timeout_uses_injected_clock(tmp_path):
    srv, _, _ = env(tmp_path, health=(503,))
    t = [0.0]

    def clock():
        t[0] += 100.0
        return t[0]
    srv._clock = clock
    with pytest.raises(RuntimeError, match="did not become ready") as ei:
        await srv.start("a.gguf", timeout=5)
    assert ei.value.retryable is True and FakePopen.instances[0].terminated


async def test_health_transport_errors_keep_polling_until_ready(tmp_path):
    n = {"i": 0}

    def handler(req):
        n["i"] += 1
        if n["i"] < 3:
            raise httpx.ConnectError("not listening yet")
        return httpx.Response(200)
    srv, _, _ = env(tmp_path)
    srv._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await srv.start("a.gguf")
    assert n["i"] == 3


async def test_run_error_when_binary_cannot_spawn(tmp_path):
    srv, _, _ = env(tmp_path)

    async def boom(cmd, **kw):
        raise OSError("access denied")
    srv._spawn = boom
    with pytest.raises(RuntimeError, match="cannot start"):
        await srv.start("a.gguf")
    assert srv.proc is None


def test_legacy_sync_caller_works_through_dual(tmp_path):
    srv, _, _ = env(tmp_path)
    assert srv.ensure("a.gguf") == "http://127.0.0.1:18080"
    assert srv.status()["running"] is True
    srv.stop()
    assert srv.status()["running"] is False
