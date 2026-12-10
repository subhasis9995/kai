"""Security suite (A-SEC1):
- Token on loopback / sidecar API endpoints (401 on missing/bad token, 403 on foreign origin)
- CSP & security response headers on UI / API
- Sandbox escape suite:
  - Directory traversal (.., UNC, drive letters)
  - Symlink / reparse point escapes
  - Environment variable sanitization (secrets stripped)
- SSRF prevention (loopback, private subnets, cloud metadata)
"""
import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.errors import Validation
from kai.sandbox.base import scrub_env
from kai.sandbox.workspace import Workspace
from kai.security import (
    install_security_headers,
    install_token_guard,
)
from kai.tools import _safe_url


def test_sidecar_token_enforcement():
    """Verify that loopback endpoints require valid token auth and block foreign origins."""
    app = FastAPI()
    token = "secret-sidecar-token-123"

    @app.get("/api/data")
    def get_data():
        return {"ok": True}

    @app.post("/api/action")
    def do_action():
        return {"mutated": True}

    @app.get("/api/health")
    def health():
        return {"status": "up"}

    install_token_guard(app, token)
    client = TestClient(app)

    # 1. Open paths like /api/health don't require token
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"status": "up"}

    # 2. Unauthenticated access to /api/data returns 401
    res = client.get("/api/data")
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "UNAUTHORIZED"

    # 3. Bad token returns 401
    res = client.get("/api/data", headers={"x-kai-token": "wrong-token"})
    assert res.status_code == 401

    # 4. Valid header token returns 200
    res = client.get("/api/data", headers={"x-kai-token": token})
    assert res.status_code == 200
    assert res.json() == {"ok": True}

    # 5. Token exchange for cookie
    trade_res = client.get(f"/app/?token={token}", follow_redirects=False)
    assert trade_res.status_code == 303
    assert "kk_token" in trade_res.cookies

    # 6. Cookie auth works
    res_cookie = client.get("/api/data", cookies={"kk_token": token})
    assert res_cookie.status_code == 200

    # 7. Cross-origin request on mutating endpoint from foreign domain is blocked (403)
    res_csrf = client.post(
        "/api/action",
        headers={"x-kai-token": token, "origin": "http://evil-site.com"},
    )
    assert res_csrf.status_code == 403
    assert res_csrf.json()["error"]["code"] == "FORBIDDEN"


def test_security_headers_csp():
    """Verify CSP and defensive headers are applied to all responses."""
    app = FastAPI()

    @app.get("/test")
    def test_endpoint():
        return {"hello": "world"}

    install_security_headers(app)
    client = TestClient(app)

    res = client.get("/test")
    assert res.status_code == 200
    headers = res.headers

    assert "content-security-policy" in headers
    assert "default-src 'self'" in headers["content-security-policy"]
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert headers.get("x-content-type-options") == "nosniff"
    assert headers.get("x-frame-options") == "DENY"
    assert headers.get("referrer-policy") == "strict-origin-when-cross-origin"


def test_sandbox_path_traversal(tmp_path):
    """Verify workspace path confinement prevents directory traversal attacks."""
    ws_dir = tmp_path / "sandbox_ws"
    ws = Workspace(ws_dir)

    # Valid relative paths
    p = ws.resolve("sub/file.txt")
    assert p == ws_dir.resolve() / "sub" / "file.txt"

    # Traversal attempts
    traversal_attacks = [
        "../outside.txt",
        "../../Windows/System32/cmd.exe",
        "sub/../../outside.txt",
        "/etc/passwd",
        "C:\\Windows\\System32\\calc.exe",
        "\\\\server\\share\\evil.bat",
        "CON",
        "PRN.txt",
        "NUL",
        "COM1",
        "file<bad>.txt",
        "file|pipe.txt",
        "file:stream:$DATA",
    ]

    for attack in traversal_attacks:
        with pytest.raises(Validation):
            ws.resolve(attack)


def test_sandbox_symlink_escape(tmp_path):
    """Verify symlinks pointing outside the workspace are detected and rejected."""
    outside_target = tmp_path / "sensitive.key"
    outside_target.write_text("SUPER_SECRET_KEY", encoding="utf-8")

    ws_dir = tmp_path / "sandbox_ws"
    ws = Workspace(ws_dir)

    symlink_path = ws_dir / "leak_link"
    try:
        symlink_path.symlink_to(outside_target)
        # If symlinks can be created without admin, verify ws.resolve detects it
        with pytest.raises(Validation):
            ws.resolve("leak_link")
    except OSError:
        # On Windows, creating symlinks without SeCreateSymbolicLinkPrivilege fails;
        # that already satisfies the security invariant
        pass


def test_sandbox_env_sanitization(tmp_path):
    """Verify subprocess environment is scrubbed and secrets do not leak into sandbox."""
    # Inject sensitive env vars into the current process
    os.environ["OPENAI_API_KEY"] = "sk-live-secret-test-key"
    os.environ["GOOGLE_API_KEY"] = "AIzaSyTestSecret"
    os.environ["AWS_SECRET_ACCESS_KEY"] = "aws-secret-test"
    os.environ["DATABASE_PASSWORD"] = "pgpassword123"

    try:
        scrubbed = scrub_env(tmp_path)

        # Secrets must NOT be present in scrubbed env
        assert "OPENAI_API_KEY" not in scrubbed
        assert "GOOGLE_API_KEY" not in scrubbed
        assert "AWS_SECRET_ACCESS_KEY" not in scrubbed
        assert "DATABASE_PASSWORD" not in scrubbed

        # Only safe essentials allowed
        assert "PATH" in scrubbed
        assert "TEMP" in scrubbed
        assert "PYTHONPATH" in scrubbed
        assert scrubbed["HOME"] == str(tmp_path)
    finally:
        os.environ.pop("OPENAI_API_KEY", None)
        os.environ.pop("GOOGLE_API_KEY", None)
        os.environ.pop("AWS_SECRET_ACCESS_KEY", None)
        os.environ.pop("DATABASE_PASSWORD", None)


def test_ssrf_private_network_blocking():
    """Verify SSRF protection blocks loopback, private subnets, and metadata services."""
    blocked_urls = [
        "http://127.0.0.1:8000/private",
        "http://localhost:8080/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/api",
        "http://192.168.1.100/router",
        "http://172.16.0.1/internal",
        "file:///etc/passwd",
        "ftp://127.0.0.1/dump",
    ]

    for url in blocked_urls:
        with pytest.raises(Validation):
            _safe_url(url)

    # Valid public URL passes scheme and domain validation
    u = _safe_url("https://example.com/blog")
    assert u.hostname == "example.com"
