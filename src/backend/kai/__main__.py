import asyncio
import os
import sys
from pathlib import Path

from . import paths
from .config import load_config
from .probes import run_all
from .xcall import xcall

USAGE = ("usage: python -m kai doctor [--mock] | submit <msg> | status | work [--once] | "
         "serve [--port N] [--host H] [--no-scheduler] | autostart on|off|status   (desktop app: the Kai installer / Tauri shell)")


def _store(cfg):
    from .store import Store  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
    st = Store(cfg.state / "data" / "kai.db")
    st.default_root = cfg.workspace
    return st


def _build(cfg, st):
    from .approvals import Approvals  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
    from .channels import CliAdapter, Router, TelegramAdapter  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
    from .coder import Coder  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
    from .orchestrator import Orchestrator  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
    from .services import get_services  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
    from .skills import SkillLibrary  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
    home, state = Path(cfg.home), cfg.state
    lib = SkillLibrary(home)
    senders = {"cli": CliAdapter(st, outbox=state / "data" / "cli_outbox.log").send,
               "web": lambda sender, text: None}  # result is shown on the task page
    if cfg.telegram_token:
        senders["telegram"] = TelegramAdapter(cfg.telegram_token, None,  # None -> shared net client (per running loop)
                                              {s.split(":", 1)[1] for s in cfg.allowed_senders if s.startswith("telegram:")},
                                              state / "data" / "dropped.log").send
    coder = Coder(cfg, st)
    from .task_standards import enforce as enforce_standards  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
    from .workspace import collect_evidence, ensure_workspace, finish_task, prepare_task_branch  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
    st.default_root = cfg.workspace
    ws_of = lambda tid: ensure_workspace(st.task_workspace(tid))  # noqa: E731  per-task output folder
    svc = get_services(cfg, st, claude_cwd=ensure_workspace(st.output_root()))
    from .onebrain.brain import BrainLLM  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
    # ADR-015 / PO-51: the task path thinks through the one brain - plan/review/summary/reflect with the user's context, soft steps on
    # the local tier (now ledgered too; the raw role model used to bypass the usage ledger), skills picked by the brain's selector.
    local = BrainLLM(svc.onebrain, "task", actor="user", tier="local")
    exe = lambda tid, step, ctx: coder.run(tid, step, repo=ws_of(tid), use_branch=False)  # noqa: E731  heavy -> Claude Code
    soft = lambda tid, step, ctx: local(  # noqa: E731  soft -> local model
        "step", f"{step}\n\nContext: " + " | ".join(ctx["outputs"])[-1500:])
    llm = BrainLLM(svc.onebrain, "task", actor="user", context=("profile", "memory", "threads", "journeys"))

    def pick_skill(text):
        sel = svc.onebrain.select(text)
        return next((p.name.split(":", 1)[1] for p in sel.picks if p.name.startswith("skill:") and p.why != "always"), None)

    async def task_finish(tid):
        """The task is over: hold its folder to the engineering standards (one bounded fix pass), then commit it."""
        ws = ws_of(tid)
        await enforce_standards(lambda p: coder.run(tid, p, repo=ws, use_branch=False), lambda a, o: st.add_trace(tid, "standards", action=a, observation=o), ws)
        finish_task(ws, tid)
    orch = Orchestrator(st, lib, llm, exe, Router(senders, state / "data" / "unrouted.log").send, root=home,
                        soft_executor=soft, evidence=lambda tid: collect_evidence(ws_of(tid), tid),
                        on_start=lambda tid: prepare_task_branch(ws_of(tid), tid),
                        on_finish=task_finish,
                        cognitive_agent=getattr(svc, "cognitive_agent", None), event_bus=svc.bus,
                        goal_tracker=getattr(svc, "goals", None), skill_picker=pick_skill, journeys=svc.journeys)
    return lib, Approvals(st, lib), orch


def main(argv=None) -> int:
    """Sync entry point (console script / tests): one event loop for the whole process run, no helper threads."""
    return asyncio.run(amain(argv))


async def amain(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print(USAGE)
        return 2
    cmd, cfg = argv[0], load_config()
    paths.migrate_legacy(cfg.home)  # source checkout: old top-level state folders -> .kai/ (once)
    paths.seed_home(cfg.home)       # state folders + (packaged / relocated app) default skills
    if cmd == "autostart":
        from .audit import Audit  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
        from .autostart import Autostart, WinRegistry  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
        a = Autostart(WinRegistry(), Audit(_store(cfg)))
        act = argv[1] if len(argv) > 1 else "status"
        if act == "on":
            await xcall(a.enable)
        elif act == "off":
            await xcall(a.disable)
        print(await xcall(a.status))
        return 0
    if cmd == "doctor":
        results = await xcall(run_all, cfg, mock="--mock" in argv)
        for r in results:
            print(f"[{r.status.upper():4}] {r.name:12} {r.detail}")
        return 1 if any(r.status == "fail" for r in results) else 0
    if cmd == "submit" and len(argv) > 1:
        from .channels import CliAdapter  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
        print("task", await xcall(CliAdapter(_store(cfg)).submit, " ".join(argv[1:])))
        return 0
    if cmd == "status":
        rows = await _store(cfg).atx(lambda c: [dict(t) for t in c.execute(
            "select id,channel,status,message from task order by id desc limit 20")])
        for t in rows:
            print(f"#{t['id']} {t['channel']:9} {t['status']:16} {t['message'][:60]}")
        return 0
    if cmd == "work":
        from .log import setup_logging  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
        from .worker import Worker  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
        setup_logging(cfg.home, name="worker", console=True)
        st = _store(cfg)
        orch = _build(cfg, st)[2]
        w = Worker(st, orch, audit=st.services.audit)
        if "--once" in argv:
            print("processed", await xcall(w.process_once))
        else:
            await xcall(w.loop)   # Worker still owns its polling loop (engine slice); blocking pool, cancel-safe via stop flag
        return 0
    if cmd == "serve":
        import uvicorn  # noqa: PLC0415 - CLI dispatch: keep other subcommands light

        from .log import setup_logging  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
        from .runtime import install_loop_handler  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
        from .webapp import build_web  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
        setup_logging(cfg.home, name="app", console=True)
        install_loop_handler()
        from .backup_api import apply_pending_restore  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
        from .security import HOST_ENV, TOKEN_ENV, InsecureBind, ensure_bind_token  # noqa: PLC0415 - CLI dispatch
        host = argv[argv.index("--host") + 1] if "--host" in argv else os.environ.get("KAI_HOST", "127.0.0.1")
        try:  # a non-loopback bind never runs without an API token (security.py)
            token = ensure_bind_token(host, os.environ.get(TOKEN_ENV), cfg.state, auto=os.environ.get("KAI_AUTO_TOKEN", "1") != "0")
        except InsecureBind as e:
            print(e, file=sys.stderr)
            return 2
        if not token and os.environ.get("KAI_ALLOW_BROWSER") != "1":  # the UI is for the desktop window: no token, no browser (KAI_ALLOW_BROWSER=1 for dev/e2e)
            from .security import new_token  # noqa: PLC0415 - CLI dispatch
            token = new_token()
        if token:
            os.environ[TOKEN_ENV] = token
        os.environ[HOST_ENV] = host
        apply_pending_restore(cfg.home)  # a restore staged from Settings > Backups is applied before the database opens
        st = _store(cfg)
        lib, ap, orch = _build(cfg, st)
        app, svc = build_web(cfg, st, lib, ap)
        port = int(argv[argv.index("--port") + 1]) if "--port" in argv else 8787
        scheduler = "--no-scheduler" not in argv

        from .worker import Worker  # noqa: PLC0415 - CLI dispatch: keep other subcommands light
        worker = Worker(st, orch, audit=getattr(svc, "audit", None))

        async def start_background():  # janitor always; briefs/ideas unless disabled. Runs in the lifespan, on the loop.
            await xcall(svc.start_background, scheduler=scheduler)
            svc.sup.spawn(worker.loop(stop=svc.stop), "worker")
        app.state.startup_hooks.append(start_background)
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=port))
        await server.serve()  # lifespan (runtime.py) owns startup/shutdown ordering; SIGINT/SIGTERM -> graceful stop
        return 0
    print(USAGE)
    return 2


if __name__ == "__main__":
    sys.exit(main())
