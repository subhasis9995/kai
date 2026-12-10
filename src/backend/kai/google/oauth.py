"""Google OAuth 2 (A-GO1): installed-app flow with PKCE. The user creates their own OAuth client (Desktop app) and
pastes its id/secret in the wizard; tokens live in the vault. Scopes are requested incrementally: read first, write
only when the user turns it on. Disconnecting revokes the token and invalidates every pending review for the account."""
import asyncio
import base64
import datetime
import hashlib
import json
import logging
import secrets
import time
import urllib.parse
import weakref

import httpx

from .. import aio, net
from ..errors import AuthRequired, Conflict, NotFound, ProviderDown, Timeout, Validation

log = logging.getLogger("kai.google.oauth")

SCOPES = {
    "mail.read": "https://www.googleapis.com/auth/gmail.readonly",
    "mail.compose": "https://www.googleapis.com/auth/gmail.compose",
    "mail.send": "https://www.googleapis.com/auth/gmail.send",
    "mail.modify": "https://www.googleapis.com/auth/gmail.modify",
    "calendar.read": "https://www.googleapis.com/auth/calendar.readonly",
    "calendar.write": "https://www.googleapis.com/auth/calendar.events",
    # Google does not split Tasks into a separate readonly scope the way Calendar is split here (there IS a real
    # `tasks.readonly` scope, but C-U5's whole point is two-way sync, which always needs write - so one scope, not two).
    "tasks": "https://www.googleapis.com/auth/tasks",
    "identity": "openid email",
}
SCHEMA = """
create table if not exists google_oauth_state(
  state text primary key, verifier text not null, scopes text not null, created real not null, used integer not null default 0,
  redirect text not null default '');
create table if not exists google_account(
  email text primary key, scopes text not null default '[]', connected_at text not null, status text not null default 'connected');
"""


class Endpoints:
    def __init__(self, auth="https://accounts.google.com/o/oauth2/v2/auth", token="https://oauth2.googleapis.com/token",
                 revoke="https://oauth2.googleapis.com/revoke", userinfo="https://openidconnect.googleapis.com/v1/userinfo",
                 gmail="https://gmail.googleapis.com/gmail/v1", calendar="https://www.googleapis.com/calendar/v3",
                 tasks="https://tasks.googleapis.com/tasks/v1"):
        self.auth, self.token, self.revoke, self.userinfo, self.gmail, self.calendar, self.tasks = \
            auth, token, revoke, userinfo, gmail, calendar, tasks


def pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


class GoogleAuth:
    STATE_TTL = 600

    def __init__(self, store, vault, audit=None, reviews=None, redirect_uri="http://127.0.0.1:8787/api/google/callback",
                 endpoints: Endpoints | None = None, client: httpx.AsyncClient | None = None, clock=time.time):
        self.st, self.vault, self.audit, self.reviews = store, vault, audit, reviews
        self.redirect_uri, self.ep, self.clock = redirect_uri, endpoints or Endpoints(), clock
        self.http = client            # None -> the shared net client of the running loop
        self._access: tuple[str, float] | None = None
        self._access_map: dict[str, tuple[str, float]] = {}
        self._locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()
        store.conn.executescript(SCHEMA)
        try:
            store.conn.execute("alter table google_oauth_state add column keep_existing integer not null default 0")
        except Exception:  # noqa: S110 - the column already exists on an upgraded database
            pass

    def _lock(self) -> asyncio.Lock:
        """Single-flight guard for token exchange/refresh, created lazily per running loop (tests use several loops)."""
        loop = asyncio.get_running_loop()
        lk = self._locks.get(loop)
        if lk is None:
            lk = self._locks[loop] = asyncio.Lock()
        return lk

    async def request(self, method: str, url: str, **kw) -> httpx.Response:
        """One HTTP call to Google with an explicit timeout. TEMPORARY: a legacy sync httpx.Client passed by a
        not-yet-migrated caller is driven through a thread hop."""
        kw.setdefault("timeout", 20)
        c = self.http
        if isinstance(c, httpx.Client):
            return await aio.run_blocking(lambda: c.request(method, url, **kw))
        return await (c or net.client()).request(method, url, **kw)

    # ---- client credentials (the user's own OAuth client)
    def set_client(self, client_id: str, client_secret: str = ""):
        cid = (client_id or "").strip()
        if not cid.endswith(".apps.googleusercontent.com"):
            raise Validation("that does not look like a Google OAuth client id", "It ends with .apps.googleusercontent.com")
        self.vault.put("google-client-id", cid)
        if client_secret.strip():
            self.vault.put("google-client-secret", client_secret.strip())
        self._audit("google.client.set", "oauth-client")

    def client_configured(self) -> bool:
        return self.vault.has("google-client-id")

    # ---- account state
    def active_account_email(self) -> str:
        saved = self.st.get_setting("google.active_email", "")
        if saved:
            r = self.st.conn.execute("select email from google_account where email=?", (saved,)).fetchone()
            if r:
                return r["email"]
        r = self.st.conn.execute("select email from google_account where status='connected' order by connected_at desc limit 1").fetchone()
        if r:
            return r["email"]
        r2 = self.st.conn.execute("select email from google_account order by connected_at desc limit 1").fetchone()
        return r2["email"] if r2 else ""

    def set_active_email(self, email: str):
        if not self.account(email):
            raise NotFound(f"account {email} not connected")
        self.st.set_setting("google.active_email", email.lower())

    def accounts(self) -> list[dict]:
        rows = self.st.conn.execute("select * from google_account order by connected_at desc").fetchall()
        active = self.active_account_email()
        out = []
        for r in rows:
            d = dict(r)
            d["scopes"] = json.loads(d["scopes"])
            d["is_active"] = (d["email"] == active)
            d["available_scopes"] = sorted(SCOPES)
            out.append(d)
        return out

    def account(self, email: str | None = None) -> dict | None:
        target = email.lower() if email else self.active_account_email()
        if target:
            r = self.st.conn.execute("select * from google_account where email=?", (target,)).fetchone()
            if r:
                d = dict(r)
                d["scopes"] = json.loads(d["scopes"])
                return d
        r = self.st.conn.execute("select * from google_account order by connected_at desc limit 1").fetchone()
        if not r:
            return None
        d = dict(r)
        d["scopes"] = json.loads(d["scopes"])
        return d

    def account_id(self, email: str | None = None) -> str:
        a = self.account(email)
        return f"google:{a['email']}" if a and a["status"] == "connected" else ""

    def has_scope(self, key: str, email: str | None = None) -> bool:
        a = self.account(email)
        return bool(a and a["status"] == "connected" and SCOPES[key] in a["scopes"])

    def status(self) -> dict:
        a = self.account()
        return {"client_configured": self.client_configured(), "connected": bool(a and a["status"] == "connected"),
                "email": a["email"] if a else None, "status": a["status"] if a else "none",
                "scopes": sorted(k for k in SCOPES if a and SCOPES[k] in a["scopes"]),
                "redirect_uri": self.redirect_uri,
                "accounts": self.accounts()}

    # ---- authorize
    def begin(self, want: list[str], redirect_uri: str | None = None, keep_existing: bool = False) -> str:
        if not self.client_configured():
            raise Validation("add your Google OAuth client first", "Settings > Connectors > Google")
        redirect = redirect_uri or self.redirect_uri
        host = urllib.parse.urlparse(redirect).hostname
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise Validation("the sign-in must return to this PC", "Open the app on the same computer to connect Google")
        unknown = [w for w in want if w not in SCOPES]
        if unknown:
            raise Validation(f"unknown scope: {unknown[0]}")
        scopes = sorted({SCOPES["identity"], *(SCOPES[w] for w in want)})
        verifier, challenge = pkce_pair()
        state = secrets.token_urlsafe(24)
        with self.st.conn:
            self.st.conn.execute("delete from google_oauth_state where created < ?", (self.clock() - self.STATE_TTL,))
            try:
                self.st.conn.execute("insert into google_oauth_state(state,verifier,scopes,created,redirect,keep_existing) values(?,?,?,?,?,?)",
                                     (state, verifier, json.dumps(scopes), self.clock(), redirect, int(keep_existing)))
            except Exception:
                self.st.conn.execute("insert into google_oauth_state(state,verifier,scopes,created,redirect) values(?,?,?,?,?)",
                                     (state, verifier, json.dumps(scopes), self.clock(), redirect))
        prompt_val = "consent select_account" if keep_existing else "consent"
        q = {"client_id": self.vault.reveal("google-client-id"), "redirect_uri": redirect, "response_type": "code",
             "scope": " ".join(scopes), "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
             "access_type": "offline", "prompt": prompt_val, "include_granted_scopes": "true"}
        self._audit("google.authorize.begin", "oauth", meta={"scopes": len(scopes)})
        return self.ep.auth + "?" + urllib.parse.urlencode(q)

    @aio.dual
    async def complete(self, code: str, state: str) -> dict:
        """Callback: exchange the code. State is single-use and expires, so a replayed or forged callback fails."""
        async with self._lock():
            def _take(c):
                row = c.execute("select * from google_oauth_state where state=?", (state or "",)).fetchone()
                ok = row is not None and not row["used"] and self.clock() - row["created"] <= self.STATE_TTL
                if row is not None:
                    c.execute("update google_oauth_state set used=1 where state=?", (state,))
                return row, ok
            row, ok = await self.st.atx(_take)
            if not ok:
                self._audit("google.authorize.complete", "oauth", "denied", "VALIDATION")
                raise Validation("this sign-in link is invalid or expired", "Start the connection again")
            data = {"code": code, "client_id": self.vault.reveal("google-client-id"), "redirect_uri": row["redirect"] or self.redirect_uri,
                    "grant_type": "authorization_code", "code_verifier": row["verifier"]}
            if self.vault.has("google-client-secret"):
                data["client_secret"] = self.vault.reveal("google-client-secret")
            tok = await self._post(self.ep.token, data)
            if "refresh_token" not in tok:
                raise AuthRequired("Google did not return a refresh token", "Remove the app from your Google account and connect again")
            info = await self._get_json(self.ep.userinfo, tok["access_token"])
            email = (info.get("email") or "").lower()
            if not email:
                raise ProviderDown("Google did not tell us which account this is")
            granted = sorted(set((tok.get("scope") or "").split()) | set(json.loads(row["scopes"])))
            keep_existing = bool(row["keep_existing"]) if "keep_existing" in row.keys() else False
            prev = self.account()
            if not keep_existing and prev and prev["email"] != email:
                self._drop_account(prev["email"])
            self.vault.put(f"google-refresh:{email}", tok["refresh_token"])
            exp = self.clock() + int(tok.get("expires_in", 3600)) - 60
            self._access = (tok["access_token"], exp)
            self._access_map[email] = (tok["access_token"], exp)
            await self.st.atx(lambda c: c.execute(
                "insert or replace into google_account(email,scopes,connected_at,status) values(?,?,?,?)",
                (email, json.dumps(granted), datetime.datetime.now(datetime.UTC).isoformat(), "connected")))
            if not self.st.get_setting("google.active_email"):
                self.st.set_setting("google.active_email", email)
            self._audit("google.connect", "oauth", meta={"scopes": len(granted)})
            return self.status()

    # ---- tokens
    async def access_token(self, email: str | None = None) -> str:
        """A valid access token, refreshed (single-flight) when expired. Cancellation propagates."""
        a = self.account(email)
        if not a or a["status"] != "connected":
            raise AuthRequired("Google is not connected", "Connect it in Settings > Connectors")
        acct_email = a["email"]
        now = self.clock()
        if acct_email in self._access_map and self._access_map[acct_email][1] > now:
            return self._access_map[acct_email][0]
        if email is None and self._access and self._access[1] > now:
            return self._access[0]
        async with self._lock():
            if acct_email in self._access_map and self._access_map[acct_email][1] > now:
                return self._access_map[acct_email][0]
            token = await self._refresh(acct_email)
            self._access = (token, self._access_map[acct_email][1])
            return token

    async def _refresh(self, email: str) -> str:
        try:
            data = {"client_id": self.vault.reveal("google-client-id"), "grant_type": "refresh_token",
                    "refresh_token": self.vault.reveal(f"google-refresh:{email}")}
            if self.vault.has("google-client-secret"):
                data["client_secret"] = self.vault.reveal("google-client-secret")
            tok = await self._post(self.ep.token, data)
        except AuthRequired:
            await self.st.atx(lambda c: c.execute("update google_account set status='needs_reconnect' where email=?", (email,)))
            self._audit("google.refresh", "oauth", "fail", "AUTH_REQUIRED")
            if self.reviews:
                self.reviews.invalidate_account(f"google:{email}")
            raise
        exp = self.clock() + int(tok.get("expires_in", 3600)) - 60
        self._access = (tok["access_token"], exp)
        self._access_map[email] = (tok["access_token"], exp)
        return self._access[0]

    def invalidate_access(self, email: str | None = None):
        if email:
            self._access_map.pop(email.lower(), None)
            if self._access and self.active_account_email() == email.lower():
                self._access = None
        else:
            self._access = None
            self._access_map.clear()

    # ---- disconnect
    @aio.dual
    async def disconnect(self, email: str | None = None) -> dict:
        a = self.account(email)
        if not a:
            raise Conflict("Google is not connected")
        target_email = a["email"]
        try:  # best effort: tell Google to revoke; we delete our copy regardless
            if self.vault.has(f"google-refresh:{target_email}"):
                await self.request("POST", self.ep.revoke, data={"token": self.vault.reveal(f"google-refresh:{target_email}")})
        except httpx.HTTPError:
            log.warning("token revoke request failed; token removed locally", exc_info=True)
        self._drop_account(target_email)
        remaining = self.accounts()
        if remaining:
            self.st.set_setting("google.active_email", remaining[0]["email"])
        else:
            self.st.delete_setting("google.active_email")
        self._audit("google.disconnect", "oauth")
        return self.status()

    def _drop_account(self, email: str):
        em = email.lower()
        if self.vault.has(f"google-refresh:{em}"):
            self.vault.delete(f"google-refresh:{em}")
        with self.st.conn:
            self.st.conn.execute("delete from google_account where email=?", (em,))
        self._access = None
        self._access_map.pop(em, None)
        if self.reviews:
            self.reviews.invalidate_account(f"google:{em}")

    # ---- http helpers
    async def _post(self, url, data):
        try:
            r = await self.request("POST", url, data=data)
        except httpx.TimeoutException as e:
            raise Timeout("Google did not answer in time") from e
        except httpx.HTTPError as e:
            raise ProviderDown("Could not reach Google", str(e)[:100]) from e
        if r.status_code in (400, 401) and "invalid_grant" in r.text:
            raise AuthRequired("Google says the sign-in is no longer valid", "Reconnect your Google account")
        if r.status_code >= 400:
            log.warning("Google OAuth token/post error (%s): %s", r.status_code, r.text[:300])
            raise ProviderDown(f"Google returned an error ({r.status_code})", r.text[:200])
        return r.json()

    async def _get_json(self, url, token):
        try:
            r = await self.request("GET", url, headers={"Authorization": f"Bearer {token}"})
        except httpx.TimeoutException as e:
            raise Timeout("Google did not answer in time") from e
        except httpx.HTTPError as e:
            raise ProviderDown("Could not reach Google", str(e)[:100]) from e
        if r.status_code >= 400:
            raise ProviderDown(f"Google returned an error ({r.status_code})")
        return r.json()

    def _audit(self, action, target, outcome="ok", code=None, meta=None):
        if self.audit:
            self.audit.record("user", action, target, outcome=outcome, error_code=code, meta=meta)
