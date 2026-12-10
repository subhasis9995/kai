"""Two app processes (web + worker) share ONE llama-server through a state file."""
import httpx
import pytest

from kai.llama_server import LlamaServer
from kai.local_models import LocalModels
from test_llama_server import FakePopen


@pytest.fixture(autouse=True)
def _reset():
    FakePopen.instances = []
    yield


def two_procs(tmp_path):
    """Two LlamaServer objects = two processes sharing one state file. `alive` simulates the OS process table."""
    alive, killed = set(), []
    models = LocalModels(tmp_path / "models")
    (tmp_path / "models").mkdir(exist_ok=True)
    for n in ("a.gguf", "b.gguf"):
        (tmp_path / "models" / n).write_bytes(b"GGUF")
    exe = tmp_path / "rt" / "llama-server.exe"
    exe.parent.mkdir(exist_ok=True)
    exe.write_bytes(b"MZ")

    def mk(port):
        async def popen(cmd, **kw):
            p = FakePopen(cmd, **kw)
            alive.add(p.pid)
            return p

        async def nosleep(s):
            return None

        def kill(pid):
            killed.append(pid)
            alive.discard(pid)
        return LlamaServer(lambda: exe, models, tmp_path / "data" / "llama-server.log",
                           client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200))),
                           spawn=popen, free_port=lambda: port, sleep=nosleep,
                           verify=lambda pid, p: pid in alive, kill_pid=kill)
    return mk, killed, alive


async def test_second_process_adopts_the_running_server_instead_of_starting_another(tmp_path):
    mk, killed, _ = two_procs(tmp_path)
    web, worker = mk(18080), mk(18081)
    url = await web.ensure("a.gguf")
    assert await worker.ensure("a.gguf") == url
    assert len(FakePopen.instances) == 1
    st = await worker.status()
    assert st["running"] and st["model"] == "a.gguf" and st["port"] == 18080


async def test_adopting_process_swaps_models_by_stopping_the_other_processes_server(tmp_path):
    mk, killed, _ = two_procs(tmp_path)
    web, worker = mk(18080), mk(18081)
    await web.ensure("a.gguf")
    first_pid = FakePopen.instances[0].pid
    await worker.ensure("b.gguf")
    assert killed == [first_pid] and len(FakePopen.instances) == 2 and (await worker.status())["model"] == "b.gguf"


async def test_stale_state_file_for_a_dead_process_is_ignored(tmp_path):
    mk, killed, alive = two_procs(tmp_path)
    web, worker = mk(18080), mk(18081)
    await web.ensure("a.gguf")
    alive.clear()                                      # the server died; the state file is stale
    await worker.ensure("a.gguf")
    assert len(FakePopen.instances) == 2 and killed == []


async def test_stop_on_an_adopted_server_kills_only_the_verified_pid(tmp_path):
    mk, killed, alive = two_procs(tmp_path)
    web, worker = mk(18080), mk(18081)
    await web.ensure("a.gguf")
    pid = FakePopen.instances[0].pid
    await worker.ensure("a.gguf")
    await worker.stop()
    assert killed == [pid] and (await worker.status())["running"] is False


async def test_stop_never_kills_a_pid_that_fails_verification(tmp_path):
    mk, killed, alive = two_procs(tmp_path)
    web, worker = mk(18080), mk(18081)
    await web.ensure("a.gguf")
    await worker.ensure("a.gguf")                            # adopted
    alive.clear()                                      # the pid is gone or now belongs to something else
    await worker.stop()
    assert killed == []


async def test_state_file_written_when_ready_and_removed_after_stop(tmp_path):
    mk, _, _ = two_procs(tmp_path)
    web = mk(18080)
    await web.ensure("a.gguf")
    assert (tmp_path / "data" / "llama-server.json").exists()
    await web.stop()
    assert not (tmp_path / "data" / "llama-server.json").exists()


async def test_explicit_start_from_the_other_process_replaces_the_running_server_not_orphans_it(tmp_path):
    mk, killed, _ = two_procs(tmp_path)
    web, worker = mk(18080), mk(18081)
    await web.ensure("a.gguf")
    first_pid = FakePopen.instances[0].pid
    await worker.start("b.gguf")                 # e.g. the user clicks Start in the UI; no ensure() before it
    assert killed == [first_pid] and len(FakePopen.instances) == 2
