"""PSK-21: build Skill Studio on the running services (one composition point, called by `webapp.build_web`)."""
from __future__ import annotations

from ..agent_loop import LLMActionModel
from ..onebrain.brain import BrainLLM
from ..onebrain.catalog import Catalog
from .chat import SkillChat
from .service import SkillStudio
from .tools import register_skill_tools
from .trial import make_loop_runner


def build_studio(svc, lib, cfg, catalog_fn=None) -> SkillChat | None:
    """-> the chat face, or None when this install has no hands (nothing to trial against) or no model gateway."""
    hands = getattr(svc, "hands", None)
    if hands is None or lib is None or not hasattr(getattr(svc, "llm", None), "ask"):
        return None
    brain = getattr(svc, "onebrain", None)
    model_llm = BrainLLM(brain, "task", actor="user", tier="local") if brain is not None else svc.llm
    model = LLMActionModel(model_llm, kind="chat_step", prompt="agent_chat_step")
    runner = make_loop_runner(model, hands.executor, hands.registry)
    if catalog_fn is None:
        catalog_fn = brain.fresh_catalog if brain is not None else (lambda: Catalog.build(hands.registry))
    computer = getattr(svc, "computer", None)

    def sandbox(code: str) -> dict:
        if computer is None:
            return {"ok": False, "reason": "unverified", "error": "sandbox offline: the code was not run", "sandbox": False}
        res = computer.run(["python", "-c", code])
        return {"ok": res.returncode == 0, "output": res.stdout or res.stderr, "exit_code": res.returncode, "sandbox": True}

    studio = SkillStudio(lib, svc.llm.ask, catalog_fn, runner, svc.st, audit=getattr(svc, "audit", None), sandbox=sandbox if computer is not None else None,
                         embed=getattr(svc, "embed", None))
    chat = SkillChat(studio)
    register_skill_tools(hands.registry, chat)
    svc.skillstudio = studio
    return chat
