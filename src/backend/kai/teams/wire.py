"""PTM-35: build the team service on the running services (one composition point, called by `webapp.build_web`)."""
from __future__ import annotations

from ..agent_loop import LLMActionModel
from ..agent_scope import AgentScope  # noqa: F401 - documented dependency
from ..onebrain.brain import BrainLLM
from ..onebrain.catalog import Catalog
from ..orchestrator_barrier import BarrierManager
from ..skillstudio.trial import make_loop_runner
from .agent_chat import AgentChat
from .agent_studio import AgentStudio
from .agent_tools import register_agent_tools
from .agents import AgentLibrary
from .catalog import planner_catalog
from .chat import TeamChat, on_team_finished, on_team_started
from .exec import AgentLoopExec
from .planner import TeamPlanner
from .playbooks import Playbooks
from .runner import TeamRunner
from .service import TeamService
from .store import TeamStore
from .tools import register_team_tools


def build_teams(svc, chat, cfg, skills_lib=None, skillchat=None) -> TeamChat | None:
    """-> the chat face, or None when this install has no hands or no model gateway."""
    hands = getattr(svc, "hands", None)
    if hands is None or not hasattr(getattr(svc, "llm", None), "ask"):
        return None
    brain = getattr(svc, "onebrain", None)
    agents = AgentLibrary(cfg.home)
    pbs = Playbooks(cfg.home, agents)
    base_fn = brain.fresh_catalog if brain is not None else (lambda: Catalog.build(hands.registry))
    catalog_fn = lambda: planner_catalog(base_fn(), pbs)   # noqa: E731 - roles and playbooks join the planner's own catalog only
    store = TeamStore(svc.st)
    runner = TeamRunner(store, getattr(svc, "barriers", None) or BarrierManager(svc.st), AgentLoopExec(svc.llm, hands.executor, hands.registry, svc.st))
    planner = TeamPlanner(svc.llm.ask, pbs, catalog_fn, embed=getattr(svc, "embed", None))
    service = TeamService(store, runner, planner, registry=hands.registry, catalog_fn=catalog_fn, skills_lib=skills_lib, agents_lib=agents,
                          audit=getattr(svc, "audit", None), on_start=lambda row: on_team_started(chat, row), on_finish=lambda row: on_team_finished(chat, row))
    model_llm = BrainLLM(brain, "task", actor="user", tier="local") if brain is not None else svc.llm
    runner_fn = make_loop_runner(LLMActionModel(model_llm, kind="chat_step", prompt="agent_chat_step"), hands.executor, hands.registry)
    studio = AgentStudio(agents, svc.llm.ask, catalog_fn, runner_fn, svc.st, parent_tools_fn=service.parent_tools, teams=store, audit=getattr(svc, "audit", None),
                         embed=getattr(svc, "embed", None))
    agentchat = AgentChat(studio)
    register_agent_tools(hands.registry, agentchat)
    svc.agent_studio = studio
    if getattr(svc, "janitor", None) is not None:   # PTM-71: a deleted agent is kept 30 days, then purged
        svc.janitor.add("agent-trash", lambda: agents.purge_trash(30), daily=True)
    face = TeamChat(service, skillchat, agentchat)
    if skillchat is not None:
        skillchat.studio.team_names = pbs.names   # a skill's `team:` is linted against the playbooks that exist
    register_team_tools(hands.registry, face)
    svc.teams = service
    return face
