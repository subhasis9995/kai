"""Egress guard (A-BR2): the browser may only reach public http(s) hosts on ports 80/443.

Chromium is started with `--proxy-server` pointing at `EgressProxy`, which validates every destination,
resolves it once, checks every returned address, and connects to that exact IP (no second DNS lookup,
so DNS rebinding cannot swing a socket onto a private address). Hosts the user explicitly granted
(e.g. `localhost` for their own dev server) are allowed, with any port."""
import asyncio
import ipaddress
import logging
import socket
from urllib.parse import urlparse

from .. import aio
from ..errors import BlockedUrl

log = logging.getLogger("kai.browser.egress")
PUBLIC_PORTS = {80, 443}


def is_public_ip(ip) -> bool:
    ip = ipaddress.ip_address(ip) if not hasattr(ip, "is_private") else ip
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast
                or ip.is_unspecified or (ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10")))


class Guard:
    """Pure policy + resolution. `allow_hosts` = user-granted hosts (any port)."""

    def __init__(self, allow_hosts=(), resolver=None, extra=None):
        self.allow_hosts = {h.lower() for h in allow_hosts}
        self.resolver = resolver or self._resolve
        self.extra = extra  # optional callable(host)->bool: dynamic user grants (Settings > Permissions)

    @staticmethod
    def _resolve(host: str) -> list[str]:
        return sorted({i[4][0] for i in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)})

    def granted(self, host: str) -> bool:
        h = host.lower()
        if any(h == g or h.endswith("." + g) for g in self.allow_hosts):
            return True
        try:
            return bool(self.extra and self.extra(h))
        except Exception:  # noqa: BLE001 - a broken grant lookup must fail closed
            return False

    def resolve_target(self, host: str, port: int) -> str:
        """Return the IP to connect to, or raise BlockedUrl."""
        if not host:
            raise BlockedUrl("missing host")
        granted = self.granted(host)
        if not granted and port not in PUBLIC_PORTS:
            raise BlockedUrl(f"port {port} is not allowed", "Only web ports 80/443 are open unless you grant the site")
        try:
            ips = [str(ipaddress.ip_address(host))]
        except ValueError:
            try:
                ips = self.resolver(host)
            except OSError as e:
                raise BlockedUrl(f"cannot resolve {host}", "DNS lookup failed") from e
        if not ips:
            raise BlockedUrl(f"cannot resolve {host}")
        if not granted and not all(is_public_ip(i) for i in ips):
            raise BlockedUrl(f"{host} resolves to a private or reserved address",
                             "Grant this site in Settings > Permissions if it is yours")
        return ips[0]

    async def aresolve_target(self, host: str, port: int) -> str:
        """Async `resolve_target`: DNS lookups (blocking getaddrinfo or an injected sync resolver) run off the loop.
        Same policy, same single resolution, same pinned IP."""
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return await aio.run_blocking(self.resolve_target, host, port)
        return self.resolve_target(host, port)   # literal IP: pure policy, no I/O

    async def acheck_url(self, url: str) -> str:
        p = urlparse(url)
        if p.scheme not in ("http", "https"):
            raise BlockedUrl(f"scheme {p.scheme or '?'} is not allowed")
        port = p.port or (443 if p.scheme == "https" else 80)
        await self.aresolve_target(p.hostname or "", port)
        return url

    def check_url(self, url: str) -> str:
        p = urlparse(url)
        if p.scheme not in ("http", "https"):
            raise BlockedUrl(f"scheme {p.scheme or '?'} is not allowed")
        port = p.port or (443 if p.scheme == "https" else 80)
        self.resolve_target(p.hostname or "", port)
        return url




class EgressProxy:
    """Tiny asyncio HTTP/HTTPS(CONNECT) proxy bound to 127.0.0.1 that enforces `Guard`.

    `await start()` binds and serves on the running loop; `await stop()` closes the listener and cancels every open
    tunnel (no connection or task outlives it)."""

    def __init__(self, guard: Guard, host="127.0.0.1", port=0):
        self.guard = guard
        self._host, self.port = host, port
        self.blocked: list[str] = []
        self._server: asyncio.Server | None = None
        self._conns: set[asyncio.Task] = set()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @aio.dual
    async def start(self):
        self._server = await asyncio.start_server(self._on_client, self._host, self.port, backlog=64, reuse_address=True)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    @aio.dual
    async def stop(self):
        srv, self._server = self._server, None
        if srv is not None:
            srv.close()
        tasks = [t for t in self._conns if not t.done()]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=5)
        if srv is not None:
            try:
                await asyncio.wait_for(srv.wait_closed(), 5)
            except TimeoutError:  # pragma: no cover - a peer kept a socket half-open
                log.warning("egress proxy listener did not close in time")

    async def _on_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        task = asyncio.current_task()
        self._conns.add(task)
        try:
            await self._handle(reader, writer)
        except asyncio.CancelledError:
            raise
        except (TimeoutError, OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            log.debug("egress connection dropped", exc_info=True)   # peer went away / malformed request
        finally:
            self._conns.discard(task)
            await _close(writer)

    async def _deny(self, writer, why: str, host: str):
        self.blocked.append(host)
        log.warning("egress blocked %s: %s", host, why)
        body = f"Blocked by Kai egress policy: {why}".encode()
        try:
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Type: text/plain\r\nConnection: close\r\nContent-Length: "
                         + str(len(body)).encode() + b"\r\n\r\n" + body)
            await writer.drain()
        except OSError:
            log.debug("deny response not delivered", exc_info=True)

    @staticmethod
    async def _read_head(reader: asyncio.StreamReader) -> bytes:
        buf = b""
        async with asyncio.timeout(20):
            while b"\r\n\r\n" not in buf and len(buf) < 65536:
                chunk = await reader.read(4096)
                if not chunk:
                    return b""
                buf += chunk
        return buf

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        buf = await self._read_head(reader)
        if not buf:
            return
        head, _, rest = buf.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        method, target, ver = lines[0].split(" ", 2)
        if method.upper() == "CONNECT":
            host, _, port = target.rpartition(":")
            host, port = host.strip("[]"), int(port or 443)
            try:
                ip = await self.guard.aresolve_target(host, port)
            except BlockedUrl as e:
                return await self._deny(writer, e.message, host)
            async with asyncio.timeout(15):
                ur, uw = await asyncio.open_connection(ip, port)
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            await self._pipe(reader, writer, ur, uw, rest)
        else:
            u = urlparse(target)
            host, port = u.hostname or "", u.port or 80
            try:
                ip = await self.guard.aresolve_target(host, port)
            except BlockedUrl as e:
                return await self._deny(writer, e.message, host)
            async with asyncio.timeout(15):
                ur, uw = await asyncio.open_connection(ip, port)
            path = (u.path or "/") + (f"?{u.query}" if u.query else "")
            hdrs = [ln for ln in lines[1:] if not ln.lower().startswith(("proxy-connection", "proxy-authorization"))]
            uw.write(f"{method} {path} {ver}\r\n".encode() + "\r\n".join(hdrs).encode("latin-1") + b"\r\n\r\n" + rest)
            await uw.drain()
            await self._pipe(reader, writer, ur, uw, b"")

    @staticmethod
    async def _pipe(cr, cw, ur, uw, first: bytes):
        """Copy both directions until either side closes or 60s pass without data; always closes the upstream."""
        async def pump(r, w):
            while True:
                data = await asyncio.wait_for(r.read(65536), 60)
                if not data:
                    return
                w.write(data)
                await w.drain()
        try:
            if first:
                uw.write(first)
                await uw.drain()
            tasks = [asyncio.ensure_future(pump(cr, uw)), asyncio.ensure_future(pump(ur, cw))]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        except OSError:
            log.debug("tunnel ended with a socket error", exc_info=True)
        finally:
            await _close(uw)


async def _close(w: asyncio.StreamWriter) -> None:
    try:
        w.close()
        await asyncio.wait_for(w.wait_closed(), 2)
    except (OSError, TimeoutError):
        log.debug("close failed", exc_info=True)
