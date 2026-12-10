"""Authenticated Google REST calls with typed errors (A-X2): 401 -> one token refresh + retry, 403/404/409/412/429/5xx mapped."""
import asyncio
import inspect
import logging

import httpx

from ..errors import AuthRequired, Conflict, NotFound, ProviderDown, Timeout, Validation

log = logging.getLogger("kai.google.client")


class GoogleClient:
    def __init__(self, auth, sleep=asyncio.sleep, email=None):
        """`sleep` is the injectable (async) backoff wait; a plain callable is accepted for sync fakes."""
        self.auth, self.sleep, self.email = auth, sleep, email

    async def request(self, method: str, url: str, *, params=None, json=None, headers=None, raw=False):
        """Authenticated call: 401 -> one token refresh + retry, 429/503 -> bounded backoff. Typed errors only;
        cancellation propagates."""
        for attempt in range(3):
            token = await self.auth.access_token(self.email)
            h = {"Authorization": f"Bearer {token}", **(headers or {})}
            try:
                r = await self.auth.request(method, url, params=params, json=json, headers=h)
            except httpx.TimeoutException as e:
                raise Timeout("Google did not answer in time") from e
            except httpx.HTTPError as e:
                raise ProviderDown("Could not reach Google", str(e)[:100]) from e
            if r.status_code == 401 and attempt == 0:
                self.auth.invalidate_access(self.email)      # stale token: refresh once and retry
                continue
            if r.status_code in (429, 503) and attempt < 2:
                w = self.sleep(min(float(r.headers.get("Retry-After", "1")), 5))
                if inspect.isawaitable(w):
                    await w
                continue
            return r if raw else self._ok(r)
        raise ProviderDown("Google kept asking to retry", "Try again in a minute")

    @staticmethod
    def _ok(r: httpx.Response):
        if r.status_code < 300:
            return r.json() if r.content else {}
        msg = ""
        try:
            msg = r.json().get("error", {}).get("message", "")
        except ValueError:
            pass
        if r.status_code == 401:
            raise AuthRequired("Google rejected the sign-in", "Reconnect your Google account")
        if r.status_code == 403:
            if "insufficient" in msg.lower() or "scope" in msg.lower():
                raise AuthRequired("Google needs more permission for this", "Grant it in Settings > Connectors > Google")
            raise ProviderDown("Google refused this request", msg[:120])
        if r.status_code == 404:
            raise NotFound("Google could not find that item", msg[:120])
        if r.status_code in (409, 412):
            raise Conflict("that item changed on Google since you looked", "Open it again and re-check")
        if r.status_code == 400:
            raise Validation("Google rejected the request", msg[:160])
        raise ProviderDown(f"Google returned an error ({r.status_code})", msg[:120])
