"""Serves the built React app (ui/dist) at /app with SPA fallback, immutable asset caching and a strict CSP."""
import mimetypes
import os
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, HTMLResponse, Response

from .paths import ui_dist_dir

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "font-src 'self' data:; connect-src 'self'; media-src 'self' blob:; frame-src 'self'; object-src 'none'; "
       "base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
HEADERS = {"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}


def default_dist() -> Path:
    return Path(os.environ.get("KAI_UI_DIST") or ui_dist_dir())


def make_spa_router(dist=None) -> APIRouter:
    root = Path(dist) if dist else default_dist()
    r = APIRouter()

    def index():
        f = root / "index.html"
        if not f.is_file():
            return HTMLResponse("<h3>UI not built</h3><p>Run <code>pnpm build</code> in the <code>ui</code> folder.</p>",
                                status_code=503, headers=HEADERS)
        return FileResponse(f, media_type="text/html", headers={**HEADERS, "Cache-Control": "no-cache"})

    @r.get("/app")
    @r.get("/app/")
    def app_index():
        return index()

    @r.get("/app/{path:path}")
    def app_files(path: str):
        target = (root / path).resolve()
        try:
            target.relative_to(root.resolve())
        except ValueError:
            return Response(status_code=404)  # traversal attempt
        if target.is_file():
            ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            return FileResponse(target, media_type=ctype, headers={**HEADERS, "Cache-Control": cache})
        if path.startswith("assets/") or "." in Path(path).name:
            return Response(status_code=404)  # a missing file must not be answered with index.html
        return index()  # client-side route

    return r
