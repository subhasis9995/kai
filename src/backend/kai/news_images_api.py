"""Image proxy for news tiles (P46).

The page's Content-Security-Policy only allows images from this app, and hot-linking would also tell every news site
which stories you look at. So the server fetches the picture (private hosts refused, real raster images only, size
capped), caches it on disk and serves it from here."""
import hashlib
import logging
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Response

from . import aio, articles
from .errors import AppError

log = logging.getLogger("kai.news_images")
TTL = 7 * 24 * 3600
EXT = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp", "image/avif": "avif"}
BY_EXT = {v: k for k, v in EXT.items()}


def make_news_images_api(cache_dir, client=None, guard=None) -> APIRouter:
    root = Path(cache_dir)
    root.mkdir(parents=True, exist_ok=True)
    r = APIRouter()

    def send(data: bytes, ctype: str) -> Response:
        return Response(data, media_type=ctype, headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})

    def read_cached(key: str):
        for f in root.glob(f"{key}.*"):
            if time.time() - f.stat().st_mtime < TTL and f.suffix[1:] in BY_EXT:
                return f.read_bytes(), BY_EXT[f.suffix[1:]]
        return None

    @r.get("/api/news/image")
    async def image(u: str):
        if not u.lower().startswith(("http://", "https://")) or len(u) > 2000:
            raise HTTPException(400, "not an image address")
        key = hashlib.sha256(u.encode()).hexdigest()[:40]
        hit = await aio.run_blocking(read_cached, key)
        if hit:
            return send(*hit)
        try:
            got = await articles.fetch_image(u, client=client, guard=guard)
        except AppError as e:                       # private host, bad scheme, ...
            raise HTTPException(403, e.message) from e
        if got is None:
            raise HTTPException(404, "no usable image")
        data, ctype = got
        await aio.run_blocking((root / f"{key}.{EXT[ctype]}").write_bytes, data)
        return send(data, ctype)

    return r
