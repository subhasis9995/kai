import asyncio

from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai import aio, net
from kai.runtime import lifespan


def test_lifespan_registers_loop_runs_hooks_and_cleans_up():
    app = FastAPI(lifespan=lifespan)
    seen = []
    app.state.startup_hooks = [lambda: seen.append("up")]
    app.state.shutdown_hooks = [lambda: seen.append("down")]

    async def boom():
        raise RuntimeError("hook fails")
    app.state.shutdown_hooks.insert(0, boom)  # a failing hook must not stop the others

    @app.get("/x")
    async def x():
        return {"loop": aio._APP_LOOP is asyncio.get_running_loop()}

    with TestClient(app) as c:
        assert c.get("/x").json() == {"loop": True}
        assert seen == ["up"]
    assert seen == ["up", "down"] and aio._APP_LOOP is None


async def test_net_client_is_shared_per_loop_and_closed():
    a, b = net.client(), net.client()
    assert a is b
    await net.aclose()
    assert a.is_closed and net.client() is not a
    await net.aclose()


def test_run_sync_bridges_to_app_loop_from_worker_thread():
    app = FastAPI(lifespan=lifespan)

    async def where():
        return asyncio.get_running_loop()

    @app.get("/y")
    def y():  # sync route runs in a worker thread
        return {"same": aio.run_sync(where()) is aio._APP_LOOP}

    with TestClient(app) as c:
        assert c.get("/y").json() == {"same": True}
