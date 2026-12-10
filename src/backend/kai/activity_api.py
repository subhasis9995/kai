"""Activity dock, task controls, identity and the Apps catalogue APIs (A-UX1, A-UX2, A-UX5, A-UX3)."""
import functools
import glob
import json
import logging
import time

from fastapi import APIRouter
from pydantic import BaseModel

from . import aio
from .api_util import A
from .errors import Conflict, NotFound
from .identity import COLORS, Identity
from .states import TERMINAL, Status
from .xcall import xcall

log = logging.getLogger("kai.activity")
ACTIVE_TASK = ("Queued", "Planning", "Running", "Review", "AwaitingApproval")


class IdentityBody(BaseModel):
    name: str | None = None
    tone: str | None = None
    avatar: str | None = None
    color: str | None = None
    terse: bool | None = None
    answer_view: str | None = None


@functools.cache
def _browsers() -> list[str]:
    """Installed-browser check for the Apps catalogue: a fixed set of well-known paths, cached for the process
    lifetime since a browser being installed mid-session is a rare edge case not worth re-checking on every load."""
    found = []
    for name, pats in (("Edge", [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]),
                       ("Chrome", [r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"])):
        if any(glob.glob(p) for p in pats):
            found.append(name)
    return found


@aio.dual
async def build_catalogue(svc) -> list[dict]:
    reg = svc.hands.registry
    tools = lambda prefix: [{"tool": t.name, "risk": t.risk.name} for t in reg.list() if t.name.startswith(prefix)]  # noqa: E731
    apps = []

    def add(id_, name, group, desc, status, detail, caps, link="", testable=True):
        apps.append({"id": id_, "name": name, "group": group, "description": desc, "status": status, "detail": detail,
                     "capabilities": caps, "manage_link": link, "testable": testable})

    b = getattr(svc, "browser", None)
    br = await aio.run_blocking(_browsers)
    add("browser", "Browser", "Tools", "Open sites, read, click and type in a persistent browser. You can take over at any time.",
        ("ready" if br else "needs_setup") if b else "off", ("Uses " + ", ".join(br)) if br else "Install Microsoft Edge or Chrome", tools("browser_"), "/browser")
    c = getattr(svc, "computer", None)
    if c is not None:
        try:
            st = await xcall(c.status)
            add("computer", "Computer", "Tools", "A private sandbox with files and a terminal. No network, no access outside its folder.",
                "ready" if st["active"] else "error", f"Isolation: {st['active'] or 'unavailable'}", tools("computer_"), "/computer")
        except Exception as e:  # noqa: BLE001
            add("computer", "Computer", "Tools", "Sandbox", "error", str(e)[:80], [], "/computer")
    g = getattr(svc, "google", None)
    if g is not None:
        gs = await xcall(g.auth.status)
        add("google", "Google (Gmail + Calendar)", "Accounts", "Read and draft mail, manage your calendar. Sending and changes always ask you first.",
            "connected" if gs["connected"] else ("needs_setup" if not gs["client_configured"] else "ready"),
            gs["email"] or ("Add your Google client to start" if not gs["client_configured"] else "Ready to connect"),
            tools("mail_") + tools("cal_"), "/settings/connectors")
        ms = g.mail
        add("imap", "Other mail (IMAP)", "Accounts", "Outlook, Yahoo, iCloud, Fastmail and others with an app password.",
            "connected" if await xcall(ms.kind) == "imap" and await xcall(ms.account_id) else "ready", await xcall(ms.account_id) or "Not configured", [], "/settings/connectors")
    d = getattr(svc, "documents", None)
    if d is not None:
        add("documents", "Documents", "Tools", "Store, search and fill PDF forms.", "ready", f"{len(await xcall(d.list))} document(s)",
            tools("doc_") + tools("pdf_"), "/documents")
    f = getattr(svc, "finance", None)
    if f is not None:
        add("finance", "Finance", "Tools", "Import bank statements (CSV) and see where money goes. Stays on this PC.", "ready",
            f"{len(await xcall(f.imports))} import(s)", tools("fin_"), "/finance")
    a = getattr(svc, "automation", None)
    if a is not None:
        add("automation", "Threads, watches and routines", "Assistant", "Track threads, watch prices and pages, run routines.", "ready",
            f"{len(await xcall(a.watches.list))} watch(es), {len(await xcall(a.routines.list))} routine(s)", tools("thread_") + tools("watch_") + tools("routine_"), "/threads")
    conn_reg = getattr(svc, "connectors", None)
    if conn_reg is not None:
        apps.extend(conn_reg.to_catalogue_items())
    apps.extend(getattr(svc, "extra_apps", lambda: [])())
    return apps


@aio.dual
async def test_app(svc, app_id: str) -> dict:
    """Probe one app/connector. Collaborators may be sync (run on the blocking pool), `@aio.dual` or async."""
    t0 = time.monotonic()

    def done(ok, detail):
        return {"ok": ok, "detail": detail, "ms": int((time.monotonic() - t0) * 1000)}
    try:
        conn_reg = getattr(svc, "connectors", None)
        if conn_reg is not None and await xcall(conn_reg.has, app_id):
            res = await xcall((await xcall(conn_reg.get, app_id)).test)
            return done(res.get("ok", False), res.get("detail", "Tested connector."))
        if app_id == "browser":
            m = svc.browser.manager
            sid = (await xcall(m.open, ""))["id"]
            await xcall(m.close, sid)
            return done(True, "Browser started and closed.")
        if app_id == "computer":
            r = await xcall(svc.computer.run, "python -c \"print(1+1)\"", timeout=20)
            return done(r["ok"] and r["stdout"].strip() == "2", f"Ran a command in {r['backend']}.")
        if app_id == "google":
            if not await xcall(svc.google.auth.account_id):
                return done(False, "Not connected yet.")
            n = len(await xcall(svc.google.mail.search, "in:inbox", 1))
            return done(True, f"Reached Google ({n} message checked).")
        if app_id == "imap":
            if not await xcall(svc.google.mail.account_id) or await xcall(svc.google.mail.kind) != "imap":
                return done(False, "No IMAP mailbox is active.")
            await xcall(svc.google.mail.search, "in:inbox", 1)
            return done(True, "Reached the mail server.")
        if app_id == "documents":
            await xcall(svc.documents.list, limit=1)
            return done(True, "Document store is readable.")
        if app_id == "finance":
            await xcall(svc.finance.imports)
            return done(True, "Finance data is readable.")
        if app_id == "automation":
            await xcall(svc.automation.bus.pending, 1)
            return done(True, "Event bus is running.")
    except Exception as e:  # noqa: BLE001 - a test reports the failure, it never raises
        log.warning("app test failed: %s", app_id, exc_info=True)
        return done(False, getattr(e, "message", None) or type(e).__name__)
    raise NotFound(f"unknown app {app_id}")


def make_activity_api(svc) -> APIRouter:
    r = APIRouter()
    st, h = svc.st, svc.hands
    ident = Identity(st, svc.audit)
    svc.identity = ident

    @r.get("/api/identity")
    async def get_identity():
        return {**(await A(ident).get()), "colors": list(COLORS)}

    @r.put("/api/identity")
    async def set_identity(b: IdentityBody):
        new = await A(ident).update({k: v for k, v in b.model_dump().items() if v is not None})
        return {**new, "colors": list(COLORS)}   # same shape as GET: the settings page caches this reply

    def _account_meta() -> dict[str, dict]:
        g = getattr(svc, "google", None)
        mail = getattr(g, "mail", None) if g is not None else None
        if mail is None or not hasattr(mail, "list_accounts"):
            return {}
        try:
            return {a["id"]: a for a in mail.list_accounts()}
        except Exception:  # noqa: BLE001
            return {}

    async def _collect_queue():
        running, needs, recent = [], [], []
        board = getattr(svc, "work", None)
        if board is not None:   # PW-03: every job source on one board (runs, tasks, delegate, stock reviews, ...)
            for w in await aio.run_blocking(board.snapshot):
                item = {"kind": w["kind"], "id": w["id"], "title": w["title"][:80], "link": w["link"], "source": w["source"], "status": w["status"],
                        "step": w["step"], "progress": w["progress"], "started": w["started"], "session": w["session"], "cancel": w["cancel"]}
                if w["status"] == "waiting" and w["source"] == "runs" and w["kind"] != "browser":
                    continue   # a chat/plan/role run waiting for approval is already listed under `reviews`
                (running if w["status"] in ("queued", "running") else needs if w["status"] == "waiting" else recent).append(item)
        else:
            b = getattr(svc, "browser", None)
            if b is not None:
                for run in await A(b.runs).list(10):
                    if run["status"] == "running":
                        running.append({"kind": "browser", "id": run["id"], "title": run["goal"][:80], "link": "/browser"})
                    elif run["status"] == "needs_user":
                        needs.append({"kind": "handoff", "id": run["id"], "title": run["reason"][:80] or run["goal"][:80], "link": "/browser"})
            active = await st.atx(lambda c: [dict(x) for x in c.execute("select id, status, message from task where status in (?,?,?,?,?) order by id desc limit 8", ACTIVE_TASK)])
            for t in active:
                (needs if t["status"] == "AwaitingApproval" else running).append({"kind": "task", "id": t["id"], "title": t["message"][:80], "link": "/tasks"})
        pj = getattr(svc, "pdfjobs", None)
        if pj is not None:
            needs.extend({"kind": "pdf", "id": j["id"], "title": j["subject"] or "Form", "link": "/documents"}
                         for j in await A(pj).list(10) if j["status"] in ("needs_input", "preview"))

        acct_map = _account_meta()
        reviews = await A(h.reviews).pending()
        for rv in reviews[:20]:
            acct_id = rv.get("account") or ""
            a_info = acct_map.get(acct_id, {})
            needs.append({
                "kind": "review",
                "id": rv["id"],
                "title": rv["summary"][:80] or rv["tool"],
                "link": "/activity",
                "account": acct_id,
                "account_label": a_info.get("label") or a_info.get("name") or a_info.get("email") or "",
                "account_color": a_info.get("color") or "",
            })

        def _open_asks(c):
            try:
                rows = c.execute(
                    "select ga.id, ga.question, ga.options, ga.default_answer, ga.expires_at, ga.created_at, "
                    "t.ref as thread_ref, t.title as thread_title "
                    "from goal_ask ga join goal g on ga.goal_id = g.id join thread t on g.thread_id = t.id "
                    "where ga.state = 'open' order by ga.id desc limit 20"
                ).fetchall()
                return [dict(x) for x in rows]
            except Exception:  # noqa: BLE001 - thread tables may not exist in minimal test stores
                return []

        for ask in await st.atx(_open_asks):
            tkey = f"T-{ask['thread_ref']}"
            needs.append({
                "kind": "thread_ask",
                "id": ask["id"],
                "thread_key": tkey,
                "title": f"{ask['thread_title']}: {ask['question']}"[:80],
                "question": ask["question"],
                "options": json.loads(ask["options"] or "[]"),
                "default_answer": ask["default_answer"] or "",
                "expires_at": ask["expires_at"] or "",
                "link": f"/threads?id={tkey}",
            })
        return running, needs, recent, reviews, acct_map

    @r.get("/api/needs-you")
    async def needs_you():
        _, needs, _, reviews, acct_map = await _collect_queue()
        paused = h.killswitch.paused
        return {
            "count": len(needs),
            "paused": paused,
            "reason": h.killswitch.reason,
            "items": needs,
            "reviews": [
                {
                    "id": x["id"], "tool": x["tool"], "risk": x["risk"], "summary": x["summary"], "reason": x["reason"],
                    "provenance": x["provenance"], "args": x["args"], "expires": x["expires"], "version": x["version"],
                    "account": x["account"],
                    "account_label": acct_map.get(x["account"], {}).get("label") or acct_map.get(x["account"], {}).get("name") or "",
                    "account_color": acct_map.get(x["account"], {}).get("color") or "",
                    "created": x["created"], "status": x["status"], "task_id": x["task_id"],
                }
                for x in reviews[:10]
            ],
        }

    @r.get("/api/agent/activity")
    async def activity():
        running, needs, recent, reviews, acct_map = await _collect_queue()
        paused = h.killswitch.paused
        status = "paused" if paused else "needs_you" if needs else "working" if running else "idle"
        headline = {"paused": "Paused", "needs_you": f"{len(needs)} thing(s) need you", "working": running[0]["title"] if running else "", "idle": "Ready"}[status]
        return {"status": status, "headline": headline, "paused": paused, "reason": h.killswitch.reason, "running": running, "needs_you": needs, "recent": recent,
                "reviews": [{"id": x["id"], "tool": x["tool"], "risk": x["risk"], "summary": x["summary"], "reason": x["reason"],
                             "provenance": x["provenance"], "args": x["args"], "expires": x["expires"], "version": x["version"], "account": x["account"],
                             "account_label": acct_map.get(x["account"], {}).get("label") or acct_map.get(x["account"], {}).get("name") or "",
                             "account_color": acct_map.get(x["account"], {}).get("color") or "",
                             "created": x["created"], "status": x["status"], "task_id": x["task_id"]} for x in reviews[:5]],
                "receipts": await A(h.receipts).list(5)}

    @r.post("/api/tasks/{tid}/cancel")
    async def cancel(tid: int):
        t = await st.a.get_task(tid)
        if not t:
            raise NotFound("task not found")
        if Status(t["status"]) in TERMINAL:
            raise Conflict(f"task is already {t['status']}")
        if Status(t["status"]) == Status.Queued:
            await st.a.transition(tid, "Planning")     # the state machine only allows Queued -> Planning -> Failed
        await st.a.transition(tid, "Failed")
        await st.a.set_result(tid, "Cancelled by you.")
        await A(svc.audit).record("user", "task.cancel", str(tid))
        return await st.a.get_task(tid)

    @r.post("/api/tasks/{tid}/retry")
    async def retry(tid: int):
        t = await st.a.get_task(tid)
        if not t:
            raise NotFound("task not found")
        if Status(t["status"]) not in TERMINAL:
            raise Conflict("only a finished task can be retried")
        new = await st.a.create_task(t["channel"], t["sender"], t["message"], t.get("workspace"))
        await A(svc.audit).record("user", "task.retry", str(tid), meta={"new": new})
        return await st.a.get_task(new)

    @r.get("/api/apps")
    async def apps():
        return {"apps": await build_catalogue(svc)}

    @r.post("/api/apps/{app_id}/test")
    async def test(app_id: str):
        res = await test_app(svc, app_id)
        await A(svc.audit).record("user", "app.test", app_id, "ok" if res["ok"] else "fail")
        return res

    return r
