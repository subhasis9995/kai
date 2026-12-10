"""Detached chat turns (P0): a turn runs as its own asyncio task, not as the HTTP response generator, so navigating away or
dropping the connection does not stop it. Events are buffered; the HTTP stream only *tails* the buffer and can be re-attached.
`stop` cancels the task (the engine then saves the partial reply, see `ChatEngine._stream`)."""
from __future__ import annotations

import asyncio
import logging

from .xcall import aiter_any

log = logging.getLogger("kai.turn_runner")


class Turn:
    def __init__(self, sid: str, client_id: str | None):
        self.sid, self.client_id = sid, client_id
        self.events: list[dict] = []
        self.done = False
        self.ok = False
        self.failed = False   # the engine answered with an error message: not a reply to announce
        self.task: asyncio.Task | None = None
        self._wake = asyncio.Condition()

    async def push(self, ev: dict | None):
        async with self._wake:
            if ev is not None:
                self.events.append(ev)
            else:
                self.done = True
            self._wake.notify_all()

    async def tail(self, start: int = 0):
        """Yield buffered events from `start`, then live ones, until the turn ends. Safe to abandon at any point."""
        i = start
        while True:
            async with self._wake:
                await self._wake.wait_for(lambda i=i: i < len(self.events) or self.done)
                batch, finished = self.events[i:], self.done
            for ev in batch:
                yield ev
            i += len(batch)
            if finished and i >= len(self.events):
                return


class TurnRunner:
    def __init__(self, chat, bus=None, title_of=None):
        self.chat, self.bus, self.title_of = chat, bus, title_of
        self._turns: dict[str, Turn] = {}

    def get(self, sid: str) -> Turn | None:
        t = self._turns.get(sid)
        return t if t and not t.done else None

    def running(self, sid: str) -> bool:
        return self.get(sid) is not None

    def start(self, sid: str, text: str, client_id: str | None = None) -> Turn:
        cur = self.get(sid)
        if cur is not None:
            return cur
        turn = Turn(sid, client_id)
        self._turns[sid] = turn
        turn.task = asyncio.create_task(self._run(turn, text), name=f"chat-turn-{sid}")
        return turn

    async def _mark(self, sid: str, running: bool):
        try:
            await self.chat.st.a.mark_turn(sid, running)
        except Exception:  # noqa: BLE001 - the marker only serves restart recovery; never fail a turn over it
            log.debug("turn marker failed", exc_info=True)

    async def recover(self) -> list[str]:
        """Boot-time (PI-31, ADR-010 D4): a turn left marked by a previous process was cut off. It is not resumed; the chat gets
        an 'interrupted' message, the unread flag, and the marker is cleared. Returns the session ids closed."""
        done = []
        for s in await self.chat.st.a.interrupted_turns():
            sid = s["id"]
            if self.running(sid):
                continue
            await self.chat.st.a.add_chat(sid, "assistant", "text",
                                          "My last reply was interrupted because the app restarted. Send the message again and I will redo it.",
                                          meta={"interrupted": True})
            await self.chat.st.a.set_session_unread(sid, True)
            await self.chat.st.a.mark_turn(sid, False)
            done.append(sid)
        return done

    async def _run(self, turn: Turn, text: str):
        await self._mark(turn.sid, True)
        try:
            async with _closing(aiter_any(self.chat.stream(text, turn.sid, turn.client_id))) as events:
                async for ev in events:
                    if ev.get("type") == "final" and (ev["message"].get("meta") or {}).get("error"):
                        turn.failed = True
                    await turn.push(ev)
            turn.ok = True
        except asyncio.CancelledError:
            log.info("chat turn %s cancelled", turn.sid)
        except Exception:  # noqa: BLE001 - the engine reports failures in-chat; this is a last resort
            log.exception("chat turn %s crashed", turn.sid)
        finally:
            await asyncio.shield(self._mark(turn.sid, False))
            await turn.push(None)
            if self._turns.get(turn.sid) is turn:
                self._turns.pop(turn.sid, None)
            if turn.ok and not turn.failed:
                await self._finished(turn)

    async def _finished(self, turn: Turn):
        try:
            await self.chat.st.a.set_session_unread(turn.sid, True)
        except Exception:  # noqa: BLE001
            log.debug("unread flag failed", exc_info=True)
        if self.bus is None:
            return
        try:
            title = (await self.title_of(turn.sid)) if self.title_of else "chat"
            self.bus.publish("notification", {"title": "Chat reply ready", "body": f"Finished replying in {title}", "kind": "info"})
            self.bus.publish("chat_turn_done", {"session_id": turn.sid})
        except Exception:  # noqa: BLE001
            log.debug("turn notification failed", exc_info=True)

    def stop(self, sid: str) -> bool:
        t = self.get(sid)
        if t is None or t.task is None:
            return False
        t.task.cancel()
        return True


class _closing:
    """`contextlib.aclosing` that also tolerates the generator being cancelled mid-close."""

    def __init__(self, agen):
        self.agen = agen

    async def __aenter__(self):
        return self.agen

    async def __aexit__(self, *exc):
        try:
            await self.agen.aclose()
        except Exception:  # noqa: BLE001
            log.debug("closing the engine stream failed", exc_info=True)
        return False
