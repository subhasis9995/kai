import asyncio

import pytest

from kai.browser.egress import EgressProxy, Guard, is_public_ip
from kai.errors import BlockedUrl


def test_is_public_ip():
    for ok in ("8.8.8.8", "1.1.1.1", "2606:4700:4700::1111"):
        assert is_public_ip(ok)
    for bad in ("127.0.0.1", "10.0.0.5", "192.168.1.1", "172.16.0.1", "169.254.169.254", "0.0.0.0", "::1",
                "100.64.0.1", "224.0.0.1", "::ffff:127.0.0.1", "fe80::1", "fc00::1"):
        assert not is_public_ip(bad), bad


TABLE = {"example.com": ["93.184.216.34"], "evil.com": ["10.1.2.3"], "mixed.com": ["93.184.216.34", "127.0.0.1"]}


def _table_resolver(h):
    if h not in TABLE:
        raise OSError("nxdomain")
    return TABLE[h]


def guard(**kw):
    return Guard(resolver=kw.pop("resolver", _table_resolver), **kw)


def test_guard_public_ok_private_blocked():
    g = guard()
    assert g.resolve_target("example.com", 443) == "93.184.216.34"
    for host in ("evil.com", "mixed.com", "127.0.0.1", "169.254.169.254", "localhost6"):
        with pytest.raises(BlockedUrl):
            g.resolve_target(host, 443)


def test_guard_ports_and_schemes():
    g = guard()
    with pytest.raises(BlockedUrl):
        g.resolve_target("example.com", 8080)
    with pytest.raises(BlockedUrl):
        g.check_url("file:///etc/passwd")
    with pytest.raises(BlockedUrl):
        g.check_url("ftp://example.com/x")
    assert g.check_url("https://example.com/a")


def test_dns_failure_is_blocked_not_crash():
    def fail(h):
        raise OSError("nxdomain")
    with pytest.raises(BlockedUrl):
        Guard(resolver=fail).resolve_target("nope.invalid", 443)


def test_user_grant_allows_private_and_any_port():
    g = guard(allow_hosts=["127.0.0.1", "dev.local"])
    assert g.resolve_target("127.0.0.1", 8123) == "127.0.0.1"
    g2 = Guard(allow_hosts=["dev.local"], resolver=lambda h: ["192.168.1.9"])
    assert g2.resolve_target("app.dev.local", 3000) == "192.168.1.9"


def test_rebinding_pinned_single_resolution():
    calls = []

    def flip(h):
        calls.append(h)
        return ["93.184.216.34"] if len(calls) == 1 else ["127.0.0.1"]
    g = Guard(resolver=flip)
    ip = g.resolve_target("rebind.com", 443)
    assert ip == "93.184.216.34" and len(calls) == 1  # caller connects to this IP; no 2nd lookup




async def _echo_server():
    async def on_client(reader, writer):
        await reader.read(4096)
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
        await writer.drain()
        writer.close()
    srv = await asyncio.start_server(on_client, "127.0.0.1", 0)
    return srv, srv.sockets[0].getsockname()[1]


async def _via_proxy(proxy_port, target):
    reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
    writer.write(f"GET {target} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
    await writer.drain()
    data = await asyncio.wait_for(reader.read(), 5)
    writer.close()
    return data


async def test_proxy_blocks_private_and_allows_granted():
    srv, port = await _echo_server()
    blocked = await EgressProxy(Guard()).start()
    allowed = await EgressProxy(Guard(allow_hosts=["127.0.0.1"])).start()
    try:
        r = await _via_proxy(blocked.port, f"http://127.0.0.1:{port}/x")
        assert r.startswith(b"HTTP/1.1 403") and b"private" in r or b"port" in r
        assert blocked.blocked == ["127.0.0.1"]
        ok = await _via_proxy(allowed.port, f"http://127.0.0.1:{port}/x")
        assert ok.startswith(b"HTTP/1.1 200") and ok.endswith(b"ok")
    finally:
        await blocked.stop()
        await allowed.stop()
        srv.close()
        await srv.wait_closed()


async def test_proxy_connect_tunnel_to_private_denied():
    p = await EgressProxy(Guard()).start()
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", p.port)
        writer.write(b"CONNECT 10.0.0.1:443 HTTP/1.1\r\nHost: 10.0.0.1:443\r\n\r\n")
        await writer.drain()
        assert (await asyncio.wait_for(reader.read(200), 5)).startswith(b"HTTP/1.1 403")
        writer.close()
    finally:
        await p.stop()


async def test_async_guard_matches_sync_policy():
    g = guard()
    assert await g.aresolve_target("example.com", 443) == "93.184.216.34"
    for host in ("evil.com", "mixed.com", "127.0.0.1", "169.254.169.254"):
        with pytest.raises(BlockedUrl):
            await g.aresolve_target(host, 443)
    with pytest.raises(BlockedUrl):
        await g.acheck_url("file:///etc/passwd")
    assert await g.acheck_url("https://example.com/a")


async def test_rebinding_pinned_single_resolution_async():
    calls = []

    def flip(h):
        calls.append(h)
        return ["93.184.216.34"] if len(calls) == 1 else ["127.0.0.1"]
    assert await Guard(resolver=flip).aresolve_target("rebind.com", 443) == "93.184.216.34" and len(calls) == 1


async def test_proxy_stop_closes_open_tunnels_and_listener():
    """No leak: stop() cancels an idle tunnel and closes the listening socket."""
    hold = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)   # accepts and stays silent
    hport = hold.sockets[0].getsockname()[1]
    p = await EgressProxy(Guard(allow_hosts=["127.0.0.1"])).start()
    reader, writer = await asyncio.open_connection("127.0.0.1", p.port)
    writer.write(f"CONNECT 127.0.0.1:{hport} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
    await writer.drain()
    assert (await asyncio.wait_for(reader.read(64), 5)).startswith(b"HTTP/1.1 200")
    assert p._conns
    await p.stop()
    assert not any(not t.done() for t in p._conns)
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", p.port)
    writer.close()
    hold.close()
