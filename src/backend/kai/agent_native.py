"""H-L3 / ADR-019 D5: the local tier picks the next action with Ollama's native tool calling.

Same model protocol as `agent_loop.LLMActionModel` (`next(goal, history, tools) -> Act | Final`), so Executor/policy are unchanged.
"""
import datetime
import json
import logging
import re

from . import aio, prompts
from .agent_loop import Act, Final, LLMActionModel
from .context_compactor import ContextCompactor
from .errors import BadOutput
from .llm import aw

log = logging.getLogger("kai.agent_native")


def to_ollama_tools(schemas: list[dict]) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": s["name"],
                "description": (s.get("description") or "")[:300],
                "parameters": s.get("parameters") or {"type": "object", "properties": {}},
            },
        }
        for s in schemas
    ]


class NativeActionModel:
    def __init__(self, gateway, *, kind="agent_step", prompt="agent_chat_step", max_prompt_chars=None, compactor=None):
        self.gateway = gateway
        self.kind = kind
        self.prompt = prompt
        self.max_prompt_chars = max_prompt_chars
        # AG-1: pinned lines whole, old steps folded into a summary on the local tier (ledgered by the gateway)
        self.compactor = compactor or ContextCompactor(self._summarize if max_prompt_chars else None)

    async def _summarize(self, kind, prompt):
        reply = await aw(self.gateway.ask(kind, prompt, tier="local"))
        return getattr(reply, "text", reply)

    @aio.dual
    async def next(self, goal: str, history: list[str], tools: list[dict]):
        # messages: one user message = the rendered step prompt WITHOUT the "Reply ONLY one JSON object" block
        # (tools="(see tool definitions)"); history through the same ContextCompactor as LLMActionModel (AG-1).
        today = datetime.date.today().isoformat()
        budget = None
        if self.max_prompt_chars:
            fixed = len(prompts.get(self.prompt, today=today, goal=goal, tools="(see tool definitions)", history=""))
            budget = max(200, self.max_prompt_chars - fixed)
        hist = await self.compactor.compact(history, budget) or "(nothing yet)"

        p = prompts.get(self.prompt, today=today, goal=goal, tools="(see tool definitions)", history=hist)
        p = re.sub(
            r"Reply format:\s*Reply ONLY one JSON object[^\n]*(\n[^\n]+)*?(?=\n\n|\Z)",
            "Reply format:\nUse native tool calls to execute tools, or reply with your final answer.",
            p,
            flags=re.S,
        )

        messages = [{"role": "user", "content": p}]
        tool_schemas = to_ollama_tools(tools)
        tool_names = {t["name"] for t in tools}

        reply = await aw(self.gateway.ask_tools(self.kind, messages, tool_schemas))
        if reply.calls:
            call = reply.calls[0]
            fn = call.get("function") or {}
            name = fn.get("name") or call.get("name")
            args = fn.get("arguments") if "arguments" in fn else call.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except (ValueError, TypeError):
                    args = {}
            if not isinstance(args, dict):
                args = {}
            if name not in tool_names:
                # unknown name -> one retry with a user message "Unknown tool <name>. Use one of: ..." then BadOutput
                retry_msgs = [
                    *messages,
                    {"role": "assistant", "content": reply.text or f"call {name}"},
                    {"role": "user", "content": f"Unknown tool {name}. Use one of: {', '.join(sorted(tool_names))}"},
                ]
                r2 = await aw(self.gateway.ask_tools(self.kind, retry_msgs, tool_schemas))
                if r2.calls:
                    c2 = r2.calls[0]
                    f2 = c2.get("function") or {}
                    n2 = f2.get("name") or c2.get("name")
                    a2 = f2.get("arguments") if "arguments" in f2 else c2.get("arguments") or {}
                    if isinstance(a2, str):
                        try:
                            a2 = json.loads(a2)
                        except (ValueError, TypeError):
                            a2 = {}
                    if not isinstance(a2, dict):
                        a2 = {}
                    if n2 in tool_names:
                        return Act(n2, a2)
                raise BadOutput(f"Unknown tool {name} after retry")
            return Act(name, args)

        if (reply.text or "").strip():
            # try LLMActionModel.parse(reply.text) first (some models still emit JSON), else Final(reply.text)
            try:
                return LLMActionModel.parse(reply.text)
            except BadOutput:
                return Final(reply.text.strip())

        raise BadOutput("Empty reply from model")


_NATIVE_CACHE: dict[str, bool] = {}


async def native_supported(gateway) -> bool:
    """Capability check: setting agent.native_tools (off|on|auto, read via the store settings the same way hands.autonomy() reads agent.autonomy);
    auto = call the provider's show(model) once and cache 'tools' in capabilities. Any exception -> False."""
    try:
        if getattr(gateway, "mode", None) and gateway.mode() == "claude_only":
            return False   # no local model in this mode: the loop uses JSON actions on Claude
        st = (
            getattr(gateway, "store", None)
            or getattr(getattr(gateway, "ledger", None), "st", None)
            or getattr(getattr(gateway, "audit", None), "st", None)
        )
        setting = st.get_setting("agent.native_tools", "auto") if st else "auto"
        if setting == "off":
            return False
        if setting == "on":
            return True
        # auto
        local = getattr(gateway, "local", None)
        if not local:
            return False
        mc = getattr(local, "mc", None)
        if mc:
            provider, model = mc.resolve("agent_step")
        else:
            provider, model = local, getattr(local, "cfg", None) and local.cfg.local_model
        if not provider or not model:
            return False
        key = f"{getattr(provider, 'id', type(provider).__name__)}:{model}"
        if key in _NATIVE_CACHE:
            return _NATIVE_CACHE[key]
        if hasattr(provider, "show"):
            info = await aw(provider.show(model))
            supported = "tools" in (info.get("capabilities") or [])
            _NATIVE_CACHE[key] = supported
            return supported
        return False
    except Exception:
        return False
