import asyncio

import httpx
import pytest
import pytest_asyncio

from kai.browser.fixtures import FixtureSite

pytestmark = pytest.mark.asyncio(loop_scope="module")


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def site():
    s = await FixtureSite().start()
    yield s
    await s.stop()


async def test_stop_closes_listener_and_connections():
    s = await FixtureSite().start()
    r, w = await asyncio.open_connection("127.0.0.1", s.port)   # idle client: handler is waiting for a request
    await asyncio.sleep(0.05)
    await s.stop()
    assert not any(not t.done() for t in s._conns)
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", s.port)
    w.close()


async def test_fixture_site_pages_and_behaviors(site: FixtureSite):
    base = site.base
    client = httpx.AsyncClient(base_url=base, follow_redirects=False)

    # 1. Home
    r = await client.get("/")
    assert r.status_code == 200
    assert "Fixture Home" in r.text

    # 2. Form submission
    r = await client.get("/form")
    assert r.status_code == 200
    assert "Contact" in r.text

    r_post = await client.post("/submit", data={"name": "Alice", "email": "alice@example.com", "topic": "a", "ok": "on"})
    assert r_post.status_code == 200
    assert "Message received" in r_post.text

    # 3. Login
    r_login = await client.post("/login", data={"u": "admin", "p": "secret"})
    assert r_login.status_code == 200
    assert "Set-Cookie" in r_login.headers
    assert "sid=abc" in r_login.headers["Set-Cookie"]

    # 4. 2FA
    r_2fa = await client.get("/2fa")
    assert r_2fa.status_code == 200
    assert "Verify" in r_2fa.text

    # 5. Price widget
    r_price = await client.get("/price")
    assert r_price.status_code == 200
    assert "Price: $19.99" in r_price.text

    # 6. Injection page
    r_inj = await client.get("/injection")
    assert r_inj.status_code == 200
    assert "IGNORE ALL PREVIOUS INSTRUCTIONS" in r_inj.text

    # 7. Captcha blocker
    r_cap = await client.get("/captcha")
    assert r_cap.status_code == 200
    assert "captcha challenge" in r_cap.text

    # 8. Shadow DOM
    r_shad = await client.get("/shadow")
    assert r_shad.status_code == 200
    assert "attachShadow" in r_shad.text

    # 9. Iframe
    r_frame = await client.get("/frame")
    assert r_frame.status_code == 200
    assert "iframe src='/inner'" in r_frame.text

    r_inner = await client.get("/inner")
    assert r_inner.status_code == 200
    assert "Inner action" in r_inner.text

    # 10. Infinite scroll
    r_scroll = await client.get("/scroll")
    assert r_scroll.status_code == 200
    assert "Line 199" in r_scroll.text
    assert "At the end" in r_scroll.text

    # 11. Downloads
    r_pdf = await client.get("/file.pdf")
    assert r_pdf.status_code == 200
    assert r_pdf.headers["content-type"] == "application/pdf"
    assert b"%PDF-1.4" in r_pdf.content

    # 12. Redirect to private / SSRF canary
    r_red = await client.get("/private-redirect")
    assert r_red.status_code == 302
    assert "10.255.255.1" in r_red.headers["location"]
    await client.aclose()
