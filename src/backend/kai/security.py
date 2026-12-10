"""Local API hardening: per-run token + Origin check, so other programs or web pages on this PC cannot drive the app.

The desktop shell generates a random token, passes it to the server (KAI_TOKEN) and opens the UI at `/app/?token=...`.
The server trades it for an HttpOnly, SameSite=Strict cookie. `python -m kai serve` makes a token of its own unless KAI_ALLOW_BROWSER=1 (dev / e2e), so a plain browser cannot open the UI. Disabled when no token is configured (tests) - but only
while the server listens on loopback: `ensure_bind_token` refuses to expose an unguarded API on any other address."""
import ipaddress
import logging
import os
import secrets
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from .errors import AppError, to_payload

log = logging.getLogger("kai.security")
COOKIE, HEADER = "kk_token", "x-kai-token"
UNSAFE = {"POST", "PUT", "DELETE", "PATCH"}
OPEN_PATHS = {"/api/health",                # read-only liveness probe used by the supervisor
              "/api/google/callback"}       # OAuth redirect from google.com: SameSite cookies are not sent; protected by the single-use state


DESKTOP_ONLY_PAGE = ("<!doctype html><meta charset=utf-8><title>Kai</title><body style=\"font-family:system-ui;margin:3rem;max-width:34rem\">"
                     "<h2>Kai runs in its desktop app</h2><p>This address is not meant to be opened in a browser. "
                     "Start Kai from the desktop app (launch-desktop.bat or the Kai shortcut).</p></body>")


class Unauthorized(AppError):
    code, status = "UNAUTHORIZED", 401


class Forbidden(AppError):
    code, status = "FORBIDDEN", 403


def _same_origin(origin: str, host_header: str) -> bool:
    try:
        o = urlparse(origin)
    except ValueError:
        return False
    def norm(h):
        return h.replace("localhost", "127.0.0.1").lower()
    return norm(o.netloc) == norm(host_header or "")


def install_token_guard(app, token: str):
    @app.middleware("http")
    async def _guard(request, call_next):
        path, method = request.url.path, request.method
        # 1) trade ?token=... for a cookie (first navigation from the shell)
        qt = request.query_params.get("token")
        if qt is not None and method == "GET" and secrets.compare_digest(qt, token):
            q = [(k, v) for k, v in parse_qsl(request.url.query) if k != "token"]
            resp = RedirectResponse(path + ("?" + urlencode(q) if q else ""), status_code=303)
            resp.set_cookie(COOKIE, token, httponly=True, samesite="strict", path="/")
            return resp
        if method == "GET" and (path == "/app" or path.startswith("/app/")):  # the UI itself is for the desktop window only
            if not secrets.compare_digest(request.cookies.get(COOKIE) or "", token):
                return HTMLResponse(DESKTOP_ONLY_PAGE, status_code=401)
        needs_auth = (path.startswith("/api/") and path not in OPEN_PATHS) or method in UNSAFE
        origin = request.headers.get("origin")
        if needs_auth and origin and not _same_origin(origin, request.headers.get("host", "")):
            log.warning("blocked foreign origin on %s %s", method, path)
            return JSONResponse(to_payload(Forbidden("Cross-origin request blocked.")), 403)
        if needs_auth:
            supplied = request.headers.get(HEADER) or request.cookies.get(COOKIE) or ""
            if not secrets.compare_digest(supplied, token):
                return JSONResponse(to_payload(Unauthorized("Missing or invalid API token.", "Open the app from its window.")), 401)
        return await call_next(request)


DEFAULT_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' blob:; "        # spoken replies play fetched audio from a blob: URL; without this the browser blocks it and every voice sounds the same
    "connect-src 'self' ws: http:; "
    "frame-ancestors 'none'; "
    "object-src 'none'; "
    "base-uri 'self'"
)


def install_security_headers(app, csp: str = DEFAULT_CSP):
    @app.middleware("http")
    async def _headers(request, call_next):
        resp = await call_next(request)
        resp.headers["Content-Security-Policy"] = csp
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return resp


def new_token() -> str:
    return secrets.token_urlsafe(32)


# ---------------------------------------------------------------------- bind rule (non-loopback needs a token)
TOKEN_ENV, HOST_ENV, TOKEN_FILE = "KAI_TOKEN", "KAI_BIND_HOST", "api_token"


class InsecureBind(RuntimeError):
    """Raised instead of starting a server that anyone on the network could drive."""


def is_loopback(host: str) -> bool:
    h = (host or "").strip().strip("[]").lower()
    if h in ("localhost", "testclient"):
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def ensure_bind_token(host: str, token: str | None, state: Path, *, auto: bool = True) -> str | None:
    """Loopback: the token stays optional. Any other address: a token is required. With `auto`, one is generated once
    and kept in `<state>/runtime/api_token` (the file path is printed, never the token); without it, start is refused."""
    if token or is_loopback(host):
        return token or None
    path = Path(state) / "runtime" / TOKEN_FILE
    if not auto:
        raise InsecureBind(
            f"Refusing to listen on {host} without an API token: anyone on the network could control Kai. "
            f"Set {TOKEN_ENV} (or bind to 127.0.0.1).")
    if path.is_file() and path.read_text(encoding="utf-8").strip():
        tok = path.read_text(encoding="utf-8").strip()
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        tok = new_token()
        path.write_text(tok, encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:  # Windows: ACLs, not mode bits
            pass
    msg = (f"Kai is listening on {host} (not only this PC), so the API needs a token. "
           f"It is in {path}; open /app/?token=<that value> once in your browser.")
    log.warning(msg)
    print(msg, file=sys.stderr)
    return tok


def security_status(host: str | None = None, token: str | None = None) -> dict:
    """What the UI shows: is the API guarded, and is the server reachable from other machines?"""
    host = host if host is not None else os.environ.get(HOST_ENV, "127.0.0.1")
    token = token if token is not None else os.environ.get(TOKEN_ENV, "")
    loop = is_loopback(host)
    if token:
        level, warning = "ok", None
    elif loop:
        level, warning = "notice", "The API token is off. Only programs on this PC can reach Kai."
    else:
        level, warning = "danger", f"Kai listens on {host} without an API token: anyone on the network can control it."
    return {"host": host, "loopback": loop, "token_required": bool(token), "level": level, "warning": warning}


def make_security_api() -> APIRouter:
    r = APIRouter()

    @r.get("/api/health/security")
    async def status():
        return security_status()

    return r
