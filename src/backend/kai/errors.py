"""Typed errors (A-X2): stable codes, structured API payloads, no leaked internals."""
import logging
from dataclasses import dataclass
from typing import Any

from fastapi.responses import JSONResponse
from starlette.requests import Request

from .log import get_cid, new_cid

log = logging.getLogger("kai.errors")


class AppError(Exception):
    code, status, retryable = "INTERNAL", 500, False

    def __init__(self, message="", hint="", *, retryable=None, cause=None):
        super().__init__(message)
        self.message, self.hint, self.cause = message, hint, cause
        if retryable is not None:
            self.retryable = retryable


def _mk(name, code, status, retryable=False):
    return type(name, (AppError,), {"code": code, "status": status, "retryable": retryable})


ProviderDown = _mk("ProviderDown", "PROVIDER_DOWN", 503, True)
Timeout = _mk("Timeout", "TIMEOUT", 504, True)
BadOutput = _mk("BadOutput", "BAD_OUTPUT", 502)
BudgetStop = _mk("BudgetStop", "BUDGET_STOP", 402)
NoSources = _mk("NoSources", "NO_SOURCES", 404)
Validation = _mk("Validation", "VALIDATION", 400)
NotFound = _mk("NotFound", "NOT_FOUND", 404)
Conflict = _mk("Conflict", "CONFLICT", 409)
# A browser ref that names nothing (or nothing current). Subclass of NotFound so existing handlers still catch it.
StaleRef = type("StaleRef", (NotFound,), {"code": "STALE_REF", "status": 409, "retryable": False})

# Agent-hands codes (ADR-006, SPEC-agent). Additive: existing codes unchanged.
PolicyDenied = _mk("PolicyDenied", "POLICY_DENIED", 403)
ReviewRequired = _mk("ReviewRequired", "REVIEW_REQUIRED", 202)
ReviewExpired = _mk("ReviewExpired", "REVIEW_EXPIRED", 410)
UncertainWrite = _mk("UncertainWrite", "UNCERTAIN_WRITE", 502)
BlockedUrl = _mk("BlockedUrl", "BLOCKED_URL", 400)
SessionLimit = _mk("SessionLimit", "SESSION_LIMIT", 409)
NeedsUser = _mk("NeedsUser", "NEEDS_USER", 202)
SandboxUnavailable = _mk("SandboxUnavailable", "SANDBOX_UNAVAILABLE", 503)
AuthRequired = _mk("AuthRequired", "AUTH_REQUIRED", 401)
Quota = _mk("Quota", "QUOTA", 413)
Tainted = _mk("Tainted", "TAINTED", 403)
ExternalServiceError = _mk("ExternalServiceError", "EXTERNAL_SERVICE", 502, True)


def to_payload(err: AppError, cid: str = "-") -> dict:
    return {"error": {"code": err.code, "message": err.message, "hint": err.hint, "cid": cid}}


@dataclass
class Result:
    ok: bool
    value: Any = None
    error: AppError | None = None

    @staticmethod
    def success(v=None):
        return Result(True, v)

    @staticmethod
    def failure(e: AppError):
        return Result(False, None, e)

    def unwrap(self):
        if not self.ok:
            raise self.error
        return self.value


def install_handlers(app):
    """Correlation-id middleware + AppError/unhandled handlers. HTTPException keeps FastAPI's default."""
    @app.middleware("http")
    async def _cid(request: Request, call_next):
        c = new_cid("req")
        try:
            resp = await call_next(request)
        except Exception:  # noqa: BLE001 - last resort: never leak internals, keep the cid
            log.exception("unhandled error on %s %s", request.method, request.url.path)
            resp = JSONResponse(to_payload(AppError("Something went wrong.", "See logs with this id."), c), 500)
        resp.headers["X-Correlation-Id"] = c
        return resp

    @app.exception_handler(AppError)
    async def _app_error(request, exc: AppError):
        if exc.status >= 500:
            log.error("%s: %s", exc.code, exc.message, exc_info=exc.cause or exc)
        return JSONResponse(to_payload(exc, get_cid()), exc.status)


HIDE = ("<style id=\"ks-hide\">html{background:#f6f7f9}@media(prefers-color-scheme:dark){html{background:#0b0f17}}"
        "body:not(.ks){visibility:hidden;animation:kshow 0s 1.5s forwards}@keyframes kshow{to{visibility:visible}}</style>")
