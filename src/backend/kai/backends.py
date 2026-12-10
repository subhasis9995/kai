"""Pluggable AgentBackend interface and implementations (A-EXT1).

Supports:
- LadderAdkBackend (default built-in)
- ClaudeCliBackend (Claude CLI agent invocation)
- AgUiBackend (external AG-UI compatible HTTP/SSE stream adapter in both directions)
"""
from __future__ import annotations

import abc
import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import aclosing, suppress
from dataclasses import dataclass, field
from typing import Any

import httpx

from . import aio, net
from .errors import NotFound, Validation
from .xcall import aiter_any, xcall

log = logging.getLogger("kai.backends")


@dataclass
class AgentInput:
    text: str
    session_id: str
    history: list[dict] = field(default_factory=list)
    system_prompt: str = ""
    tools: list[dict] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


class AgentBackend(abc.ABC):
    """Abstract interface for pluggable conversation backends."""

    id: str = "base"
    name: str = "Base Backend"
    description: str = ""

    @abc.abstractmethod
    def run(self, input: AgentInput) -> AsyncIterator[dict[str, Any]]:
        """Run backend on input and yield streaming events (async generator; `aclose()` releases child/stream)."""


class LadderAdkBackend(AgentBackend):
    """Default built-in backend combining Dual-Stream Ladder with ADK CognitiveAgent."""

    id = "ladder+adk"
    name = "Ladder + ADK"
    description = "Default built-in hybrid: fast local ladder with cognitive agent tool reasoning"

    def __init__(self, ladder=None, cognitive_agent=None, llm=None):
        self.ladder = ladder
        self.cognitive_agent = cognitive_agent
        self.llm = llm

    async def run(self, input: AgentInput) -> AsyncIterator[dict[str, Any]]:
        text = input.text.strip()
        yield {"type": "state", "status": "thinking"}

        # If cognitive agent is present and input indicates complex tool usage
        if self.cognitive_agent is not None and (
            text.startswith("/think") or text.startswith("/brain") or len(input.tools) > 5
        ):
            try:
                async with aclosing(aiter_any(self.cognitive_agent.stream(text))) as events:
                    async for event in events:
                        yield event
                return
            except Exception as ex:  # noqa: BLE001 - documented fallback to the ladder
                log.warning("Cognitive agent stream failed, falling back to ladder: %s", ex)

        # Fallback / primary: ladder answering
        if self.ladder is not None:
            try:
                async with aclosing(aiter_any(self.ladder.answer_stream(text))) as chunks:
                    async for chunk in chunks:
                        if isinstance(chunk, dict):
                            yield chunk
                        else:
                            yield {"type": "text", "delta": str(chunk)}
                yield {"type": "state", "status": "idle"}
                return
            except Exception as ex:  # noqa: BLE001 - documented fallback to the basic LLM
                log.warning("Ladder answer failed: %s", ex)

        # Basic LLM fallback
        if self.llm is not None:
            resp = await xcall(self.llm.ask, "chat", text)
            yield {"type": "text", "delta": resp.text if hasattr(resp, "text") else str(resp)}
        else:
            yield {"type": "text", "delta": f"Echo: {text}"}
        yield {"type": "state", "status": "idle"}


class ClaudeCliBackend(AgentBackend):
    """Invokes Claude Code CLI (`claude -p`) as an external reasoning agent."""

    id = "claude-cli-agent"
    name = "Claude CLI Agent"
    description = "External agent powered by local Claude CLI"

    def __init__(self, command: list[str] | None = None, timeout: float = 60.0):
        self.command = command or ["claude", "-p"]
        self.timeout = timeout

    async def run(self, input: AgentInput) -> AsyncIterator[dict[str, Any]]:
        """Stream the CLI's stdout line by line. Total runtime is capped by `timeout`; on timeout, error, or the consumer
        closing the stream the child is killed and reaped, and the stderr drain task is cancelled."""
        yield {"type": "state", "status": "thinking"}
        prompt = input.text
        if input.history:
            recent = "\n".join(f"{m.get('role')}: {m.get('content')}" for m in input.history[-4:])
            prompt = f"Context:\n{recent}\n\nUser: {prompt}"

        cmd = list(self.command)
        sup = aio.TaskSupervisor("claude-cli")
        proc: asyncio.subprocess.Process | None = None
        err_ev: dict[str, Any] | None = None
        stderr_buf: list[bytes] = []
        clock = asyncio.get_running_loop().time

        async def drain(p: asyncio.subprocess.Process) -> None:
            assert p.stderr is not None
            while chunk := await p.stderr.read(4096):
                if sum(map(len, stderr_buf)) < 16384:
                    stderr_buf.append(chunk)

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            if proc.stdin:
                try:
                    proc.stdin.write(prompt.encode("utf-8"))
                    await proc.stdin.drain()
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    with suppress(Exception):
                        proc.stdin.close()
            drainer = sup.spawn(drain(proc), name="claude-cli-stderr")
            assert proc.stdout is not None
            deadline = clock() + self.timeout
            while True:
                left = deadline - clock()
                if left <= 0:
                    raise TimeoutError
                line = await asyncio.wait_for(proc.stdout.readline(), left)
                if not line:
                    break
                yield {"type": "text", "delta": line.decode("utf-8", "replace")}
            await asyncio.wait_for(proc.wait(), max(0.1, deadline - clock()))
            if proc.returncode != 0:
                await asyncio.wait_for(asyncio.shield(drainer), 2.0)  # stderr is complete once the child has exited
                err = b"".join(stderr_buf).decode("utf-8", "replace")
                err_ev = {"type": "error", "error": f"Claude CLI exited with {proc.returncode}: {err}"}
        except FileNotFoundError:
            err_ev = {"type": "error", "error": "Claude CLI executable ('claude') not found in PATH. Please install Claude Code."}
        except TimeoutError:
            err_ev = {"type": "error", "error": f"Claude CLI timed out after {self.timeout}s"}
        except Exception as ex:  # noqa: BLE001 - reported to the caller as an error event
            err_ev = {"type": "error", "error": f"Failed running Claude CLI: {ex}"}
        finally:
            await asyncio.shield(self._cleanup(proc, sup))
        if err_ev:
            yield err_ev
        yield {"type": "state", "status": "idle"}

    @staticmethod
    async def _cleanup(proc: asyncio.subprocess.Process | None, sup: aio.TaskSupervisor) -> None:
        try:
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await asyncio.wait_for(proc.wait(), 5.0)
        finally:
            await sup.cancel_all(2.0)


class AgUiBackend(AgentBackend):
    """Adapter for external AG-UI (Agent UI) compatible endpoints.

    Bridges AG-UI JSON/SSE events to Kai stream events in both directions.
    """

    id = "ag-ui-adapter"
    name = "AG-UI Adapter"
    description = "External AG-UI endpoint bridge (HTTP/SSE stream)"

    def __init__(self, url: str, headers: dict[str, str] | None = None, http_client: httpx.AsyncClient | None = None):
        self.url = url
        self.headers = headers or {}
        self._http = http_client

    @staticmethod
    def ag_ui_to_kai(event: dict[str, Any]) -> dict[str, Any]:
        """Convert an incoming AG-UI event into Kai stream format."""
        ev_type = event.get("type") or event.get("event")
        if ev_type in ("TextMessage", "text", "Text"):
            delta = event.get("content") or event.get("delta") or event.get("text", "")
            return {"type": "text", "delta": delta}
        elif ev_type in ("ActionExecution", "tool_call", "ToolCall"):
            return {
                "type": "tool_start",
                "tool": event.get("actionName") or event.get("tool") or event.get("name", ""),
                "args": event.get("arguments") or event.get("args", {}),
            }
        elif ev_type in ("ActionResponse", "tool_result", "ToolResult"):
            return {
                "type": "tool_result",
                "tool": event.get("actionName") or event.get("tool", ""),
                "result": str(event.get("result", "")),
            }
        elif ev_type in ("StateUpdate", "state", "State"):
            return {
                "type": "state",
                "status": event.get("status") or event.get("state", "thinking"),
            }
        elif ev_type in ("RunFinished", "done", "Done"):
            return {"type": "final", "content": event.get("content", "")}
        elif ev_type in ("Error", "error"):
            return {"type": "error", "error": event.get("message") or event.get("error", "Unknown error")}
        return event

    @staticmethod
    def kai_to_ag_ui(event: dict[str, Any]) -> dict[str, Any]:
        """Convert a Kai stream event into AG-UI format."""
        ev_type = event.get("type")
        if ev_type == "text":
            return {"type": "TextMessage", "content": event.get("delta", "")}
        elif ev_type == "tool_start":
            return {
                "type": "ActionExecution",
                "actionName": event.get("tool", ""),
                "arguments": event.get("args", {}),
            }
        elif ev_type == "tool_result":
            return {
                "type": "ActionResponse",
                "actionName": event.get("tool", ""),
                "result": event.get("result", ""),
            }
        elif ev_type == "state":
            return {"type": "StateUpdate", "status": event.get("status", "")}
        elif ev_type == "final":
            msg = event.get("message", {})
            content = msg.get("content") if isinstance(msg, dict) else str(msg)
            return {"type": "RunFinished", "content": content}
        elif ev_type == "error":
            return {"type": "Error", "message": event.get("error", "")}
        return event

    async def run(self, input: AgentInput) -> AsyncIterator[dict[str, Any]]:
        """Stream events from the AG-UI endpoint (30s per network operation). The response is closed when the consumer stops."""
        client = self._http or net.client()
        payload = {
            "messages": [
                *input.history,
                {"role": "user", "content": input.text},
            ],
            "tools": input.tools,
            "session_id": input.session_id,
        }
        try:
            async with client.stream("POST", self.url, json=payload, headers=self.headers or None, timeout=30.0) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    if line.startswith("data: "):
                        line = line[6:]
                    try:
                        raw = json.loads(line)
                    except json.JSONDecodeError:
                        yield {"type": "text", "delta": line}
                        continue
                    yield self.ag_ui_to_kai(raw)
        except httpx.HTTPError as ex:
            log.error("AG-UI backend request failed: %s", ex)
            yield {"type": "error", "error": f"AG-UI adapter error: {ex}"}


class BackendRegistry:
    """Registry of available AgentBackend plugins."""

    def __init__(self, store=None):
        self.store = store
        self._backends: dict[str, AgentBackend] = {}

    def register(self, backend: AgentBackend) -> None:
        self._backends[backend.id] = backend

    def get(self, backend_id: str) -> AgentBackend:
        b = self._backends.get(backend_id)
        if not b:
            raise NotFound(f"AgentBackend '{backend_id}' not found")
        return b

    def list(self) -> list[dict[str, Any]]:
        active = self.get_active_id()
        return [
            {
                "id": b.id,
                "name": b.name,
                "description": b.description,
                "active": b.id == active,
            }
            for b in self._backends.values()
        ]

    def get_active_id(self) -> str:
        if self.store is not None:
            return self.store.get_setting("agent.backend", "ladder+adk")
        return "ladder+adk"

    def set_active_id(self, backend_id: str) -> None:
        if backend_id not in self._backends:
            raise Validation(f"Unknown backend '{backend_id}'")
        if self.store is not None:
            self.store.set_setting("agent.backend", backend_id)

    def get_active(self) -> AgentBackend:
        active_id = self.get_active_id()
        return self._backends.get(active_id) or self._backends.get("ladder+adk")
