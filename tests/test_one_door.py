"""One door (PO-00, SPEC-onebrain OB-1, ADR-015): every model call and tool call must start in the brain.

An AST scan lists each module under src/kai that calls a model (`<x>llm.ask/.stream`, `llm(...)`, `ask(...)`) or runs a tool
(`executor.execute`, `registry.call`). Every hit must be classified below:

  infra   the door itself or plumbing the brain stands on (gateway, executor, wiring) - stays
  brain   reasoning stages that move into `kai/onebrain/` - stays
  node    a capability's own internals (a tool handler or agent that calls a model for its own job) - stays
  routed  calls an injected model handle that services sets to the brain's BrainLLM (a wiring test proves it)
  bypass  starts work outside the brain - must be routed through `Brain.handle`; the PO task that removes it is named

A new module that calls a model or a tool fails until it is classified; a `bypass` whose task is marked done in
TASKS-onebrain.md fails until the entry (and the bypass) is gone; a stale entry fails too, so the list only shrinks."""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "backend" / "kai"
TASKS = ROOT / "docs" / "tasks" / "TASKS-onebrain.md"

MODEL_ATTRS = ("ask", "stream", "ask_tools")
MODEL_FUNCS = ("llm", "_llm", "ask", "_ask")
EXEC_BASES = ("executor", "ex", "_executor", "inner")
REG_BASES = ("registry", "reg", "_registry")
HOPS = ("xcall", "aw", "call", "run_blocking")

ALLOW = {
    # infra
    "gateway_llm.py": ("infra", "the single LLM entry point (A-X5)"),
    "executor.py": ("infra", "the single tool entry point (A-T1)"),
    "hands.py": ("infra", "gated wrappers over the executor"),
    "agent_loop.py": ("infra", "ReAct loop used by the brain and agents"),
    "context_compactor.py": ("infra", "the loop's step-history summarizer; calls the loop model's own ledgered local-tier ask (AG-1)"),
    "agent_native.py": ("infra", "native tool-calling action model (H-L3)"),
    "mcp/server.py": ("infra", "external agents call tools over MCP; they are their own brain, policy still applies"),
    "services.py": ("infra", "wiring: hands llm.ask to components"),
    "webapp.py": ("infra", "wiring: hands llm.ask to components"),
    "presenter.py": ("infra", "lays out an answer after the brain wrote it (ADR-013)"),
    # brain stages (move into onebrain/ in PO-02..PO-21)
    "cognition.py": ("brain", "tool-calling loop"),
    "decompose.py": ("brain", "plan -> tree -> synthesize"),
    "planner.py": ("brain", "task tree"),
    "tree_exec.py": ("brain", "tree runner"),
    "understand.py": ("brain", "perceive"),
    "turn_intent.py": ("brain", "follow-up rewrite, safety net of understand"),
    "freshness.py": ("brain", "freshness gate"),
    "ladder.py": ("brain", "becomes the `ladder` node executor (PO-21)"),
    "metacognition.py": ("brain", "critic"),
    # capability internals
    "memory.py": ("node", "fact extraction (Learner)"),
    "style.py": ("node", "style distillation"),
    "stockreview/research.py": ("node", "stock_analysis internals"),
    "study/llm.py": ("node", "study_course and blog_write internals: the one wrapper that sends every stage's call to the gateway, with the job's money meter"),
    "study/lesson.py": ("node", "study_course internals: writes one lesson of a course"),
    "study/tutor.py": ("node", "the in-lesson tutor: answers, rewrites and quizzes for the lesson that is open (a brain decision of shape `study`)"),
    "browser/service.py": ("node", "browser agent model"),
    "browser/recipes.py": ("node", "browser recipe replay"),
    "documents/job.py": ("node", "pdf job tool steps"),
    "finance/service.py": ("node", "merchant categorisation"),
    "skillstudio/author.py": ("node", "skill_create internals: drafts a skill with Claude only (strict `skill_author` gateway kind, ADR-026); reached from the skill_create tool"),
    "skillstudio/review.py": ("node", "skill_create internals: the independent Claude-only review of a skill draft (strict `skill_review` gateway kind, ADR-026)"),
    "skillstudio/trial.py": ("node", "skill_create internals: the dry-run trial of a skill draft (an AgentLoop under Ctx.dry_run, scoped to the skill's own tools; writes only recorded) and one Claude-only judge call"),
    "skillstudio/wire.py": ("node", "skill_create internals: composes the studio on the running services (the trial AgentLoop model is a BrainLLM, every author/review call is the gateway)"),
    "teams/planner.py": ("node", "team_plan internals (ADR-027): one gateway call (kinds team_plan/team_draft/team_review, Claude only) drafts a team; the plan is linted before anything runs"),
    "teams/wire.py": ("node", "team_run internals: composes the team service on the running services (every model call is the gateway, every tool call the Executor with a strict scope)"),
    "teams/agent_studio.py": ("node", "agent_create internals (ADR-027): Claude-only gateway calls (team_draft/team_review), a dry-run trial under a strict scope, and a person's approval; mirrors skillstudio/service.py"),
    "teams/exec.py": ("node", "team_run internals (ADR-027): runs one team member as an AgentLoop with its strict scope; every model call is the gateway's, ledgered as <run>:<role>"),
    "backends.py": ("node", "AgentBackend implementations"),
    "resolver.py": ("node", "resolve_site tool"),
    "entities.py": ("node", "L-tier entity extractor inside observe()"),
    "transcripts.py": ("node", "action extraction from a transcript"),
    # bypasses - each removed by the named task
    "_chat_answer.py": ("node", "chat executors (reply, ladder, loop) run only from a brain Decision via _ChatRoutingMixin._execute"),
    "chat_cards.py": ("node", "executor of the brain's `card` rule plan (/mail, /agenda ...): runs one READ capability via the Executor"),
    "delegate_router.py": ("routed", "webapp gives the Router a BrainLLM ask (the Claude Code offer is a brain node)"),
    "orchestrator.py": ("routed", "__main__._build gives it BrainLLM + the brain's skill picker + journeys"),
    "planning.py": ("routed", "webapp gives PlanFlow a BrainLLM plan_ask with the user's context"),
    "goal_planner.py": ("routed", "plan_ask via _brain_llm with profile/memory/goals context"),
    "threads/pursue.py": ("node", "calls Mandate.ask, which records a question for the user; it is a database row, not a model call"),
    "dream.py": ("routed", "DreamEngine(llm=BrainLLM tier local, lesson_llm=BrainLLM tier claude)"),
    # routed: the module calls an injected model handle, and services gives it the brain's `BrainLLM` (each call a planned compose
    # step with an origin and a journey) - proven by tests/test_onebrain.py::test_services_route_background_model_calls_through_the_brain
    "automation/service.py": ("routed", "routine parse, jokes, goal plans via _brain_llm"),
    "automation/routines.py": ("node", "runs a routine's stored plan through the executor; every run is a journey (on_finished)"),
    "channels_more.py": ("node", "ingest_docs takes an injected model; no production caller"),
    "brief.py": ("routed", "Briefer(llm=BrainLLM)"),
    "ai_news.py": ("routed", "AINews(llm=BrainLLM)"),
    "humor.py": ("routed", "ask comes from automation/service step_llm"),
    "idle.py": ("routed", "IdleBrain(llm=BrainLLM)"),
    "google/categorizer.py": ("routed", "mail triage and reply drafting via BrainLLM from google/service.py"),
}


def _name(n) -> str:
    if isinstance(n, ast.Name):
        return n.id
    if isinstance(n, ast.Attribute):
        return f"{_name(n.value)}.{n.attr}"
    if isinstance(n, ast.Call):
        return _name(n.func) + "()"
    return "?"


def scan_source(text: str) -> set[str]:
    """Kinds of door use in one module: {'model', 'tool'}."""
    kinds = set()
    for n in ast.walk(ast.parse(text)):
        if isinstance(n, ast.Attribute):
            base = _name(n.value).lower().split(".")[-1]
            if n.attr in MODEL_ATTRS and ("llm" in base or "gateway" in base):
                kinds.add("model")
            if (n.attr == "execute" and base in EXEC_BASES) or (n.attr == "call" and base in REG_BASES):
                kinds.add("tool")
        elif isinstance(n, ast.Call):
            fn = _name(n.func).split(".")[-1]
            if fn in MODEL_FUNCS:
                kinds.add("model")
            elif fn in HOPS and n.args and _name(n.args[0]).split(".")[-1].lower() in (*MODEL_FUNCS, "lesson_llm"):
                kinds.add("model")   # xcall(self.llm, kind, prompt) / call(self.ask, ...)
    return kinds


def scan() -> dict[str, set[str]]:
    out = {}
    for p in sorted(SRC.rglob("*.py")):
        rel = p.relative_to(SRC).as_posix()
        if rel.startswith("onebrain/"):
            continue
        kinds = scan_source(p.read_text(encoding="utf-8"))
        if kinds:
            out[rel] = kinds
    return out


def _task_status() -> dict[str, str]:
    return {m.group(1): m.group(2) for m in re.finditer(r"^\| (PO-\d+) \| \[(.)\]", TASKS.read_text(encoding="utf-8"), re.M)}


def test_scanner_sees_model_and_tool_calls():
    assert scan_source("async def f(self):\n    await self.llm.ask('k', 'p')") == {"model"}
    assert scan_source("def f(llm):\n    return llm('k', 'p')") == {"model"}
    assert scan_source("async def f(self):\n    await xcall(self.llm, 'k', 'p')") == {"model"}
    assert scan_source("async def f(self):\n    await self.executor.execute('t', {}, c, t)") == {"tool"}
    assert scan_source("def f(reg):\n    reg.call('t', {})") == {"tool"}
    assert scan_source("def f(c):\n    c.execute('select 1')") == set()


def test_every_door_user_is_classified():
    unknown = sorted(set(scan()) - set(ALLOW))
    assert not unknown, ("these modules call a model or a tool outside the brain; route them through Brain.handle or classify them "
                         f"in tests/test_one_door.py ALLOW: {unknown}")


def test_no_stale_entries():
    stale = sorted(set(ALLOW) - set(scan()))
    assert not stale, f"no longer call a model/tool - remove from ALLOW: {stale}"


def test_bypasses_name_an_open_task():
    status = _task_status()
    for mod, (cls, why) in ALLOW.items():
        assert cls in ("infra", "brain", "node", "routed", "bypass"), mod
        if cls == "bypass":
            assert why in status, f"{mod}: {why} is not a task in TASKS-onebrain.md"
            assert status[why] != "x", f"{mod} still bypasses the brain but {why} is marked done"
