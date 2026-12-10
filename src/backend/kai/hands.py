"""Composition root for the agent "hands" (ADR-006): registry, policy, reviews, receipts, vault, grants, kill switch.

`build_hands` is additive: it only creates its own tables. `gated_functions` re-exposes registry tools as plain
callables (same names/signatures/docstrings as before) so the ADK agent keeps working while every call is now
policy-checked, audited and receipted."""
import functools
import inspect
import logging
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace

from pydantic import create_model

from . import aio
from .executor import Executor
from .grants import Grants
from .killswitch import KillSwitch
from .llm import aw
from .log import get_cid
from .policy import AUTONOMY, Ctx
from .receipts import Receipts
from .reviews import Reviews
from .taint import TaintTracker, wrap_untrusted
from .tools_registry import Risk, Tool, ToolRegistry, Untrusted
from .vault import Vault, default_backend

log = logging.getLogger("kai.hands")

# name -> (risk, output is untrusted external content)
BUILTIN_RISK = {
    "dual_search": (Risk.READ, True),
    "fetch_web_page": (Risk.READ, True),
    "recall_memory": (Risk.READ, False),
    "read_workspace_file": (Risk.READ, False),
    "sandbox_run": (Risk.WRITE_LOCAL, False),
    "write_workspace_file": (Risk.WRITE_LOCAL, False),
}


def build_hands(st, audit, vault_path=None) -> SimpleNamespace:
    reg = ToolRegistry()
    ks = KillSwitch(st, audit)
    vault = Vault(default_backend(vault_path or (Path(st_path(st)).parent / "vault.json")), audit)
    reviews, receipts, grants = Reviews(st, audit), Receipts(st), Grants(st, audit)
    ex = Executor(reg, reviews, receipts, audit, grants, ks, vault)
    h = SimpleNamespace(registry=reg, reviews=reviews, receipts=receipts, grants=grants, killswitch=ks, vault=vault,
                        executor=ex, _trackers=OrderedDict())

    def tracker_for(cid=None) -> TaintTracker:
        cid = cid or get_cid()
        t = h._trackers.get(cid)
        if t is None:
            t = h._trackers[cid] = TaintTracker()
            while len(h._trackers) > 256:
                h._trackers.popitem(last=False)
        return t

    def autonomy() -> str:
        v = st.get_setting("agent.autonomy", "ask_external")
        return v if v in AUTONOMY else "ask_external"

    h.tracker_for, h.autonomy = tracker_for, autonomy
    return h


def st_path(st) -> str:
    try:
        row = st.conn.execute("pragma database_list").fetchone()
        return row["file"] or "."
    except Exception:  # noqa: BLE001 - in-memory db etc.
        return "."


def register_builtin(h, fns: list) -> list[str]:
    """Register the existing ADK tool functions (P34-01 migration) under their risk tiers."""
    names = []
    for fn in fns:
        risk, untrusted = BUILTIN_RISK.get(fn.__name__, (Risk.WRITE_LOCAL, True))  # unknown = cautious
        sig = inspect.signature(fn)
        fields = {p: (p_.annotation if p_.annotation is not inspect.Parameter.empty else str,
                      ... if p_.default is inspect.Parameter.empty else p_.default)
                  for p, p_ in sig.parameters.items()}
        model = create_model(f"{fn.__name__}_args", **fields)
        h.registry.register(Tool(fn.__name__, (fn.__doc__ or fn.__name__).strip(), model, risk, fn,
                                 untrusted_output=untrusted), replace=True)
        names.append(fn.__name__)
    return names


def _render(res) -> str:
    if res.status == "ok":
        v = res.value
        return wrap_untrusted(v.source, v.text) if isinstance(v, Untrusted) else str(v)
    if res.status == "review":
        return f"REVIEW_REQUIRED: waiting for the user to approve (review {res.review_id}). Do not retry."
    if res.status == "uncertain":
        return "UNCERTAIN_WRITE: the action may or may not have happened. Do not retry; tell the user."
    return f"{'DENIED' if res.status == 'denied' else 'ERROR'}: {res.reason}"


def gated_functions(h, names=None, *, actor="user", user_text=lambda: "") -> list:
    """Async callables with the original signatures/docstrings that execute through the Executor."""
    out = []
    for tool in h.registry.list():
        if names is not None and tool.name not in names:
            continue
        orig = tool.handler

        def make(tool=tool, orig=orig):
            @functools.wraps(orig)
            @aio.dual
            async def gated(*a, **k):
                # async so the ADK runner awaits it on the loop; the gate (policy, review, receipt, audit) is awaited
                bound = inspect.signature(orig).bind(*a, **k)
                bound.apply_defaults()
                autonomy = await aio.run_blocking(h.autonomy)
                ctx = Ctx(actor=actor, autonomy=autonomy, user_text=user_text() or "")
                res = await aw(h.executor.execute(tool.name, dict(bound.arguments), ctx, h.tracker_for()))
                return _render(res)
            gated.__name__ = tool.name
            gated.__doc__ = tool.description
            return gated
        out.append(make())
    return out
