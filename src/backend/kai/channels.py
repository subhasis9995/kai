"""Channel adapters + reply router. Reply always goes back to the origin channel."""
import datetime
import inspect
from pathlib import Path

import httpx

from . import aio, net
from .store import Store

HTTP_TIMEOUT = 30.0


async def http_call(client, method: str, url: str, **kw) -> httpx.Response:
    """One HTTP call with an explicit timeout. `client=None` uses the shared net client. TEMPORARY: a legacy sync
    httpx.Client (built by a not-yet-migrated caller) is driven through a thread hop."""
    kw.setdefault("timeout", HTTP_TIMEOUT)
    if isinstance(client, httpx.Client):
        return await aio.run_blocking(lambda: client.request(method, url, **kw))
    return await (client or net.client()).request(method, url, **kw)


def _append(path: Path, line: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(line)


async def append_line(path: Path, line: str) -> None:
    await aio.run_blocking(_append, path, line)


def _stamp():
    return datetime.datetime.now().isoformat(timespec="seconds")


class Router:
    def __init__(self, senders: dict, fallback_log: Path = Path("data/unrouted.log")):
        self.senders, self.fallback_log = senders, Path(fallback_log)

    @aio.dual
    async def send(self, channel, sender, text):
        """Reply to the origin channel. Sender callables may be sync or async; an unknown channel is logged, not lost."""
        fn = self.senders.get(channel)
        if fn is None:
            await append_line(self.fallback_log, f"{_stamp()} no adapter for {channel} -> {sender}: {text[:200]}\n")
            return
        r = fn(sender, text)
        if inspect.isawaitable(r):
            await r


class CliAdapter:
    def __init__(self, store: Store, sender="me", outbox=Path("data/cli_outbox.log")):
        self.st, self.sender, self.outbox = store, sender, Path(outbox)

    def submit(self, message: str) -> int:
        return self.st.create_task("cli", self.sender, message)

    async def send(self, sender, text):
        await append_line(self.outbox, f"{_stamp()} [{sender}] {text}\n")


class TelegramAdapter:
    LIMIT = 4096

    def __init__(self, token, client: httpx.AsyncClient | None, allowed: set, dropped_log: Path):
        self.base = f"https://api.telegram.org/bot{token}"
        self.client, self.allowed, self.dropped_log = client, {str(a) for a in allowed}, Path(dropped_log)
        self.offset = 0

    @aio.dual
    async def poll(self, store: Store) -> int:
        """One getUpdates round; returns how many tasks were created. Cancellation propagates."""
        r = await http_call(self.client, "GET", f"{self.base}/getUpdates", params={"offset": self.offset, "timeout": 0})
        made = 0
        for u in r.json().get("result", []):
            self.offset = max(self.offset, u["update_id"] + 1)
            m = u.get("message") or {}
            text, uid = m.get("text"), str((m.get("from") or {}).get("id", ""))
            if not text:
                continue
            if uid not in self.allowed:
                await append_line(self.dropped_log, f"{_stamp()} dropped telegram:{uid}\n")
                continue
            await store.a.create_task("telegram", uid, text)
            made += 1
        return made

    @aio.dual
    async def send(self, chat_id, text):
        for i in range(0, max(len(text), 1), self.LIMIT):
            await http_call(self.client, "POST", f"{self.base}/sendMessage",
                            json={"chat_id": str(chat_id), "text": text[i:i + self.LIMIT]})
