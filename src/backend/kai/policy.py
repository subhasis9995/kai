"""Deterministic policy engine (A-T2). Pure function: no LLM, no I/O.

decide(tool, ctx) -> Decision(action in allow|review|deny, reason). The LLM never grants itself permission."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .tools_registry import ALWAYS_REVIEW_TAG, Risk, Tool

if TYPE_CHECKING:
    from .agent_scope import AgentScope

ALLOW, REVIEW, DENY = "allow", "review", "deny"
AUTONOMY = ("ask_always", "ask_external", "trusted_routines")  # Settings > Autonomy; default ask_external


@dataclass
class Ctx:
    """Execution context for one tool call."""
    actor: str = "user"                 # user | routine | scheduler | system
    tainted: bool = False               # untrusted content is in the prompt/context
    injection: bool = False             # a prompt injection pattern was detected in untrusted content
    autonomy: str = "ask_external"
    interactive: bool = True            # a human can approve now
    paused: bool = False                # global kill switch
    domain: str = ""                    # site/host the call acts on, if any
    grants: set = field(default_factory=set)   # {(domain, "read"|"interact"|"login")}
    task_id: int | None = None
    account: str = ""                   # connection id a review is bound to
    user_text: str = ""                 # what the user actually asked (for provenance)
    scope: AgentScope | None = None     # AG-8: a scoped agent's tool allowlist + risk ceiling; Executor enforces it
    dry_run: bool = False               # PSK-04: reads run, anything above READ is only recorded ("would call"), never executed
    dry_log: list | None = None         # PSK-04: where a dry run records what it would have done (shared across the per-call copies)


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str


def _need_grant(tool: Tool, ctx: Ctx) -> str | None:
    for kind in ("interact", "login"):
        if kind in tool.tags and ctx.domain and (ctx.domain, kind) not in ctx.grants:
            return kind
    return None


def _review_or_deny(ctx: Ctx, reason: str) -> Decision:
    return Decision(REVIEW if ctx.interactive else DENY, reason)


RESTRICTED_KINDS = ("script", "cookies")   # tool tags that are DENIED unless the user granted that kind for the site


def decide(tool: Tool, ctx: Ctx) -> Decision:
    for kind in RESTRICTED_KINDS:
        if kind in tool.tags and (not ctx.domain or (ctx.domain, kind) not in ctx.grants):
            return Decision(DENY, f"needs a '{kind}' grant for this site (Settings > Permissions); denied by default")
    if "clean_context" in tool.tags and (ctx.tainted or ctx.injection):   # AG-7: e.g. memory_promote after a hostile page
        return Decision(DENY, "not allowed after reading untrusted content in this run")
    r = tool.risk
    if ctx.paused and r > Risk.READ:
        return Decision(DENY, "agent paused (kill switch)")
    if ALWAYS_REVIEW_TAG in tool.tags and r < Risk.FINANCIAL:   # PRF-51: e.g. a merged change set: the user sees its diff first
        return _review_or_deny(ctx, "this change set is applied only after you approve its diff")
    if r == Risk.FINANCIAL:
        if not ctx.interactive or ctx.actor in ("routine", "scheduler"):
            return Decision(DENY, "financial actions are never autonomous")
        return Decision(REVIEW, "financial action needs explicit approval")
    if r == Risk.CREDENTIAL:
        if not ctx.interactive or ctx.actor in ("routine", "scheduler"):
            return Decision(DENY, "credential use needs a present user")
        if ctx.tainted or (ctx.domain, "login") not in ctx.grants:
            return Decision(REVIEW, "credential use on untrusted/ungranted context")
        return Decision(ALLOW, "login grant on clean context")
    if ctx.injection and r > Risk.READ:
        return _review_or_deny(ctx, "a fetched page or message looked like a prompt injection")
    if r == Risk.DESTRUCTIVE:
        return _review_or_deny(ctx, "destructive action")
    if r == Risk.WRITE_EXTERNAL:
        return _review_or_deny(ctx, "external write with untrusted context" if ctx.tainted
                               else "external write always reviewed")
    grant = _need_grant(tool, ctx)
    if grant:
        return _review_or_deny(ctx, f"first '{grant}' use of {ctx.domain}")
    if r == Risk.WRITE_LOCAL:
        if ctx.tainted and ({"network", "unisolated"} & set(tool.tags)):
            return _review_or_deny(ctx, "runs code without isolation after reading untrusted content" if "unisolated" in tool.tags else "network use with untrusted context")
        if ctx.autonomy == "ask_always":
            return _review_or_deny(ctx, "autonomy: ask always")
        return Decision(ALLOW, "local write")
    return Decision(ALLOW, "read")
