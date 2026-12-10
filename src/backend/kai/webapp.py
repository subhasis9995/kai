"""Assembles the whole web app (all routers) from the shared services. Used by `serve` and by integration tests."""

import logging
import os
import threading

import psutil
from fastapi import APIRouter, Request

from . import aio
from .activity_api import make_activity_api
from .attachments import Attachments
from .automation.service import make_automation_api
from .autostart import Autostart, WinRegistry, make_autostart_api
from .backup_api import make_backup_api
from .blog.api import make_blog_api
from .blog.tools import on_blog_finished, on_blog_started
from .browser_api import make_browser_api
from .build.api import make_build_api
from .build.chat import on_build_finished, on_build_started
from .cards_api import make_cards_api
from .catalog import Catalog
from .chat import ChatEngine
from .chat_cards import CardCommands
from .chat_share import blog_source, make_share_api, note_source, research_source, study_source
from .computer_api import make_computer_api
from .decompose import Decomposer
from .delegate import make_delegate_api
from .delegate_router import Router as DelegateRouter
from .documents.service import make_documents_api
from .downloads import JobManager
from .errors import Validation
from .events import make_events_api
from .feedback import make_feedback_api
from .finance.service import make_finance_api
from .gateway import create_app
from .google.service import make_google_api
from .grounding_api import make_grounding_api
from .hands_api import make_hands_api
from .health_api import make_health_api
from .library_api import make_library_api
from .mcp.api import make_mcp_manager_api
from .mcp.server import make_mcp_api
from .memory_api import make_memory_api
from .models_api import make_models_api
from .news_images_api import make_news_images_api
from .notes.actions import completing
from .notes.api import make_notes_api
from .notify import make_outbox_api
from .obs_api import make_obs_api
from .onboarding_api import make_onboarding_api
from .onebrain.api import make_onebrain_api
from .onebrain.brain import BrainLLM
from .paths import state_dir
from .planning import PlanFlow, make_plans_api
from .profile_api import make_profile_api
from .research.api import make_research_api
from .research.tools import on_research_finished, on_research_started
from .resolver import register_resolver_tool
from .roles import RoleRuns, make_roles_api
from .runs import RunStore
from .runs_api import make_runs_api
from .scratchpad import scratch_root
from .search import web_search
from .search_all import make_search_api
from .security import install_security_headers, install_token_guard, make_security_api
from .services import get_services
from .skillstudio.wire import build_studio
from .spa import make_spa_router
from .stockreview.service import make_stocks_api
from .stocks import on_stock_review_finished
from .stt import Transcriber, make_voice_api
from .study.api import make_study_api
from .study.tools import on_study_finished
from .teams.api import make_teams_api
from .teams.wire import build_teams
from .threads.api import make_thread_api
from .threads_api import make_threads_api
from .transcripts import Transcripts, make_transcripts_api
from .work import download_rows, make_work_api
from .xcall import xcall

log = logging.getLogger("kai.webapp")


def build_web(cfg, st, lib, approvals, registry=None):
    svc = get_services(cfg, st)
    chat = ChatEngine(
        st,
        svc.llm,
        web_search,
        skills=lib,
        ladder=svc.ladder,
        cognitive_agent=getattr(svc, "cognitive_agent", None),
        event_bus=svc.bus,
        cognition=getattr(svc, "cognition", None),
    )
    chat.agent_runner = getattr(svc, "agent_runner", None)  # PRF-50: a paused chat run is resumed through the shared AgentRunner
    chat.onebrain = getattr(svc, "onebrain", None)  # ADR-015: the one brain decides every chat turn and records its journey
    if chat.onebrain is not None and lib is not None:
        lib.subscribe(chat.onebrain.refresh_now)   # PSK-02: a skill change is callable on the next message, no restart, no TTL wait
    if chat.onebrain is not None and lib is not None:   # PSK-21: Skill Studio - create/change/delete/run skills from chat, live without a restart
        chat.skillstudio = build_studio(svc, lib, cfg)
        if chat.skillstudio is not None:
            if getattr(svc, "janitor", None) is not None:   # PSK-32: deleted skills are kept 30 days, then purged
                svc.janitor.add("skill-trash", lambda: lib.purge_trash(30), daily=True)
            chat.onebrain.on_skill_use = lambda n, ok: lib.record_use(n, ok)   # PSK-30: success rate and last use after each run that followed a skill
            chat.onebrain.refresh_now()   # the skill_author card and the skill_* tools are now wired
    if chat.onebrain is not None:   # PTM-35: teams - roles and playbooks join the planner's catalog, the chat gets /team and /agent
        chat.teamchat = build_teams(svc, chat, cfg, lib, chat.skillstudio)
        if chat.teamchat is not None:
            chat.onebrain.refresh_now()   # the team_run card and the team_* tools are now wired
    if getattr(svc, "hands", None) is not None:  # PI-65: list/route/compare questions are planned into sub-questions
        chat.decomposer = Decomposer(
            svc.llm, svc.hands.registry, svc.hands.executor, context_fn=getattr(getattr(svc, "cognition", None), "_assemble_context", None),
            barriers=getattr(svc, "barriers", None),   # PRF-51: tree progress on the work board
            workspace=getattr(svc, "workspace_dir", None), scratch_root=scratch_root(cfg.home),   # PRF-51: edit steps, one review card
        )  # PT-06: profile/memory/goals reach the plan
    if hasattr(svc.llm, "ask"):  # ADR-013: local-model layout of long replies (feature `present`)
        chat.presenter_ask = svc.llm.ask
    if getattr(svc, "browser", None):
        chat.browser_runs = svc.browser.runs
        if getattr(svc, "hands", None):  # PI-23: the browse agent can look a site up instead of guessing its domain
            register_resolver_tool(svc.hands.registry, web_search)
        svc.browser.runs.on_finish = chat.on_run_finished
    if getattr(svc, "delegate", None):  # PX-13: heavy requests get a "Run this in Claude Code?" card (tier L only)
        chat.delegate = svc.delegate
        router_llm = BrainLLM(svc.onebrain, "chat", actor="user", tier="local") if getattr(svc, "onebrain", None) else svc.llm  # ADR-015
        chat.delegate_router = DelegateRouter(st, ask=lambda kind, prompt: router_llm.ask(kind, prompt, tier="local", feature="delegate_router").text)
    chat.suggest = getattr(svc, "suggest", None)   # didyoumean.Suggesters: mistyped names get "did you mean ...?"
    if getattr(svc, "stocks", None):  # PS-18: `/stock <name>` runs a Kai-native review and posts the result back into this chat
        chat.stocks = svc.stocks
        svc.stocks.on_finish = lambda row: on_stock_review_finished(chat, row)
    if getattr(svc, "study", None):  # PST-24: "I want to study X" starts a course job; the finished course is posted back into this chat
        chat.study = svc.study
        svc.study.on_finish = completing(svc.notes, lambda row: on_study_finished(chat, row)) if getattr(svc, "notes", None) else (lambda row: on_study_finished(chat, row))
    if getattr(svc, "notes", None):
        chat.notes = svc.notes
        chat.threads = getattr(svc, "threads", None)
        chat.triager = getattr(svc, "triager", None)
    if getattr(svc, "blog", None):
        chat.blog = svc.blog
        svc.blog.on_finish = completing(svc.notes, lambda row: on_blog_finished(chat, row)) if getattr(svc, "notes", None) else (lambda row: on_blog_finished(chat, row))
        svc.blog.on_start = lambda row: on_blog_started(chat, row)
    if getattr(svc, "research", None):  # ADR-018: deep research is a durable job owned by this chat (progress card, plan, result, control words)
        chat.research = svc.research
        svc.research.on_finish = completing(svc.notes, lambda row: on_research_finished(chat, row)) if getattr(svc, "notes", None) else (lambda row: on_research_finished(chat, row))
        svc.research.on_start = lambda row: on_research_started(chat, row)
    if getattr(svc, "build", None):  # ADR-024: a BMAD build is a durable job owned by this chat (gate cards, control words)
        chat.build = svc.build
        svc.build.on_finish = lambda row: on_build_finished(chat, row)
        svc.build.on_start = lambda row: on_build_started(chat, row)
    if getattr(svc, "hands", None):
        _g = getattr(svc, "google", None)
        chat.card_commands = CardCommands(svc.hands, getattr(svc, "automation", None), mail=getattr(_g, "mail", None))
    if getattr(svc, "memory", None) is not None:  # files in chat: local embeddings, temporary, per chat
        chat.attachments = Attachments(st, embed=svc.memory.embed, use_docling=lambda: st.get_setting("docling.enabled", "0") == "1")
    svc.chat = chat
    chat.work = getattr(svc, "work", None)  # the session list marks a chat running while any of its jobs is
    chat.cortex = getattr(svc, "cortex", None)
    chat.ledger = getattr(svc, "ledger", None)
    chat.on_turn = svc.learner.submit  # learn from what the user says, in the background
    observer = getattr(svc, "observer", None)

    async def transcript_ask(kind, prompt):  # H1: action items are written by Claude, logged in the usage ledger
        return (await svc.llm.ask(kind, prompt, tier="claude", feature="transcripts")).text

    plans = roles = None
    if getattr(svc, "cognition", None) is not None:  # PD-60: plan first, run only after the user approves
        plan_llm = (
            BrainLLM(svc.onebrain, "button", actor="user", tier="claude", context=("profile", "memory", "goals", "journeys"))
            if getattr(svc, "onebrain", None)
            else svc.llm
        )  # PO-51: long-horizon plans think through the brain with the user's context

        async def plan_ask(kind, prompt):
            return (await plan_llm.ask(kind, prompt, tier="claude", feature="plan")).text

        plans = PlanFlow(RunStore(st, bus=getattr(svc, "bus", None)), svc.cognition, plan_ask)
        roles = RoleRuns(RunStore(st, bus=getattr(svc, "bus", None)), svc.cognition, svc.hands.registry) if getattr(svc, "hands", None) else None
    if observer is not None:  # PD-51: everything that happens to the user passes through observe()
        learn = chat.on_turn

        async def on_turn(sid, text, ans):
            try:
                await observer.observe_chat(sid, text)
            except Exception:  # noqa: BLE001 - memory is a bonus; the reply never depends on it
                log.warning("observe chat failed", exc_info=True)
            learn(sid, text, ans)

        chat.on_turn = on_turn
        if getattr(chat, "attachments", None) is not None:
            chat.attachments.on_text = observer.observe_file_sync
        br = getattr(svc, "browser", None)
        if br is not None and getattr(br, "runs", None) is not None:
            br.runs.on_done = observer.observe_browser
    transcriber = Transcriber(state_dir(cfg.home) / "models" / "whisper", size=st.get_setting("voice.size", "small"))
    svc.transcriber = transcriber  # janitor unloads it when idle; shutdown releases it

    async def on_startup():
        """Runs inside the app lifespan (on the loop): housekeeping + model preload never block the build."""
        if getattr(chat, "attachments", None) is not None:
            await xcall(chat.attachments.purge_expired)
        if getattr(chat, "turns", None) is not None:
            await chat.turns.recover()  # PI-31: close turns cut off by the last shutdown
        await xcall(transcriber.preload)

    async def routine_ask(q):
        return (await xcall(svc.llm.ask, "step", q, tier="local", feature="routine")).text

    def on_feedback(card, action):
        svc.idle.feedback(card, action)

    async def on_review_approved(rid, resolved=None):
        """PC-21/PC-22: an approved review may be exactly what a paused routine run OR a paused chat
        Cognition run was waiting on - try both, independently, so one hook's failure never hides the
        other's resume. `make_hands_api`'s own `/decide` handler already wraps this whole call in a
        try/except (hands_api.py), but each half stays independent of the other's failure here too."""
        if getattr(svc, "automation", None):
            try:
                await svc.automation.routines.resume_if_pending(rid)
            except Exception:  # noqa: BLE001 - best effort: a routine-resume failure must never block chat's
                log.warning("routine resume_if_pending failed for review %s", rid, exc_info=True)
        try:
            await chat.resume_if_pending(rid, resolved=resolved)   # PRF-50: the decision's ExecResult, never resolved twice
        except Exception:  # noqa: BLE001 - best effort: a chat-resume failure must never block routines'
            log.warning("chat resume_if_pending failed for review %s", rid, exc_info=True)

    async def on_review_failed(rid, reason):
        """The user approved but the action failed: tell the chat run that was waiting, instead of leaving it on "needs your approval"."""
        try:
            await chat.fail_if_pending(rid, reason)
        except Exception:  # noqa: BLE001 - best effort
            log.warning("chat fail_if_pending failed for review %s", rid, exc_info=True)

    async def on_review_decided(rid, approve, resolved=None):
        """PB-09: a decided review resumes the browser (or desktop) run parked on it in the same request (the UI no longer needs a
        second call). PRF-50: `resolved` is the decision's ExecResult, handed on so no run resolves the review again."""
        browser = getattr(svc, "browser", None)
        if browser is not None:
            await browser.runs.resume_for_review(rid, resolved=resolved)
        desktop_runs = getattr(svc, "desktop_runs", None)
        if desktop_runs is not None:
            await desktop_runs.resume_for_review(rid, resolved=resolved)
        if not approve:
            await chat.cancel_if_pending(rid)  # a rejected review ends the chat run parked on it

    extra = [
        make_voice_api(transcriber, svc.audit, st),
        *([make_plans_api(plans, svc.audit)] if plans is not None else []),
        *([make_roles_api(roles, svc.audit)] if roles is not None else []),
        *([make_transcripts_api(Transcripts(observer, svc.cards, transcript_ask, transcriber), svc.audit)] if observer is not None else []),
        make_autostart_api(Autostart(registry or WinRegistry(), svc.audit)),
        make_outbox_api(svc.outbox, st),
        make_cards_api(st, svc.cards, svc.scheduler, svc.audit, on_feedback=on_feedback),
        make_profile_api(svc.profile, svc.audit),
        *([make_feedback_api(svc.feedback, svc.audit, st)] if getattr(svc, "feedback", None) else []),
        make_memory_api(
            svc.memory,
            svc.style,
            svc.audit,
            st,
            brain=getattr(svc, "brain", None),
            dream=getattr(svc, "dream", None),
            executive=getattr(svc, "executive", None),
            registry=getattr(getattr(svc, "hands", None), "registry", None),
            prefs=getattr(svc, "prefs", None),
        ),
        make_search_api(st, svc.cards, svc.memory),
        make_events_api(svc.bus, svc.stop),
        make_library_api(lib, st, svc.audit, skillchat=getattr(chat, "skillstudio", None)),
        *([make_teams_api(svc.teams, getattr(chat.teamchat, "agentchat", None))] if getattr(chat, "teamchat", None) is not None else []),   # PTM-74
        make_grounding_api(st, svc.dual_grounding, svc.audit),
        make_health_api(getattr(svc, "hands", None)),
        make_security_api(), *([make_backup_api(svc.backups)] if getattr(svc, "backups", None) else []),   # production readiness
        make_runs_api(st, svc.bus),
        *([make_onebrain_api(svc.onebrain, svc.journeys, getattr(svc, "explorer", None))] if getattr(svc, "onebrain", None) else []),
        make_onboarding_api(st, svc.audit),
        *(
            [
                make_hands_api(
                    svc.hands,
                    st,
                    svc.audit,
                    on_approved=on_review_approved,
                    on_decided=on_review_decided,
                    on_failed=on_review_failed,
                    desktop=getattr(svc, "desktop", None),
                    desktop_grants=getattr(svc, "desktop_grants", None),
                )
            ]
            if getattr(svc, "hands", None)
            else []
        ),
        *([make_browser_api(svc.browser, svc.audit)] if getattr(svc, "browser", None) else []),
        *([make_computer_api(svc.computer, svc.audit)] if getattr(svc, "computer", None) else []),
        *([make_google_api(svc.google, svc.audit)] if getattr(svc, "google", None) else []),
        *([make_automation_api(svc.automation, routine_ask)] if getattr(svc, "automation", None) else []),
        make_threads_api(st, svc.audit),
        make_news_images_api(state_dir(cfg.home) / "data" / "cache" / "news_images"),
        *([make_activity_api(svc)] if getattr(svc, "hands", None) else []),
        *([make_finance_api(svc.finance, svc.audit, lambda: getattr(svc, "documents", None))] if getattr(svc, "finance", None) else []),
        *([make_documents_api(svc.documents, svc.audit, getattr(svc, "pdfjobs", None))] if getattr(svc, "documents", None) else []),
        *([make_mcp_api(svc.hands, st, svc.audit)] if getattr(svc, "hands", None) else []),
        *([make_mcp_manager_api(svc.mcp, svc.audit)] if getattr(svc, "mcp", None) else []),
        *([make_delegate_api(svc.delegate)] if getattr(svc, "delegate", None) else []),
        *([make_stocks_api(svc.stocks)] if getattr(svc, "stocks", None) else []),
        *([make_study_api(svc.study, make_session=lambda title: st.a.create_session(title))] if getattr(svc, "study", None) else []),
        *([make_blog_api(svc.blog)] if getattr(svc, "blog", None) else []),
        *([make_research_api(svc.research)] if getattr(svc, "research", None) else []),
        *([make_build_api(svc.build)] if getattr(svc, "build", None) else []),
        *([make_work_api(svc.work)] if getattr(svc, "work", None) else []),
        *([make_thread_api(svc.threads, make_session=lambda title: st.a.create_session(title), triager=getattr(svc, "triager", None), proposals=getattr(svc, "proposals", None))] if getattr(svc, "threads", None) else []),
        *(
            [
                make_notes_api(
                    svc.notes,
                    todo=getattr(getattr(svc, "automation", None), "todo", None),
                    blog_service=getattr(svc, "blog", None),
                    study_service=getattr(svc, "study", None),
                    google_tasks=getattr(getattr(svc, "google", None), "tasks", None),
                    make_session=lambda title: st.a.create_session(title),
                    work=getattr(svc, "work", None),
                    chat=chat,
                    goals=getattr(getattr(svc, "automation", None), "goals", None),
                )
            ]
            if getattr(svc, "notes", None)
            else []
        ),
        *([make_share_api(st, chat.attachments, [
            *([research_source(svc.research)] if getattr(svc, "research", None) else []),
            *([study_source(svc.study)] if getattr(svc, "study", None) else []),
            *([blog_source(svc.blog)] if getattr(svc, "blog", None) else []),
            *([note_source(svc.notes)] if getattr(svc, "notes", None) else []),
        ])] if getattr(chat, "attachments", None) is not None else []),   # PR-02: send a report/course/post/note into a chat
        make_spa_router(),
    ]
    downloads = JobManager(svc.mc.provider)
    if getattr(svc, "work", None):  # PW-03: model downloads are long-running work too
        svc.work.register("downloads", lambda: download_rows(downloads), lambda jid: aio.run_blocking(downloads.cancel, jid))
    models = make_models_api(st, cfg, svc.mc, downloads, Catalog(st))
    obs_api = make_obs_api(st, svc.ledger, svc.audit, svc.budgets, svc.llm, extra_health=lambda: resource_health(svc))
    settings = {
        "local_model": cfg.local_model,
        "embed_model": cfg.embed_model,
        "ollama": cfg.ollama_host,
        "allowed_senders": ",".join(sorted(cfg.allowed_senders)),
        "google_key_set": bool(cfg.google_api_key),
    }
    app = create_app(
        st,
        set(cfg.allowed_senders),
        state_dir(cfg.home) / "data" / "dropped.log",
        skills=lib,
        approvals=approvals,
        settings=settings,
        chat=chat,
        models=models,
        obs=obs_api,
        extra=extra,
    )
    sysr = APIRouter()

    @sysr.post("/api/system/shutdown")
    async def shutdown(request: Request):
        """Graceful stop used by the desktop shell: end loops, free models and RAM. Local requests only."""
        if not request.client or request.client.host not in ("127.0.0.1", "::1", "testclient"):
            raise Validation("Shutdown is only allowed from this PC.")
        await xcall(svc.audit.record, "user", "system.shutdown", "app")
        await xcall(svc.shutdown)
        return {"stopped": True}

    @sysr.get("/api/system/resources")
    async def resources():
        return await xcall(resource_health, svc)

    app.include_router(sysr)
    token = os.environ.get("KAI_TOKEN")
    if token:  # set by the desktop shell: per-run token + Origin check (see security.py)
        install_token_guard(app, token)
    install_security_headers(app)
    app.state.startup_hooks.append(on_startup)
    app.state.shutdown_hooks.append(svc.shutdown)  # Ctrl+C / normal exit also releases everything
    return app, svc


def resource_health(svc) -> dict:
    """Process memory, live threads and resident models: visible on /api/health for leak-spotting."""
    out = {"threads": sorted(t.name for t in threading.enumerate()), "thread_count": threading.active_count()}
    try:
        p = psutil.Process()
        out["rss_mb"] = round(p.memory_info().rss / 1e6)
        out["open_files"] = len(p.open_files())
    except Exception:  # noqa: BLE001 - psutil optional
        log.debug("psutil stats unavailable", exc_info=True)
    try:
        out["models"] = svc.resources.status()
    except Exception:  # noqa: BLE001
        out["models"] = {"resident": []}
    return {"resources": out}
