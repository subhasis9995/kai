"""Composition of the browser agent: manager + tools + agent + durable runs (lazy: no browser until first use)."""
import logging
from pathlib import Path
from types import SimpleNamespace

from ..paths import state_dir
from ..policy import Ctx
from .agent import BrowserAgent
from .manager import BrowserManager
from .profile_import import ProfileImporter
from .recipes import Recipes, Replayer
from .replay import ReplayRecorder
from .runs import BrowserRuns, Gate
from .tools import register_browser_tools
from .vision import PageVision

log = logging.getLogger("kai.browser.service")


def build_browser(svc, root=None, *, headless=True, run_async=True, ask_local=None, ask_strong=None) -> SimpleNamespace:
    """`svc` needs: st, audit, bus, notifier, hands, llm (or pass ask_* explicitly for tests)."""
    hands = svc.hands
    home = Path(root) if root else state_dir(svc.cfg.home) / "data" / "browser"
    mgr = BrowserManager(home, headless=headless, audit=svc.audit,
                         max_active=int(svc.st.get_setting("browser.max_active", 3)))
    mgr.upload_roots = [mgr.downloads_dir, state_dir(svc.cfg.home) / "data" / "documents"]  # browser_upload sources (X-B4)
    # a `read` grant on a host also lets the browser reach it when it is private (own dev server / LAN)
    mgr.guard.extra = lambda host: hands.grants.covers(host, "read")
    importer = ProfileImporter(mgr, svc.st, svc.audit)
    gw = getattr(svc, "llm", None)
    vision = PageVision(gw.claude, gw.ledger, mgr) if gw is not None and hasattr(gw, "claude") and hasattr(gw, "ledger") else None
    register_browser_tools(hands.registry, mgr, hands.vault, importer=importer, vision=vision)

    def local(kind, prompt):
        return svc.llm.ask(kind, prompt, tier="local", feature="browser").text

    def strong(kind, prompt):
        return svc.llm.ask(kind, prompt, tier="claude", feature="browser").text

    def describe(act):
        sid = act.args.get("session_id") or mgr.default_session()
        e = mgr.sessions[sid].elements.get(act.args["ref"])
        return {"role": e["role"], "name": e["name"]} if e else None

    agent = BrowserAgent(hands.executor, hands.registry, ask_local or local,
                         ask_strong or (strong if getattr(svc, "llm", None) is not None else None),
                         max_steps=int(svc.st.get_setting("browser.max_steps", 25)), describe=describe)
    gate = Gate(hands.killswitch)

    def ctx_factory(goal: str) -> Ctx:
        return Ctx(actor="user", autonomy=hands.autonomy(), user_text=goal)

    replay = ReplayRecorder(home / "replays", mgr, max_runs=int(svc.st.get_setting("browser.replay_max_runs", 20)),
                            max_mb=int(svc.st.get_setting("browser.replay_max_mb", 200)))
    runs = BrowserRuns(svc.st, agent, gate, ctx_factory, bus=getattr(svc, "bus", None),
                       notifier=getattr(svc, "notifier", None), audit=svc.audit, run_async=run_async, mgr=mgr,
                       replay=replay if svc.st.get_setting("browser.replay", True) else None,
                       runner=getattr(svc, "agent_runner", None))   # PRF-50: steps in the event log, review resumes through it
    recipes = Recipes(svc.st, svc.audit)
    return SimpleNamespace(manager=mgr, runs=runs, replay=replay, importer=importer, gate=gate, agent=agent, recipes=recipes,
                           replayer=Replayer(hands.executor, mgr), autonomy=hands.autonomy)
