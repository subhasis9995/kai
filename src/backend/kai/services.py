"""Composition root for cross-cutting services: audit, usage ledger, budgets, LLM gateway, notifier, profile,
answer ladder, memory, style, idle brain, cards, feeds, scheduler and the briefing jobs.
One instance per Store (cached on the store) so web, worker and scheduler share the same objects."""
import asyncio
import gc
import logging
import time
from contextlib import contextmanager
from types import SimpleNamespace

from . import aio, articles, capabilities, feeds
from .agent_runner import AgentRunner
from .agent_steps import AgentStepStore
from .ai_news import AINews
from .audit import Audit
from .automation.service import build_automation
from .backup_api import BackupManager
from .blog.tools import build_blog
from .brain import Brain
from .brain_eval import BrainEval
from .brief import Briefer
from .browser.service import build_browser
from .build.tools import build_build
from .cards import CardStore
from .claude_llm import ClaudeLLM
from .cognition import Cognition
from .delegate import build_delegate
from .desktop.grants import DesktopGrants
from .desktop.imagegen import ImageGenService, register_imagegen_tools
from .desktop.runs import DesktopRuns, scoped_registry
from .desktop.uia import DesktopManager, register_desktop_tools
from .didyoumean import Suggesters
from .docrag import DocIndex, register_doc_tools
from .documents.job import PdfJobs
from .documents.service import build_documents
from .dream import DreamEngine
from .entities import EntityStore
from .errors import AppError
from .events import EventBus, EventPump
from .executive import Executive
from .feedback import FeedbackStore
from .finance.service import build_finance
from .gateway_llm import GatewayLLM
from .goal_tracker import GoalTracker
from .google.service import build_google
from .grounding_dual import DualStreamGrounding
from .grounding_google import GoogleGrounding
from .hands import build_hands
from .host.tools import build_host
from .idle import IdleBrain
from .ladder import Ladder
from .llm import RoleLLM, aw
from .market import register_market_tools
from .mcp.manager import McpManager
from .memory import Learner, Memorizer, MemoryStore, default_embed
from .memory_cortex import MemoryCortex, register_memory_tools
from .metacognition import MetacognitiveCritic
from .model_config import ModelConfig
from .multiagent_delegation import register_apply_tool
from .notes.store import NotesStore
from .notify import Notifier, Outbox
from .observe import Observer
from .onebrain.brain import Brain as OneBrain
from .onebrain.brain import BrainLLM
from .onebrain.catalog import Catalog
from .onebrain.context import ContextBuilder
from .onebrain.explorer import Explorer, register_explore_tool
from .onebrain.journey import JourneyStore, propose_skills
from .orchestrator_barrier import BarrierManager
from .outcomes import OutcomeMemory
from .paths import skills_dir, state_dir
from .plugins import ConnectorRegistry
from .policy import Ctx
from .preferences import PreferenceModel
from .profile import ProfileStore
from .research.tools import build_research
from .resources import Janitor, ModelResources
from .runtime_mode import get_mode
from .sandbox.service import build_computer
from .scheduler import Scheduler
from .scratchpad import cleanup_scratchpads, scratch_root
from .search import register_search_tool
from .stocks import build_stocks
from .study.tools import build_study
from .style import StyleProfile
from .threads.legacy import LegacyNotes
from .threads.proposals import Proposals
from .threads.store import ThreadStore
from .threads.tools import register_thread_tools
from .threads.triage import Triager
from .tool_cache import ToolCache
from .tools import gather_evidence, weather
from .usage import Budgets, Ledger
from .work import build_work
from .xcall import xcall

log = logging.getLogger("kai.services")


def _plus(hhmm: str, minutes: int) -> str:
    h, m = map(int, hhmm.split(":"))
    t = (h * 60 + m + minutes) % (24 * 60)
    return f"{t // 60:02d}:{t % 60:02d}"


def make_embed(mc, cooldown=120, clock=time.monotonic):
    """Embeddings via the 'embeddings' role (Ollama/llama.cpp); falls back to an offline hash embedding when the
    model is unavailable, and stops retrying for `cooldown` seconds so a dead model never slows a chat turn.

    The returned `embed(text)` is a plain function for the (sync) memory store: from a worker thread it asks the model
    through the app loop; on the event loop itself it never blocks and returns the offline embedding. Async callers use
    `embed.aembed(text)`."""
    state = {"down_until": 0.0, "degraded": False}

    async def aembed(text):
        if clock() >= state["down_until"]:
            try:
                role = (await xcall(mc.roles))["embeddings"]
                provider = await xcall(mc.provider, role["provider"])
                vec = await xcall(provider.embed, role["model"], text)
                if vec:
                    state["degraded"] = False
                    return f"{role['provider']}:{role['model']}:{len(vec)}", list(vec)
            except Exception:  # noqa: BLE001 - embedding model missing/down (cancellation is not an Exception)
                state["down_until"] = clock() + cooldown
                log.warning("embedding model unavailable; using offline embeddings for %ss", cooldown)
        state["degraded"] = True
        return default_embed(text)

    def embed(text):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return aio.run_sync(aembed(text))
        return default_embed(text)   # on the loop: never block on a model call

    embed.aembed = aembed
    embed.meta = lambda: {"degraded": state["degraded"]}  # DB-M1: True while the hash fallback is serving
    return embed


@contextmanager
def _optional(label):
    """Wraps one optional subsystem's build+wire (agent hands, browser, computer, google, documents, mcp, ...):
    on any failure it logs a warning and swallows the exception, so the caller's pre-set default (usually None on
    `svc`) stands and the rest of the app still starts. `_build_components` uses this for every `_COMPONENTS_PRE`/
    `_COMPONENTS_POST` entry; the handful with irregular shape (documents+finance+pdfjobs share one failure scope,
    video needs a Node check first, the ADK agent has its own nested optional tool-gating step) use it directly."""
    try:
        yield
    except Exception:  # noqa: BLE001 - optional component: the rest of the app must still start
        log.warning("%s unavailable", label, exc_info=True)


def build_suggesters(svc) -> Suggesters:
    """The shared name sources (kind -> known names) and which tools' arguments carry them. Add a source here when a new tool looks
    something up by a name the user types; `tests/test_didyoumean.py` fails for a lookup tool that is not bound."""
    sg = Suggesters()
    threads, study, docs = getattr(svc, "threads", None), getattr(svc, "study", None), getattr(svc, "documents", None)
    if threads is not None:
        sg.register("thread", lambda: [t.get("title", "") for t in threads.list(include_resolved=True, limit=300)])
        for tool in ("thread_get", "thread_update", "thread_state", "thread_pursue", "thread_link", "thread_merge", "thread_history", "thread_run"):
            sg.bind(tool, "thread")
    if study is not None:
        sg.register("course", lambda: [c.get("title", "") for c in study.list(100)])
        sg.bind("study_open", "course")
    if docs is not None:
        sg.register("doc", lambda: [d.get("name", "") for d in docs.list(limit=300)])
        for tool in ("doc_list", "doc_read_text", "search_docs", "pdf_inspect", "pdf_fill"):
            sg.bind(tool, "doc")
    return sg


def _build_documents(svc, st, audit):
    svc.documents = build_documents(svc).docs
    svc.pdfjobs = None
    svc.finance = build_finance(svc).fin
    if svc.google is not None:
        svc.pdfjobs = PdfJobs(st, svc.documents, svc.google.mail, svc.hands.executor, audit)


def _build_desktop_hands(svc, cfg):
    """Desktop control + image generation (C-T3 / ADR-008 D5): registered behind capability probes so
    a backend that is not really there (no reachable image backend - PC-29) is never offered as a
    working tool. `svc.hands.registry.degraded()` records why.

    Desktop control itself (PC-31..PC-33) is real as of `uiautomation`/`comtypes` being installed
    dependencies: `capabilities.desktop_uia_available()` now returns True, so these tools genuinely
    perceive/focus/click/type/press real windows - gated per-app by `DesktopGrants` (persisted in
    `svc.st`, C-D4), which starts EMPTY for every install (no more auto-granted notepad.exe/calc.exe):
    an agent that can really move the mouse must never be pre-authorized on anything."""
    svc.desktop_grants = DesktopGrants(svc.st, audit=svc.audit)
    svc.desktop = DesktopManager(killswitch=svc.hands.killswitch, audit=svc.audit, grants=svc.desktop_grants)
    register_desktop_tools(svc.hands.registry, svc.desktop, probe=capabilities.desktop_uia_available,
                           vault=svc.hands.vault)
    svc.imagegen = ImageGenService(ledger=svc.ledger, output_dir=state_dir(cfg.home) / "documents" / "images")
    register_imagegen_tools(svc.hands.registry, svc.imagegen, probe=lambda: capabilities.image_backend_available(cfg))



# Independent optional components, each gated on `svc.hands` existing. `builder(svc) -> value` (raise to skip);
# `on_success(svc, value)` runs only if the builder succeeded (e.g. registering a janitor step). Two groups because
# `documents`/`video` sit between them in the original build order (pdfjobs needs `svc.google`, video needs `svc.computer`)
# and have irregular enough shapes (extra params, a Node-on-PATH check) to stay as explicit `_optional` blocks.
_COMPONENTS_PRE = [
    ("browser", "browser agent", lambda svc: build_browser(svc),
     lambda svc, b: svc.janitor.add("browser-idle", lambda: b.manager.reap_idle())),
    ("computer", "agent computer", lambda svc: build_computer(svc), None),
    ("google", "google connector", lambda svc: build_google(svc),
     lambda svc, g: getattr(g, "mailsync", None) and svc.janitor.add("mail-retention", g.mailsync.purge, daily=True)),
]
_COMPONENTS_POST = [
    ("host", "host computer (real PC)", lambda svc: build_host(svc), None),   # PCH-01: after `computer` (its workspace is an allowed root)
    ("automation", "automation", lambda svc: build_automation(svc), lambda svc, a: svc.janitor.add("automation", a.tick)),
    ("delegate", "claude code delegate", lambda svc: build_delegate(svc), None),
    ("stocks", "stock analysis", lambda svc: build_stocks(svc), None),
    ("study", "study courses", lambda svc: build_study(svc), None),
    ("blog", "technical blog writer", lambda svc: build_blog(svc), None),
    ("research", "deep research", lambda svc: build_research(svc), None),
    ("build", "bmad build jobs", lambda svc: build_build(svc), None),
    ("mcp", "mcp manager", lambda svc: McpManager(svc.st, svc.hands.registry, audit=svc.audit), None),
    ("connectors", "connector registry", lambda svc: ConnectorRegistry(svc.hands.registry, audit=svc.audit), None),
]


def _build_components(svc, components):
    for name, label, builder, on_success in components:
        setattr(svc, name, None)
        if svc.hands is None:
            continue
        with _optional(label):
            value = builder(svc)
            setattr(svc, name, value)
            if on_success is not None:
                on_success(svc, value)


def _catalog(svc, cfg) -> Catalog:
    """Everything the brain can use right now: registry tools (incl. MCP), skills, wired agents. Rebuilt every minute by the brain."""
    reg = getattr(getattr(svc, "hands", None), "registry", None)
    if svc is None or reg is None:
        return Catalog.build()
    agents = {"browser_run": getattr(svc, "browser", None) is not None, "desktop_run": getattr(svc, "desktop_runs", None) is not None,
              "task_status": True, "reply": True, "code_task": True, "blog_write": getattr(svc, "blog", None) is not None,
              "deep_research": getattr(svc, "research", None) is not None, "skill_author": getattr(svc, "skillstudio", None) is not None, "team_run": getattr(svc, "teams", None) is not None, "agent_author": getattr(svc, "agent_studio", None) is not None, "build_app": getattr(svc, "build", None) is not None}
    return Catalog.build(reg, skills_dir=skills_dir(cfg.home), agents=agents)


def get_services(cfg, st, claude_cwd=None):
    svc = getattr(st, "services", None)
    if svc is not None:
        return svc
    audit, ledger = Audit(st), Ledger(st)
    budgets = Budgets(st, ledger)
    mc = ModelConfig(st, cfg)
    resources = ModelResources(mc, audit, idle_minutes=st.get_setting("models.idle_minutes", 10),
                               single_resident=st.get_setting("models.single_resident", True))
    mc.on_roles_changed = resources.free_unneeded  # changing a role frees the model nothing uses any more
    gateway = GatewayLLM(RoleLLM(mc, resources), ClaudeLLM(cfg, cwd=claude_cwd), audit, ledger, budgets)
    gateway.mode_fn = lambda: get_mode(st)   # one global "where models run" switch (runtime_mode.py)
    profile, cards, notifier = ProfileStore(st), CardStore(st), Notifier(audit)
    outbox = Outbox(st)
    notifier.add("outbox", outbox.sink)
    bus = EventBus()
    notifier.add("bus", lambda m: bus.publish("notification", m))  # live toasts for the new UI / Tauri shell
    memory = MemoryStore(st, embed=make_embed(mc))
    cortex = MemoryCortex(st)
    feedback = FeedbackStore(st)
    entities = EntityStore(st)   # PD-30: who/what the user's life is made of
    with _optional("entity alias migration"):
        entities.migrate_alias_of(cortex)
    docs = DocIndex(st, memory.embed)   # PD-34: cited search over indexed documents
    brain = Brain(memory, cortex, entities=entities)   # PD-11: one recall over memory + cortex
    # ADR-015: the one brain. Every origin - chat, background jobs, routines - goes through it; journeys are how it learns.
    journeys = JourneyStore(st)
    context = ContextBuilder(profile=profile, brain=brain, outcomes=OutcomeMemory(cortex), journeys=journeys)
    box: dict = {}
    onebrain = OneBrain(gateway, catalog_fn=lambda: _catalog(box.get("svc"), cfg), context=context, journeys=journeys, embed=memory.embed,
                        ledger=ledger)   # AG-11: journeys record tier, tokens and cost per turn
    feedback.on_correction = onebrain.on_feedback   # AG-15: a correction after the fact still writes a lesson
    learner = Learner(Memorizer(memory, gateway, audit, cortex=cortex))
    style = StyleProfile(st, BrainLLM(onebrain, "schedule"), audit, memory)
    idle = IdleBrain(st, cards, memory, profile, BrainLLM(onebrain, "proactive", actor="system", context=("profile", "threads")), budgets, audit)

    def gather(cat, city, lang):
        ai = cat == "ai"
        hours = 96 if cat == "goodnews" else 48 if ai else 36     # good stories stay good for days
        return feeds.gather(feeds.sources_for(cat, city, lang), audit=audit, max_age_hours=hours,
                            per_source=10 if ai else 8)

    def gather_explore(sources, max_age_hours=24 * 14):
        return feeds.gather(sources, audit=audit, max_age_hours=max_age_hours, per_source=12)

    briefer = Briefer(cards, profile, BrainLLM(onebrain, "schedule"), gather, lambda city: weather(city, audit=audit), audit, notifier, st,
                      enrich=lambda items: articles.enrich(items))   # read each article for a real summary + image
    ainews = AINews(cards, profile, BrainLLM(onebrain, "schedule"), gather, audit, enrich=lambda items: articles.enrich(items))   # read each AI article too
    scheduler = Scheduler(st, audit, profile)

    async def giveup(name, err):
        day = (await aio.run_blocking(profile.today)).isoformat()
        await aw(cards.upsert(uid=f"jobfail:{day}:{name}", day=day, kind="info", category="system",
                              title=f"{name.replace('_', ' ')} failed",
                              body=f"Could not complete after several tries ({err.code}: {err.message}). Use Refresh to try again."))

    async def morning_brief(day):
        hour = await aio.run_blocking(profile.local_hour)
        return await aw(briefer.morning_brief(day, hour=hour))

    scheduler.register("morning_brief", morning_brief, lambda: profile.get().brief_time, on_giveup=giveup)
    scheduler.register("ai_research", ainews.run, lambda: _plus(profile.get().brief_time, 10), on_giveup=giveup)
    prefs = PreferenceModel(st, profile, cards, feedback)   # PD-72: suggestions only, never silently applied
    scheduler.register("preferences", lambda day: aio.run_blocking(prefs.propose), "04:10")
    brain_eval = BrainEval(st, cards)   # PD-71: fixed scenarios, a card when a score drops > 5 points
    scheduler.register("brain_eval", lambda day: aio.run_blocking(brain_eval.run, str(day)), "04:00")
    scheduler.register("style_profile", lambda day: style.distill(day), "03:30")
    scheduler.register("memory_reembed", lambda day: aio.run_blocking(memory.reembed_fallback), "03:50", on_giveup=giveup)

    def runtime_cleanup(_day):
        cleanup_scratchpads(root=scratch_root(cfg.home), max_age_days=7)
        ToolCache().purge_older_than(days=7)

    scheduler.register("runtime_cleanup", lambda day: aio.run_blocking(runtime_cleanup, day), "04:30")
    dream_llm = BrainLLM(onebrain, "schedule", tier="local")   # consolidation stays on the machine; now ledgered like every call
    lesson_llm = BrainLLM(onebrain, "schedule", tier="claude")  # DB-L3: failure lessons are written by H1 (Claude)

    async def lesson_ask(kind, prompt):
        return await lesson_llm(kind, prompt, feature="dream")

    dream_engine = DreamEngine(store=st, cortex=cortex, llm=dream_llm, cards=cards, audit=audit, lesson_llm=lesson_ask, embed=memory.embed)
    scheduler.register("dream_consolidation", lambda day: dream_engine.dream(str(day)), "02:00", on_giveup=giveup)
    backups = BackupManager(cfg.home, st, audit)   # daily backup + retention; settings backup.enabled/hour/keep
    scheduler.register("backup", lambda day: aio.run_blocking(backups.run_scheduled, day), backups.at, on_giveup=giveup)
    stop, janitor = asyncio.Event(), Janitor()   # asyncio.Event binds to a loop lazily (first wait), so building is loop-free

    def tasks_snapshot():   # plain sync fn: the event pump runs it on the blocking pool
        def q(cn):
            rows = cn.execute("select id,status,message from task order by id desc limit 8").fetchall()
            ids = tuple(r["id"] for r in rows)
            counts = {}
            if ids:
                placeholders = ",".join("?" * len(ids))
                counts = {r["task_id"]: r["n"] for r in cn.execute(
                    f"select task_id, count(*) n from checkpoint where task_id in ({placeholders}) group by task_id", ids)}  # noqa: S608 - placeholders are '?' only
            return [{"id": r["id"], "status": r["status"], "message": r["message"][:80], "done_steps": counts.get(r["id"], 0)}
                    for r in rows]
        with st.conn:
            return q(st.conn)

    pump = EventPump(bus, {"jobs": scheduler.status, "meter": budgets.status, "models": resources.status, "tasks": tasks_snapshot})
    goals = GoalTracker(st, cortex=cortex, embed=memory.embed)

    critic = MetacognitiveCritic(llm=lambda kind, prompt: gateway.ask(kind, prompt, feature="critic").text)  # PF-03: ledger-metered
    svc = SimpleNamespace(cfg=cfg, st=st, audit=audit, ledger=ledger, budgets=budgets, mc=mc, llm=gateway, notifier=notifier,
                          profile=profile, cards=cards, outbox=outbox, briefer=briefer, ainews=ainews, scheduler=scheduler,
                          memory=memory, learner=learner, style=style, idle=idle, resources=resources, stop=stop, janitor=janitor,
                          cortex=cortex, dream_engine=dream_engine, goals=goals, critic=critic,
                          sup=aio.TaskSupervisor("services"), transcriber=None, bus=bus, pump=pump)
    dual_grounding = DualStreamGrounding(google=GoogleGrounding(api_key=cfg.google_api_key))
    svc.dual_grounding = dual_grounding
    svc.backups = backups
    svc.brain = brain
    svc.onebrain, svc.journeys, svc.context = onebrain, journeys, context
    box["svc"] = svc
    svc.prefs = prefs
    svc.docs = docs

    async def entity_ask(kind, prompt):   # L tier: entity extraction never leaves the machine
        return (await gateway.ask(kind, prompt, tier="local", feature="observe")).text
    svc.observer = Observer(st, cortex, entities, ask=entity_ask, align=goals.best_goal, docs=docs)   # PD-50
    svc.executive = briefer.executive = Executive(st)
    svc.entities = entities
    svc.dream = dream_engine
    svc.feedback = feedback
    svc.ladder = Ladder(gateway, profile, lambda qs: gather_evidence(qs, audit=audit, dual=dual_grounding), memory=brain, style=style.for_prompt)
    raw_notes = NotesStore(st)
    svc.threads = ThreadStore(st, audit, ledger=ledger, notes=raw_notes)   # PTR-21: notes and goals are one thing; the brain reads them as one section
    svc.notes = LegacyNotes(raw_notes, svc.threads)                        # PTR-22: what the Notes page, chat and job hooks still call; deleted in PTR-51
    context.threads = svc.threads
    svc.hands = None
    with _optional("agent hands"):  # additive: the app must still start without hands
        svc.hands = build_hands(st, audit)
        register_search_tool(svc.hands.registry)  # E-CHAT1: always available, not gated behind the cognitive agent
        register_market_tools(svc.hands.registry)  # PF-12: live share prices with an exchange timestamp
        register_memory_tools(svc.hands.registry, cortex, brain)  # C-B5: recall_memory over the structured cortex graph
        register_doc_tools(svc.hands.registry, docs)
        register_thread_tools(svc.hands.registry, svc.threads, notes=svc.notes, svc=svc,
                              make_session=lambda title: st.a.create_session(title))   # PTR-22: the one family of note and goal tools
    svc.triager = None
    svc.proposals = Proposals(svc.threads)   # PTR-34: one proposal when loose threads pile up around one thing; weekly

    async def _thread_proposals(day):
        if day.weekday() == 0:   # Mondays
            await aio.run_blocking(svc.proposals.run)

    scheduler.register("thread_proposals", _thread_proposals, "07:30")
    if svc.hands is not None:   # PTR-30: reads, matches and resolves a capture (local model first, Claude after two bad answers; rules when both are down)
        def _triage_call(name, args):
            res = svc.hands.executor.execute(name, args, Ctx())
            if not res.ok:
                raise AppError(getattr(res, "error", "") or f"{name} did not run")
            return res.value
        svc.triager = Triager(svc.threads, llm=BrainLLM(onebrain, "schedule", tier="local"),
                              strong=BrainLLM(onebrain, "schedule", tier="claude"), call=_triage_call)
    svc.agent_runner = None
    svc.barriers = BarrierManager(st, event_bus=bus)   # PRF-51: fork-join progress of task trees and write delegations
    svc.workspace_dir = None
    if svc.hands is not None:
        with _optional("agent runner"):   # PRF-50: one event-sourced runner; chat, browser and desktop runs pause and resume through it
            svc.agent_runner = AgentRunner(AgentStepStore(st), svc.hands.executor, svc.hands.registry,
                                           loop_opts={"killswitch": svc.hands.killswitch})
        with _optional("workspace changes"):   # PRF-51: a plan's file edits land here, only after the one merged diff is approved
            ws = state_dir(cfg.home) / "data" / "workspace"
            ws.mkdir(parents=True, exist_ok=True)
            if register_apply_tool(svc.hands.registry, [ws]) is not None:
                svc.workspace_dir = ws
    _build_components(svc, _COMPONENTS_PRE)  # browser, computer, google (in this order: pdfjobs below needs svc.google)
    svc.documents = svc.pdfjobs = svc.finance = None
    if svc.hands is not None:
        with _optional("documents"):  # missing pypdf etc.
            _build_documents(svc, st, audit)
    svc.desktop = svc.imagegen = svc.desktop_grants = None
    if svc.hands is not None:
        with _optional("desktop control / image generation"):
            _build_desktop_hands(svc, cfg)
    _build_components(svc, _COMPONENTS_POST)  # automation, mcp, connectors
    svc.suggest = None
    with _optional("did-you-mean name sources"):   # a mistyped name gets "did you mean ...?", never a bare "not found"
        svc.suggest = build_suggesters(svc)
        if svc.hands is not None:
            svc.hands.executor.suggest = svc.suggest
    svc.explorer = None
    with _optional("idea explorer"):   # PO-60..65: ideas from fresh outside signals, a brain goal on a schedule and on demand
        svc.explorer = Explorer(st, cards, onebrain, gather_explore, profile=profile, journeys=journeys)
        if svc.hands is not None:
            register_explore_tool(svc.hands.registry, svc.explorer)
        scheduler.register("idea_explorer", svc.explorer.run, lambda: _plus(profile.get().brief_time, 20), on_giveup=giveup)
    # PO-44: plans that worked 3+ times become draft skills the user approves (the existing approval gate activates them)
    scheduler.register("skill_proposals", lambda day: aio.run_blocking(propose_skills, journeys, st, skills_dir(cfg.home)), "04:20")
    svc.work = build_work(svc)   # PW-03: one board for every long-running job; pushed to the UI as the `work` event
    pump.sources["work"] = svc.work.snapshot
    svc.cognitive_agent = None
    svc.cognition = None
    with _optional("Cognition brain"):
        if svc.hands is not None:
            svc.cognition = Cognition(
                registry=svc.hands.registry,
                executor=svc.hands.executor,
                llm=svc.llm,
                profile=profile,
                cortex=cortex,
                memory=memory,
                brain=brain,
                outcomes=OutcomeMemory(cortex),
                journeys=journeys,
                goals=goals,
                threads=svc.threads,
                critic=critic,
            )
    svc.desktop_runs = None
    with _optional("desktop runs"):
        # PC-35 (C-D5): only meaningful once desktop tools are actually registered (the capability
        # probe passed) - a scoped Cognition over an empty registry would just be a run that can never
        # do anything. Its own registry is a SEPARATE scoped copy (`scoped_registry`), built once here,
        # so a desktop run's model can never reach mail/browser/coder tools even if it tries.
        if svc.hands is not None and svc.hands.registry.has("desktop_perceive"):
            desktop_cognition = Cognition(
                registry=scoped_registry(svc.hands.registry),
                executor=svc.hands.executor,
                llm=svc.llm,
                profile=profile,
                cortex=cortex,
                memory=memory,
                brain=brain,
                outcomes=OutcomeMemory(cortex),
                goals=goals,
                threads=svc.threads,
                critic=critic,
            )
            svc.desktop_runs = DesktopRuns(st, desktop_cognition, bus=bus, notifier=notifier, audit=audit,
                                           runner=getattr(svc, "agent_runner", None))
    janitor.add("free-idle-models", resources.free_idle)
    janitor.add("free-idle-speech", lambda: svc.transcriber and svc.transcriber.unload_if_idle(10))
    janitor.add("audit-retention", lambda: audit.purge(180), daily=True)
    janitor.add("gc", gc.collect)
    svc.start_background = _bind_lifecycle(svc)
    st.services = svc
    return svc


def _bind_lifecycle(svc):
    """`await svc.start_background(scheduler=True)` / `await svc.shutdown()`; both stay callable from plain threads
    (`@aio.dual`) until the last sync caller is gone."""
    @aio.dual
    async def start_background(scheduler=True):
        await _start(svc, scheduler)

    @aio.dual
    async def shutdown():
        await _shutdown(svc)

    svc.shutdown = shutdown
    return start_background


async def _start(svc, scheduler=True):
    """Start the long-lived background tasks under the service supervisor (all end when svc.stop is set or on cancel)."""
    if getattr(svc, "mcp", None) is not None:
        try:
            await aw(svc.mcp.start())
        except Exception:  # noqa: BLE001 - MCP servers are optional; the app still starts
            log.warning("mcp manager failed to start", exc_info=True)
    await aw(svc.janitor.start(60))
    svc.sup.spawn(svc.pump.loop(stop=svc.stop, interval=2), "event-pump")
    if scheduler:
        svc.sup.spawn(svc.scheduler.loop(stop=svc.stop, interval=30), "scheduler")
        svc.sup.spawn(svc.idle.loop(stop=svc.stop.is_set, interval=60), "idle-brain")


async def _shutdown(svc, join_timeout=5):
    """Graceful stop: end loops, cancel tasks, stop the learner, free every model (Ollama + llama-server), release RAM."""
    if svc.stop.is_set():
        return
    svc.stop.set()
    await aw(svc.janitor.stop())
    await svc.sup.cancel_all(join_timeout)
    await xcall(svc.learner.stop)
    if getattr(svc, "computer", None) is not None:
        await xcall(svc.computer.shutdown)
    if getattr(svc, "browser", None) is not None:
        try:
            await xcall(svc.browser.manager.close_all)
        except Exception:  # noqa: BLE001 - best effort on shutdown
            log.warning("browser shutdown failed", exc_info=True)
    if getattr(svc, "mcp", None) is not None:
        try:
            await aw(svc.mcp.stop())
        except Exception:  # noqa: BLE001
            log.warning("mcp shutdown failed", exc_info=True)
    await aw(svc.resources.unload_all())
    if svc.transcriber:
        await xcall(svc.transcriber.unload_if_idle, 0)
    gc.collect()
    log.info("shutdown complete")
