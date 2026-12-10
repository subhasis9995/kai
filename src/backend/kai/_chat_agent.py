"""ChatEngine mixin: default free-text chat routed through Cognition's tool-calling loop (PC-16, C-B8), over
the whole ToolRegistry (no Risk.READ ceiling) with room for a real multi-step plan (max_steps=12). Replaces
the old unconditional ladder fallback for messages that don't match any fast-path command/regex, but only
once real tools (agent hands) exist to pick from - without hands there is nothing to call, so the ladder (or
plain chat) remains the answer engine, exactly as before (part of the chat.py split, see chat.py).

A run that pauses at `awaiting_review` renders as an inline message in the chat stream itself (an approval
card the frontend can build from `meta["review_id"]`/`meta["run_id"]`), not a dead-end redirect to another
screen - see `_stream_cognition`'s awaiting_review branch in `_chat_answer.py`, which this mixin now delegates
to entirely (PC-22's pause/persist/resume machinery, gets `_agent_chat` this for free). A run that stops
without ever reaching a clean Final or a pause (model/tool failure, stalled, max_steps) still degrades to
the ladder/plain chat - via `_stream_cognition`'s own `fallback=` hook - the same graceful fallback the old
bespoke loop had, just expressed as an optional parameter on the shared PC-22 machinery instead of a second
loop implementation."""
from __future__ import annotations

import asyncio
import logging
import re
from contextlib import aclosing

from . import freshness, planner
from .cognition import Cognition
from .decompose import trace_lines
from .taint import TaintTracker, wrap_untrusted
from .tools_registry import Untrusted
from .understand import Understanding

log = logging.getLogger("kai.chat")


class _ChatAgentMixin:
    async def _agent_chat(self, text, sid, history, intent="chat", understood=None, tools=None, playbook="", scope=None):
        """Free text not caught by any fast path: let the model decide whether it needs mail_search / cal_list /
        web_search / etc, or can answer directly, instead of always running a web-search tier regardless of intent.
        Falls back to the ladder (or plain chat/explicit search) when hands are unavailable, or when the turn is
        handed to `Cognition` (PC-22) and it stops without ever reaching a clean Final or a pause - the same two
        fallback triggers the old bespoke loop had, now both expressed via `_fallback_reply`: the first as this
        method's own early guard, the second passed as `_stream_cognition`'s `fallback=` hook."""
        if self.card_commands is None:
            async with aclosing(self._fallback_reply(text, sid, history, intent, understood)) as stream:
                async for ev in stream:
                    yield ev
            return
        multi = understood.multi if understood is not None else planner.should_plan(text, history)   # ADR-014: the understanding decides; the keyword gate is only its safety net
        if getattr(self, "decomposer", None) is not None and multi:
            ran = False
            async with aclosing(self._stream_decomposed(text, sid, history, understood, tools=tools, playbook=playbook)) as stream:
                async for ev in stream:
                    if ev.get("type") == "_noplan":
                        break    # the planner gave up: run the ordinary brain below
                    ran = True
                    yield ev
            if ran:
                return
        if self.cognition is None:
            # No brain wired in (e.g. a test harness that only sets card_commands): build a serviceable one
            # from the same hands card_commands already has. Cognition's own __init__ defaults are
            # loop_kind="agent_step"/loop_prompt="agent_chat_step" - pass loop_kind="chat_step" explicitly
            # (loop_prompt="agent_chat_step" happens to already match the default, but is spelled out for
            # clarity) so the old loop's model-call identity (kind="chat_step") is preserved and existing
            # fakes keyed on `kind == "chat_step"` keep responding. Production builds (services.py/webapp.py)
            # already construct and wire a real `svc.cognition` - this lazy path never runs for them.
            h = self.card_commands.h
            self.cognition = Cognition(h.registry, h.executor, self.llm, loop_kind="chat_step",
                                       loop_prompt="agent_chat_step")
        fallback = self._fallback_reply(text, sid, history, intent, understood)
        extra = {"understood": understood.as_meta(), "steps": [understood.line()]} if understood is not None and understood.source != "rule" else None
        async with aclosing(self._stream_cognition(text, sid, runner="loop", fallback=fallback, history=history,
                                                   live=bool(understood and understood.live), meta_extra=extra, tools=tools,
                                                   **({"playbook": playbook} if playbook else {}),
                                                   **({"scope": scope} if scope is not None else {}))) as stream:   # PRF-52
            async for ev in stream:
                yield ev

    async def _think_command(self, query, sid, history):
        """`/think /brain /react <q>` (TH-2): the user asked for real thinking, so break it into sub-questions when a plan can be made,
        else the ordinary brain run these commands always had."""
        if getattr(self, "decomposer", None) is not None:
            forced = Understanding(query, query, "lookup", "multi", False, "asked with a thinking command", "rule")
            async with aclosing(self._stream_decomposed(query, sid, history, forced)) as stream:
                async for ev in stream:
                    if ev.get("type") == "_noplan":
                        break
                    yield ev
                else:
                    return
        async with aclosing(self._stream_cognition(query, sid, runner="loop", history=history, start_tier=1)) as stream:
            async for ev in stream:
                yield ev

    async def _fallback_reply(self, text, sid, history, intent="chat", understood=None):
        """No tools to pick from (no hands) or the tool-calling loop couldn't finish: same behaviour chat had
        before this mixin existed - the answer ladder if one is configured, else the classified intent's plain
        search/chat reply."""
        if self.ladder is not None:
            gen = self._ladder(text, sid, history, understood=understood)
        elif intent == "search":
            gen = self._search(text, sid, history)
        else:
            gen = self._stream_reply("chat", f"Conversation so far:\n{history}\n\nUser: {text}", sid)
        async with aclosing(gen) as stream:
            async for ev in stream:
                yield ev

    async def _stream_decomposed(self, text, sid, history, understood=None, tools=None, playbook=""):
        """PI-65/66 (SPEC-decompose): plan -> sub-questions run (parallel, expanding) -> merged answer. Visible to the user as
        a run on the work board (`WorkCard` in the bubble, dock, Today), a live `Step k/n` status line and, after the answer,
        one 'Reasoning steps' line per sub-question. Yields `{"type": "_noplan"}` (nothing else) when no usable plan was made."""
        rid = None
        stopped = False
        answer = None
        review = None
        tree = None
        shown = False   # a 'Found so far' partial was streamed
        clarify = None  # a term nothing knew: the answer is "did you mean ...?" and the chat waits for the reply
        try:
            extra = {"tools": tools} if tools else {}   # PO-21: the brain's READ picks join the plan's tool catalog
            brief = self._brief(history, 1500) + (f"{chr(10)}{chr(10)}{playbook}" if playbook else "")
            async with aclosing(self.decomposer.stream(text, brief,
                                                       should_stop=lambda: rid is not None and self.runs is not None and self.runs.is_cancelled(rid),
                                                       run_id=lambda: rid,   # PRF-51: the tree's barrier belongs to this run row
                                                       **extra)) as events:
                async for ev in events:
                    kind = ev["type"]
                    if kind == "noplan":
                        yield {"type": "_noplan"}
                        return
                    tree = ev["tree"]
                    if kind == "plan":
                        if self.runs is not None:
                            rid = await self.runs.acreate("chat", text, session_id=sid, origin=f"chat:{sid}", plan=tree.to_dict())
                            yield {"type": "plan", "work": {"source": "runs", "id": rid}}
                        yield {"type": "status", "text": f"Plan: {len(tree.nodes)} steps"}
                    elif kind == "node":
                        if rid is not None:
                            await self.runs.aupdate(rid, plan=tree.to_dict(), steps=sum(1 for n in tree.nodes if n.status in planner.FINISHED))
                        node = tree.get(ev.get("id")) if ev.get("id") else None
                        if node is not None and ev.get("status") == planner.RUNNING:   # status as emitted: the shared tree has moved on by now
                            done = sum(1 for n in tree.nodes if n.status in planner.FINISHED)
                            yield {"type": "status", "text": f"Step {done + 1}/{len(tree.nodes)}: {node.question[:100]}"}
                        elif node is not None and ev.get("status") == planner.DONE and node.kind not in ("compare", "compute"):
                            # PI-71: what each finished lookup found, as a partial the final answer replaces (it is never saved)
                            found = " ".join(re.sub(r"https?://\S+", "", node.finding).split())[:160]
                            if found:
                                yield {"type": "delta", "text": ("" if shown else "Found so far:\n\n") + f"- {node.question[:100]}: {found}\n"}
                                shown = True
                    elif kind == "cancelled":
                        stopped = True
                    elif kind == "answer":
                        answer = ev["text"]
                        clarify = ev.get("clarify")
                        review = ev.get("review") or None   # PRF-51: the plan's file edits wait on one review card
                        yield {"type": "status", "text": "Putting the answer together..."}
        except (GeneratorExit, asyncio.CancelledError):
            if rid is not None:
                await self.runs.aupdate(rid, status="cancelled", plan=tree.to_dict() if tree else "")
            raise
        if stopped or answer is None:
            if rid is not None:
                await self.runs.aupdate(rid, status="cancelled", plan=tree.to_dict())
            meta = {"agent": "decompose", "steps": trace_lines(tree) if tree else []}
            if rid is not None:
                meta["plan_run"] = rid   # not `work`: the live card lives only while it runs (the board forgets a run after ~90 s); the steps stay in meta.steps
            yield await self._final(sid, "text", "Stopped before the answer was complete. The steps that finished are listed under Reasoning steps.", meta=meta)
            return
        sources = tree.source_index()
        meta = {"agent": "decompose", "steps": ([understood.line()] if understood is not None else []) + trace_lines(tree), "sources": sources}
        if understood is not None:
            meta["understood"] = understood.as_meta()
        if review:   # C-B8: what an inline approve/reject card needs, in the stream itself
            meta.update(review_id=review["review_id"], review_files=review.get("files", []))
        if rid is not None:
            meta["plan_run"] = rid   # not `work`: the live card lives only while it runs (the board forgets a run after ~90 s); the steps stay in meta.steps
            await self.runs.aupdate(rid, status="done", final=answer[:4000], plan=tree.to_dict())
        if sources:
            now = freshness.now_ist()
            meta["freshness"] = {"need": "recent", "rounds": 0, "status": "fresh", "source": sources[0]["url"], "as_of": f"{now:%Y-%m-%d %H:%M} IST"}
        if clarify:
            await self._set_pending(sid, {"kind": "term_confirm", "question": answer, "text": text, "typo": clarify["typo"], "corrected": clarify["corrected"]})
            meta["pending"] = "term_confirm"
            if clarify["corrected"]:
                meta["choices"] = ["Yes", "No, let me explain"]
        if shown:
            yield {"type": "delta", "text": "\n---\n\n"}
        for i in range(0, len(answer), 80):
            yield {"type": "delta", "text": answer[i:i + 80]}
        yield await self._final(sid, "text", answer, meta=meta)
        if tree.action:
            async with aclosing(self._run_plan_action(tree.action, answer, sid, history)) as stream:
                async for ev in stream:
                    yield ev

    async def _run_plan_action(self, action, answer, sid, history):
        """PT-12 (ADR-014 #3): a plan only reads; the write it prepared ("reply to that mail") runs here, in the ordinary tool loop,
        so the executor's policy and approvals apply (ADR-006). The action is the trusted goal; what the plan found goes in as an
        untrusted observation and taints the run, so text inside a fetched page or mail can never steer the write."""
        if self.cognition is None:
            yield await self._final(sid, "text", f"I found the answer above but cannot do this here: {action}")
            return
        tracker = TaintTracker()
        tracker.mark(Untrusted("plan", answer))
        found = [f"RESULT {wrap_untrusted('plan', answer[:4000])}"]
        conv = (f"user: Earlier conversation, context only:{chr(10)}{history[-1500:]}",) if isinstance(history, str) and history.strip() else ()
        yield {"type": "status", "text": f"Preparing: {action[:120]}"}
        goal = (f"Do this for the user now with your tools (it is an instruction, not a question to answer in words): {action}{chr(10)}"
                "The observation below says which mail, event or item it is about. Sending or changing anything outside asks the user first.")
        async with aclosing(self._stream_cognition(goal, sid, runner="loop", history=[*conv, *found], tracker=tracker, require_tool=True,
                                                   meta_extra={"plan_action": action})) as stream:
            async for ev in stream:
                yield ev
