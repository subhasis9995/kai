"""In-memory fake of the Google endpoints we use (OAuth, userinfo, Gmail, Calendar) for tests and offline demos.
Speaks enough of the real protocol to exercise PKCE, refresh, scope checks, MIME threads, ETags and error paths.

Two ways to use it: `transport()` (an httpx.MockTransport, no sockets) or a real loopback HTTP server on the asyncio loop
(`endpoints()` + `await start()`; the sync constructor starts it on the legacy loop for not-yet-migrated callers)."""
import asyncio
import base64
import datetime as dt
import hashlib
import itertools
import json
import logging
import re
import socket
import urllib.parse

import httpx

from .. import aio
from .oauth import SCOPES, Endpoints

log = logging.getLogger("kai.google.fake")


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def now_iso() -> str:
    return dt.datetime.now(dt.UTC).isoformat().replace("+00:00", "Z")


def text_part(text, mime="text/plain"):
    return {"mimeType": mime, "filename": "", "body": {"data": b64u(text.encode()), "size": len(text)}}


def message(mid, thread, frm, to, subject, body, date="Mon, 21 Sep 2026 09:00:00 +0530", atts=(), html=None, extra_headers=()):
    parts = [text_part(body)] + ([text_part(html, "text/html")] if html else [])
    parts.extend({"mimeType": a["mime"], "filename": a["filename"], "body": {"attachmentId": a["id"], "size": len(a["data"])}} for a in atts)
    hdrs = [{"name": "From", "value": frm}, {"name": "To", "value": to}, {"name": "Subject", "value": subject},
            {"name": "Date", "value": date}, {"name": "Message-ID", "value": f"<{mid}@mail.example>"}] + list(extra_headers)
    return {"id": mid, "threadId": thread, "snippet": body[:200], "labelIds": ["INBOX"],   # Gmail snippets run to ~200 chars
            "payload": {"mimeType": "multipart/mixed", "headers": hdrs, "parts": parts}}


def _matches(msg: dict, query: str) -> bool:
    """Gmail-like search: every plain word must appear in the headers, snippet or decoded body (any order); `from:` / `to:` /
    `subject:` look in that header; other operators (is:unread, newer_than:...) are ignored."""
    hdr = {h["name"].lower(): h["value"].lower() for h in msg["payload"]["headers"]}
    bodies = [base64.urlsafe_b64decode(p["body"]["data"] + "==").decode("utf-8", "replace")
              for p in msg["payload"].get("parts", []) if p.get("body", {}).get("data")]
    hay = " ".join([*hdr.values(), msg.get("snippet", ""), *bodies]).lower()
    for w in query.lower().split():
        field, _, val = w.partition(":")
        if val and field in ("from", "to", "subject"):
            if val.strip('"') not in hdr.get(field, ""):
                return False
        elif not val and w.strip('"') not in hay:
            return False
    return True


class FakeGoogle:
    def __init__(self, email="me@example.com"):
        self.email = email
        self.messages: dict[str, dict] = {}
        self.attachments: dict[str, bytes] = {}
        self.drafts: dict[str, dict] = {}
        self.sent: list[dict] = []
        self.events: dict[str, dict] = {}
        self.tasks: dict[str, dict] = {}
        self.granted = set(SCOPES.values())
        self.codes: dict[str, dict] = {}
        self.valid_access: set[str] = set()
        self.refresh_ok = True
        self.revoked: list[str] = []
        self.log: list[tuple[str, str]] = []
        self.queries: list[tuple[str, dict]] = []
        self.fail_next: list[int] = []          # HTTP statuses to return for the next requests (error injection)
        self.history_id = 1000                  # Gmail history cursor and its change log (see deliver / remove / relabel)
        self.history: list[tuple[int, str, str, list]] = []
        self.history_floor = 0
        self._n = itertools.count(1)
        # bind synchronously so the port is known immediately; accepting starts once a loop serves the socket
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(64)
        self._sock.setblocking(False)
        self.port = self._sock.getsockname()[1]
        self._server: asyncio.Server | None = None
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            aio.run_sync(self.start())      # sync caller (legacy tests): serve on the legacy loop

    @property
    def base(self):
        return f"http://127.0.0.1:{self.port}"

    def endpoints(self) -> Endpoints:
        return Endpoints(auth=self.base + "/auth", token=self.base + "/token", revoke=self.base + "/revoke",
                         userinfo=self.base + "/userinfo", gmail=self.base + "/gmail/v1", calendar=self.base + "/calendar/v3",
                         tasks=self.base + "/tasks/v1")

    async def start(self) -> "FakeGoogle":
        """Begin serving on the running loop (idempotent)."""
        if self._server is None:
            self._server = await asyncio.start_server(self._on_connection, sock=self._sock)
        return self

    def stop(self):
        """Stop serving and drop open connections. Safe from any thread, sync or async."""
        srv, self._server = self._server, None
        if srv is not None:
            loop = srv.get_loop()

            def _close():
                srv.close()
                srv.close_clients()
            try:
                loop.call_soon_threadsafe(_close)
            except RuntimeError:            # loop already closed
                pass
        try:
            self._sock.close()
        except OSError:
            pass

    def transport(self) -> httpx.MockTransport:
        """In-process transport for `httpx.AsyncClient(transport=...)`; needs no sockets."""
        return httpx.MockTransport(self._mock)

    async def _mock(self, request: httpx.Request) -> httpx.Response:
        status, headers, body = self._dispatch(request.method, request.url.raw_path.decode(), request.headers, request.content)
        return httpx.Response(status, headers=headers, content=body)

    async def _on_connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                try:
                    head = await reader.readuntil(b"\r\n\r\n")
                except (asyncio.IncompleteReadError, ConnectionError):
                    return
                lines = head.decode("latin-1").split("\r\n")
                method, target, _ = lines[0].split(" ", 2)
                headers = httpx.Headers([tuple(ln.split(":", 1)) for ln in lines[1:] if ":" in ln])
                n = int(headers.get("content-length") or 0)
                raw = await reader.readexactly(n) if n else b""
                status, out_h, body = self._dispatch(method, target, httpx.Headers([(k, v.strip()) for k, v in headers.items()]), raw)
                reason = {200: "OK", 204: "No Content", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found",
                          412: "Precondition Failed", 429: "Too Many Requests", 503: "Service Unavailable"}.get(status, "Status")
                out = [f"HTTP/1.1 {status} {reason}", f"Content-Length: {len(body)}"]
                out += [f"{k}: {v}" for k, v in out_h.items() if k.lower() != "content-length"]
                writer.write(("\r\n".join(out) + "\r\n\r\n").encode("latin-1") + body)
                await writer.drain()
                if headers.get("connection", "").lower() == "close":
                    return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a broken test client must not kill the fake
            log.debug("fake google connection error", exc_info=True)
        finally:
            writer.close()

    # ---- test helpers
    def authorize(self, url: str) -> tuple[str, str]:
        """Simulate the user approving the consent screen: returns (code, state)."""
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
        code = "code-" + str(next(self._n))
        self.codes[code] = {"challenge": q["code_challenge"], "scopes": q["scope"].split(), "redirect": q["redirect_uri"]}
        return code, q["state"]

    # Gmail history: mutate mail through these (not `messages[...]` directly) when a test needs `history.list` to see the change.
    def deliver(self, msg: dict) -> dict:
        self.messages[msg["id"]] = msg
        self.history_id += 1
        self.history.append((self.history_id, "add", msg["id"], []))
        return msg

    def remove(self, mid: str) -> None:
        self.messages.pop(mid, None)
        self.history_id += 1
        self.history.append((self.history_id, "del", mid, []))

    def relabel(self, mid: str, add=(), remove=()) -> None:
        m = self.messages[mid]
        m["labelIds"] = [x for x in m.get("labelIds", []) if x not in remove] + [x for x in add if x not in m.get("labelIds", [])]
        for kind, labels in (("labelAdd", add), ("labelRemove", remove)):
            if labels:
                self.history_id += 1
                self.history.append((self.history_id, kind, mid, list(labels)))

    def expire_history(self) -> None:
        """Google keeps history only for a while: any startHistoryId from before now now answers 404."""
        self.history_floor = self.history_id + 1

    def add_event(self, **kw):
        eid = kw.pop("id", f"ev{next(self._n)}")
        ev = {"id": eid, "etag": f'"{next(self._n)}"', "status": "confirmed", **kw}
        self.events[eid] = ev
        return ev

    def add_task(self, **kw):
        """Seed a Google Task directly (test helper), e.g. to set up a pre-existing remote item or force its
        `updated` timestamp for last-write-wins scenarios."""
        tid = kw.pop("id", f"tk{next(self._n)}")
        t = {"id": tid, "title": "", "notes": "", "due": "", "status": "needsAction", "updated": now_iso(), **kw}
        self.tasks[tid] = t
        return t

    # ---- server
    def _need(self, h, scope):
        tok = (h.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
        if tok not in self.valid_access:
            return h._json(401, {"error": {"message": "Invalid Credentials"}}) or False
        if SCOPES[scope] not in self.granted:
            return h._json(403, {"error": {"message": "Request had insufficient authentication scopes."}}) or False
        return True

    def _dispatch(self, method: str, target: str, headers, raw: bytes) -> tuple[int, dict, bytes]:
        """Pure in-memory request handling: (status, headers, body)."""
        h = _Req(self, method, target, headers, raw)
        h._route(method)
        return h.status, h.out_headers, h.out_body


class _Req:
    """One request being answered (the route code below is the original handler, minus the socket plumbing)."""

    def __init__(self, fake, method, target, headers, raw):
        self.fake, self.method, self.path, self.headers, self.raw = fake, method, target, headers, raw
        self.status, self.out_headers, self.out_body = 500, {}, b""

    def _json(self, code, obj, headers=None):
        b = json.dumps(obj).encode()
        self.status, self.out_body = code, b
        self.out_headers = {"Content-Type": "application/json", **(headers or {})}

    def _empty(self, code=204):
        self.status, self.out_body, self.out_headers = code, b"", {}

    def _body(self):
        raw = self.raw.decode() if self.raw else ""
        ct = self.headers.get("Content-Type", "")
        if "json" in ct:
            return json.loads(raw or "{}")
        return dict(urllib.parse.parse_qsl(raw))

    def _route(self, method):
        fake = self.fake
        u = urllib.parse.urlparse(self.path)
        path, q = u.path, dict(urllib.parse.parse_qsl(u.query, keep_blank_values=True))
        fake.log.append((method, path))
        if q:
            fake.queries.append((path, q))   # what a caller asked for (live checks read this; `log` stays (method, path))
        if fake.fail_next and path not in ("/token", "/userinfo", "/revoke"):
            return self._json(fake.fail_next.pop(0), {"error": {"message": "injected failure"}}, {"Retry-After": "0"})
        body = self._body() if method in ("POST", "PATCH", "PUT") else {}
        if path == "/token" and method == "POST":
            return self._token(body)
        if path == "/revoke":
            fake.revoked.append(body.get("token", ""))
            return self._json(200, {})
        if path == "/userinfo":
            tok = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
            return self._json(200, {"email": fake.email}) if tok in fake.valid_access else self._json(401, {})
        if path.startswith("/gmail/v1/users/me/"):
            return self._gmail(method, path.removeprefix("/gmail/v1/users/me/"), q, body)
        if path.startswith("/calendar/v3/calendars/"):
            return self._cal(method, path.split("/events", 1)[1] if "/events" in path else "", q, body)
        if path.startswith("/tasks/v1/lists/"):
            return self._tasks(method, path.removeprefix("/tasks/v1/lists/"), q, body)
        self._json(404, {"error": {"message": "no such route"}})

    def _token(self, b):
        fake = self.fake
        if b.get("grant_type") == "authorization_code":
            c = fake.codes.pop(b.get("code", ""), None)
            if not c or b64u(hashlib.sha256(b.get("code_verifier", "").encode()).digest()) != c["challenge"]:
                return self._json(400, {"error": "invalid_grant"})
            tok = f"at-{next(fake._n)}"
            fake.valid_access.add(tok)
            return self._json(200, {"access_token": tok, "refresh_token": "rt-secret-1", "expires_in": 3600,
                                    "scope": " ".join(c["scopes"]), "token_type": "Bearer"})
        if b.get("grant_type") == "refresh_token":
            if not fake.refresh_ok or b.get("refresh_token") != "rt-secret-1":
                return self._json(400, {"error": "invalid_grant", "error_description": "Token has been expired or revoked."})
            tok = f"at-{next(fake._n)}"
            fake.valid_access.add(tok)
            return self._json(200, {"access_token": tok, "expires_in": 3600})
        self._json(400, {"error": "unsupported_grant_type"})

    def _gmail(self, method, sub, q, body):
        fake = self.fake
        if sub == "profile" and method == "GET":
            if not fake._need(self, "mail.read"):
                return
            return self._json(200, {"emailAddress": fake.email, "historyId": str(fake.history_id), "messagesTotal": len(fake.messages)})
        if sub == "history" and method == "GET":
            if not fake._need(self, "mail.read"):
                return
            start = int(q.get("startHistoryId") or 0)
            if start < fake.history_floor:
                return self._json(404, {"error": {"message": "Requested entity was not found."}})
            kinds = {"add": "messagesAdded", "del": "messagesDeleted", "labelAdd": "labelsAdded", "labelRemove": "labelsRemoved"}
            recs = []
            for hid, kind, mid, labels in fake.history:
                if hid > start:
                    msg = {"id": mid, "threadId": (fake.messages.get(mid) or {}).get("threadId", "")}
                    item = {"message": msg, **({"labelIds": labels} if labels else {})}
                    recs.append({"id": str(hid), kinds[kind]: [item]})
            return self._json(200, {"history": recs, "historyId": str(fake.history_id)})
        if sub.startswith("messages") and method == "GET":
            if not fake._need(self, "mail.read"):
                return
            if sub == "messages":
                ids = [m["id"] for m in fake.messages.values() if _matches(m, q.get("q", ""))]
                n, off = int(q.get("maxResults", 10)), int(q.get("pageToken") or 0)
                out = {"messages": [{"id": i} for i in ids[off: off + n]]}
                if off + n < len(ids):
                    out["nextPageToken"] = str(off + n)
                return self._json(200, out)
            m = re.match(r"messages/([^/]+)/attachments/(.+)$", sub)
            if m:
                d = fake.attachments.get(m.group(2))
                return self._json(200, {"data": b64u(d), "size": len(d)}) if d is not None else self._json(404, {"error": {"message": "nope"}})
            mid = sub.split("/")[1]
            return self._json(200, fake.messages[mid]) if mid in fake.messages else self._json(404, {"error": {"message": "not found"}})
        if sub.startswith("threads/") and method == "GET":
            if not fake._need(self, "mail.read"):
                return
            tid = sub.split("/")[1]
            ms = [m for m in fake.messages.values() if m["threadId"] == tid]
            return self._json(200, {"id": tid, "messages": ms}) if ms else self._json(404, {"error": {"message": "not found"}})
        if sub == "drafts" and method == "POST":
            if not fake._need(self, "mail.compose"):
                return
            did = f"dr{next(fake._n)}"
            fake.drafts[did] = body["message"]
            return self._json(200, {"id": did, "message": {"id": f"dm{next(fake._n)}"}})
        if sub.startswith("drafts/") and method == "DELETE":
            if not fake._need(self, "mail.compose"):
                return
            fake.drafts.pop(sub.split("/")[1], None)
            return self._empty()
        if sub == "messages/send" and method == "POST":
            if not fake._need(self, "mail.send"):
                return
            fake.sent.append(body)
            return self._json(200, {"id": f"sm{next(fake._n)}", "threadId": body.get("threadId", "t-new")})
        if sub.endswith("/modify") and method == "POST":
            if not fake._need(self, "mail.modify"):
                return
            return self._json(200, {"id": sub.split("/")[1]})
        self._json(404, {"error": {"message": "no such gmail route"}})

    def _cal(self, method, sub, q, body):
        fake = self.fake
        scope = "calendar.read" if method == "GET" else "calendar.write"
        if not fake._need(self, scope):
            return
        if sub in ("", "/") and method == "GET":
            def when(v):
                x = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
                return x if x.tzinfo else x.replace(tzinfo=dt.UTC)
            lo, hi = q.get("timeMin"), q.get("timeMax")
            items = []
            for e in sorted(fake.events.values(), key=lambda e: e.get("start", {}).get("dateTime", "")):
                s0, e0 = (e.get("start", {}).get("dateTime") or e.get("start", {}).get("date")), (e.get("end", {}).get("dateTime") or e.get("end", {}).get("date"))
                if s0 and e0 and lo and hi and not (when(s0) < when(hi) and when(e0) > when(lo)):
                    continue
                items.append(e)
            return self._json(200, {"items": items})
        if sub in ("", "/") and method == "POST":
            ev = fake.add_event(**body)
            return self._json(200, ev)
        eid = sub.strip("/").split("/")[0]
        ev = fake.events.get(eid)
        if ev is None:
            return self._json(404, {"error": {"message": "Not Found"}})
        if method == "GET":
            return self._json(200, ev)
        im = self.headers.get("If-Match")
        if im and im not in ("*", ev["etag"]):
            return self._json(412, {"error": {"message": "Precondition Failed"}})
        if method == "PATCH":
            ev.update(body)
            ev["etag"] = f'"{next(fake._n)}"'
            return self._json(200, ev)
        if method == "DELETE":
            fake.events.pop(eid)
            return self._empty()
        self._json(405, {})

    def _tasks(self, method, sub, q, body):
        fake = self.fake
        if not fake._need(self, "tasks"):
            return
        parts = sub.strip("/").split("/")
        if len(parts) < 2 or parts[1] != "tasks":
            return self._json(404, {"error": {"message": "no such tasks route"}})
        if len(parts) == 2:
            if method == "GET":
                return self._json(200, {"items": list(fake.tasks.values())})
            if method == "POST":
                tid = f"tk{next(fake._n)}"
                t = {"id": tid, "title": body.get("title", ""), "notes": body.get("notes", ""),
                     "due": body.get("due", ""), "status": "needsAction", "updated": now_iso()}
                fake.tasks[tid] = t
                return self._json(200, t)
            return self._json(405, {})
        tid = parts[2]
        t = fake.tasks.get(tid)
        if t is None:
            return self._json(404, {"error": {"message": "not found"}})
        if method == "GET":
            return self._json(200, t)
        if method == "PATCH":
            t.update({k: v for k, v in body.items() if k in ("title", "notes", "due", "status")})
            t["updated"] = now_iso()
            return self._json(200, t)
        if method == "DELETE":
            fake.tasks.pop(tid)
            return self._empty()
        self._json(405, {})
