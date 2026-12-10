"""Automation composition (goals, watches, ideas, routines, event bus, inbox): wiring, agent tools and API.

Everything here is deterministic code. A model is only used to parse a routine sentence once (and the user reviews the
result before the routine can run)."""
import datetime
import logging
import time
from types import SimpleNamespace

import httpx
from fastapi import APIRouter
from pydantic import BaseModel, Field

from .. import aio, feeds, humor, net
from ..cards import KINDS, CardStore
from ..errors import AppError, AuthRequired, NotFound, ProviderDown, Timeout, Validation
from ..goal_planner import GoalPlanner
from ..google.mailquery import MailFilter, as_search_result
from ..google.mailquery import search as mail_search
from ..google.prefs import migrate_mail_keys, namespace_key
from ..google.service import TASKS_SYNC_SETTING
from ..google.tasks import sync_todo_google
from ..proactive import Proactive
from ..tools import _safe_url
from ..tools_registry import Risk, Tool, ToolRegistry, Untrusted
from ..xcall import offload, xcall
from .bus import AutoBus
from .goals import Goals
from .ideas import FnIdeaSource, Ideas
from .inbox import CATEGORIES, Inbox
from .routines import Routines
from .todo import Todo
from .watches import Watches

log = logging.getLogger("kai.automation")
MAIL_POLL_S, CAL_POLL_S, IDEAS_EVERY_S, TASKS_SYNC_POLL_S = 300, 300, 6 * 3600, 600
PROACTIVE_EVERY_S = 3600


def build_automation(svc, clock=None) -> SimpleNamespace:
    st, audit, h = svc.st, svc.audit, svc.hands
    tz = lambda: getattr(svc.profile.get(), "timezone", "UTC")  # noqa: E731
    bus = AutoBus(st, audit, sse=getattr(svc, "bus", None))
    inbox = Inbox(st, getattr(svc, "notifier", None), tz, audit)
    goals = Goals(st, getattr(svc, "goals", None), audit)
    todo = Todo(st, audit)
    google = getattr(svc, "google", None)

    # ---- observers for the non-page watch kinds
    async def mail_obs(p):
        if google is None or not google.mail.account_id():
            raise AuthRequired("no mail account is connected", "Connect one in Settings > Connectors")
        return {"items": [{"id": m["id"], "title": f"{m['from']}: {m['subject']}"} for m in await xcall(google.mail.search, p["query"], 25)]}

    async def feed_obs(p):
        await aio.run_blocking(_safe_url, p["feed_url"])
        try:
            r = await net.client().get(p["feed_url"], timeout=15, follow_redirects=True, headers={"User-Agent": "KaiWatch/1.0"})
            r.raise_for_status()
        except httpx.TimeoutException as e:
            raise Timeout("the feed took too long") from e
        except httpx.HTTPError as e:
            raise ProviderDown("could not read the feed", type(e).__name__) from e
        kw = p["keyword"].lower()
        return {"items": [{"id": i["url"], "title": i["title"]} for i in feeds.parse_feed(r.text, p["feed_url"])
                          if kw in (i["title"] + " " + i.get("summary", "")).lower()]}

    def file_obs(p):
        comp = getattr(svc, "computer", None)
        if comp is None:
            raise Validation("the agent workspace is not available")
        f = comp.ws.resolve(p["path"])
        if not f.exists():
            return {"sig": "missing"}
        s = f.stat()
        return {"sig": f"{s.st_mtime_ns}:{s.st_size}"}

    async def cal_obs(p):
        if google is None or not google.auth.account_id():
            raise AuthRequired("Google Calendar is not connected")
        now = datetime.datetime.now(datetime.UTC)
        evs = await xcall(google.calendar.list_events, now.isoformat(), (now + datetime.timedelta(minutes=p.get("minutes", 30))).isoformat(), limit=10)
        return {"items": [{"id": e["id"], "title": e["summary"], "when": (e["start"].get("dateTime") or e["start"].get("date") or "")[11:16]} for e in evs]}

    def on_alert(w, msg, value):
        inbox.add("watch", w["name"], msg, "/watches", dedupe=f"watch:{w['id']}:{value}:{w['last_check']}")
        bus.publish("watch.fired", {"watch_id": w["id"], "name": w["name"], "message": msg, "value": value}, f"watch:{w['id']}:{value}:{w['last_check']}")

    watches = Watches(st, observers={"mail_arrival": mail_obs, "feed_keyword": feed_obs, "file_change": file_obs, "calendar_soon": cal_obs},
                      on_alert=on_alert, audit=audit)
    routines = Routines(st, h.registry, h.executor, bus, inbox, tz, audit, autonomy=h.autonomy)

    # ---- idea sources (real data) and actions
    async def s_mail():
        if google is None:
            return []
        targets = _triage_mailboxes(google.mail)
        if not targets:
            return []
        all_accts = google.mail.list_accounts() if hasattr(google.mail, "list_accounts") else targets
        own_addrs = {a["email"].strip().lower() for a in all_accts if a.get("email")}
        out = []
        for t_acct in targets:
            aid = t_acct["id"]
            label = t_acct.get("label") or t_acct.get("name") or t_acct.get("email") or aid
            kind = t_acct.get("type") or t_acct.get("provider") or ("imap" if aid.startswith("imap:") else "gmail")
            q = "is:unread" if kind == "imap" else "is:unread newer_than:7d in:inbox"
            try:
                ms = getattr(google, "mailsync", None)
                if ms is not None and ms.capable(aid) and ms.store.sync_get(aid):
                    since = int(time.time()) - 7 * 86400
                    msgs = await aio.run_blocking(lambda aid=aid, since=since, ms=ms: [
                        as_search_result(r) for r in mail_search(ms.store, MailFilter(accounts=[aid], unread=True, inbox=True, after=since), limit=8)])
                elif hasattr(google.mail, "list_accounts"):
                    msgs = await xcall(google.mail.search, q, 8, account_id=aid)
                else:
                    msgs = await xcall(google.mail.search, q, 8)
            except Exception:  # noqa: BLE001
                log.warning("s_mail search failed for %s", aid, exc_info=True)
                continue
            for m in msgs:
                try:
                    if hasattr(google.mail, "list_accounts"):
                        t = await xcall(google.mail.get_thread, m["thread_id"], account_id=aid)
                    else:
                        t = await xcall(google.mail.get_thread, m["thread_id"])
                except AppError:
                    continue
                last = t[-1] if t else {}
                last_from = (last.get("from") or "").lower()
                out.append({
                    "account": aid,
                    "account_label": label,
                    "thread_id": m["thread_id"],
                    "from": m["from"],
                    "subject": m["subject"],
                    "snippet": m["snippet"],
                    "date": m["date"],
                    "last_from_me": any(me in last_from for me in own_addrs),
                    "list_unsubscribe": last.get("list_unsubscribe", ""),
                    "auto_submitted": last.get("auto_submitted", ""),
                    "precedence": last.get("precedence", ""),
                })
        return out

    def s_goals():
        over = [{"goal": g["title"], "goal_id": g["id"], "milestone": m["title"], "milestone_id": m["id"], "due": m["due"]}
                for g in goals.list("active") for m in g["milestones"] if m["overdue"]]
        stalled = [{"goal": g["title"], "goal_id": g["id"], "days": 14} for g in goals.stalled(14)]
        return {"overdue": over, "stalled": stalled}

    def s_finance():
        fin = getattr(svc, "finance", None)
        if fin is None:
            return {}
        try:
            s = fin.summary()
        except NotFound:
            return {}
        cur = s["currency"]
        return {"over_budget": [{"category": b["category"], "month": b["month"], "pct": b["pct"], "spent": f"{b['spent_cents'] / 100:.0f}",
                                 "budget": f"{b['budget_cents'] / 100:.0f}"} for b in s["budgets"] if b["over"]],
                "anomalies": [{"id": a["id"], "merchant": a["merchant"], "amount": f"{a['cents'] / 100:.0f} {cur}", "typical": f"{a['typical_cents'] / 100:.0f}",
                               "category": a["category"], "date": a["date"]} for a in s["anomalies"]]}

    def s_watches():
        cut = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=2)).isoformat()
        out = []
        for w in watches.list():
            for o in watches.observations(w["id"], 5):
                if o["fired"] and o["ts"] >= cut:
                    out.append({"id": w["id"], "name": w["name"], "message": f"{w['kind']} matched", "value": o["value"]})
                    break
        return out

    async def s_calendar():
        if google is None or not google.auth.account_id() or not google.auth.has_scope("calendar.read"):
            return []
        day = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        out = []
        for g in goals.list("active"):
            m = g["next_milestone"]
            if m and m["due"] and (datetime.date.fromisoformat(m["due"]) - datetime.date.today()).days <= 7:
                slots = await xcall(google.calendar.find_free, tz(), day, 120)
                if slots:
                    out.append({"milestone": m["title"], "milestone_id": m["id"], "goal_id": g["id"], "due": m["due"], "when": slots[0]["start"]})
        return out

    def a_task(a):
        tid = st.create_task("web", "me", a["prompt"])
        if a.get("goal_id"):
            goals.link(a["goal_id"], "task", str(tid))
        return f"task #{tid}"

    def a_watch(a):
        return f"watch #{watches.create(a['kind'], a['params'], a.get('name', ''))['id']}"

    idea_sources = [
        FnIdeaSource("mail", "mail", s_mail, Ideas._mail,
                     enabled_fn=lambda: google is not None and bool(
                         google.mail.list_accounts() if hasattr(google.mail, "list_accounts") else google.mail.account_id()
                     )),
        FnIdeaSource("goals", "goal", s_goals, Ideas._goals,
                     enabled_fn=lambda: True),
        FnIdeaSource("finance", "finance", s_finance, Ideas._finance,
                     enabled_fn=lambda: getattr(svc, "finance", None) is not None),
        FnIdeaSource("watches", "watch", s_watches, Ideas._watches,
                     enabled_fn=lambda: True),
        FnIdeaSource("calendar", "calendar", s_calendar, Ideas._calendar,
                     enabled_fn=lambda: google is not None and bool(google.auth.account_id()) and google.auth.has_scope("calendar.read")),
    ]
    dream_engine = getattr(svc, "dream_engine", None)
    if dream_engine is not None and st.get_setting("ideas.dream", False):   # PO-65: "what if" ideas from old tasks are opt-in
        def _parse_dream_ideas(proposals):
            return [
                {
                    "title": p["title"].strip(),
                    "body": (p.get("hypothesis", "") + ("\n\n**Expected Impact:** " + p.get("impact", "") if p.get("impact") else "")).strip(),
                    "kind": "memory",
                    "evidence": [],
                    "dedupe": f"dream:{p['title'].strip()[:80]}",
                }
                for p in (proposals or [])
                if isinstance(p, dict) and "title" in p
            ]
        idea_sources.append(FnIdeaSource(
            "dream", "memory",
            fetch_fn=lambda: dream_engine.counterfactual_raw(),
            parse_fn=_parse_dream_ideas,
        ))
    conns = getattr(svc, "connectors", None)
    if conns is not None and hasattr(conns, "idea_sources"):
        idea_sources.extend(conns.idea_sources())
    ideas = Ideas(st, idea_sources, {"task": a_task, "watch": a_watch}, audit)

    step_llm = _brain_llm(svc, "routine", actor="user", tier="local")   # ADR-015: routine parsing, jokes, motivation go through the brain
    register_automation_tools(h.registry, goals, watches, ideas, routines, todo,
                              lambda q: step_llm.ask("step", q, tier="local", feature="routine").text if step_llm is not None else "",
                              cards=getattr(svc, "cards", None) or CardStore(st))
    if getattr(svc, "journeys", None) is not None:   # PO-50: every routine run is a journey (origin routine), so the brain learns from it
        routines.on_finished = lambda r, status, log_: _routine_journey(svc.journeys, r, status, log_)
    proactive = Proactive(st, inbox)   # PD-42

    plan_llm = _brain_llm(svc, "button", actor="user", tier="claude", context=("profile", "memory", "threads"))

    async def plan_ask(kind, prompt):   # PD-43: H1 (Claude) writes the proposal, through the brain with the user's context; ledger-logged
        if plan_llm is None:
            raise Validation("No planner model is available.")
        return (await plan_llm.ask(kind, prompt, tier="claude", feature="goal_plan")).text
    planner = GoalPlanner(st, goals, todo, plan_ask)
    auto = SimpleNamespace(observer=getattr(svc, "observer", None), planner=planner, bus=bus, inbox=inbox, goals=goals,
                           watches=watches, ideas=ideas, routines=routines, todo=todo, _last={})

    async def _purge():
        await aio.run_blocking(lambda: (bus.purge(30), inbox.purge(90)))

    async def _mail():
        await poll_mail(auto, google)

    async def _calendar():
        await poll_calendar(auto, google)

    async def google_tasks_sync() -> dict:
        """Manual trigger (`POST /api/todo/google-sync`) and the periodic tick below share this: requires the
        `tasks` scope to be connected but NOT the `google_tasks.sync_enabled` toggle - that toggle only gates the
        automatic periodic pass, per C-U5's "connected but sync not necessarily on" distinction."""
        if google is None or not google.auth.has_scope("tasks"):
            raise AuthRequired("Google Tasks is not connected", "Turn on 'tasks' in Settings > Connectors > Google")
        return await sync_todo_google(todo, google.tasks, audit)
    auto.google_tasks_sync = google_tasks_sync

    async def _tasks_sync():
        if google is None or not google.auth.has_scope("tasks"):
            return
        if not await aio.run_blocking(st.get_setting, TASKS_SYNC_SETTING, False):
            return
        await sync_todo_google(todo, google.tasks, audit)

    @aio.dual  # the janitor (services.py) still calls this from a worker thread
    async def tick(now=None):
        """Called every minute by the janitor. Each part is isolated and throttled; sync parts run off-loop."""
        now = now or time.time()
        for name, fn, every in (
                ("dispatch", bus.dispatch, 0), ("watches", watches.tick, 0), ("routines", routines.tick, 0),
                ("mail", _mail, MAIL_POLL_S), ("calendar", _calendar, CAL_POLL_S),
                ("tasks_sync", _tasks_sync, TASKS_SYNC_POLL_S),
                ("ideas", ideas.refresh, IDEAS_EVERY_S), ("proactive", proactive.run, PROACTIVE_EVERY_S), ("purge", _purge, 24 * 3600)):
            if now - auto._last.get(name, 0) < every:
                continue
            auto._last[name] = now
            try:
                await xcall(fn)
            except Exception:  # noqa: BLE001 - one failing part never stops the others
                log.warning("automation %s failed", name, exc_info=True)
    auto.tick = tick
    return auto


def _triage_mailboxes(mail) -> list[dict]:
    if hasattr(mail, "list_accounts"):
        return [a for a in mail.list_accounts() if a.get("triage_enabled", True)]
    aid = mail.account_id()
    return [{"id": aid, "type": mail.kind(), "email": str(aid).partition(":")[2], "label": ""}] if aid else []


async def poll_mail(auto, google):
    """Publish `mail.arrived` for unread mail we have not seen across all triage-enabled mailboxes."""
    if google is None:
        return
    targets = _triage_mailboxes(google.mail)
    ms = getattr(google, "mailsync", None)
    if ms is not None:      # PMS-07: keep every mailbox's local copy current, whether or not it is triaged for alerts
        for a in google.mail.list_accounts() if hasattr(google.mail, "list_accounts") else []:
            if ms.capable(a["id"]) and not any(a["id"] == t["id"] for t in targets):
                try:
                    await ms.sync(a["id"])
                except Exception:  # noqa: BLE001 - one failing mailbox never stops the others
                    log.warning("poll_mail sync failed for %s", a["id"], exc_info=True)
    if not targets:
        return
    st = auto.bus.st
    raw = await aio.run_blocking(st.get_setting, "automation.mail_seen")
    first = raw is None
    mig = await aio.run_blocking(migrate_mail_keys, st, targets[0]["id"])
    seen = set(mig["seen"])
    obs = getattr(auto, "observer", None)
    new_keys: set[str] = set()
    has_router = hasattr(google.mail, "list_accounts")
    for t_acct in targets:
        aid = t_acct["id"]
        label = t_acct.get("label") or t_acct.get("name") or t_acct.get("email") or aid
        kind = t_acct.get("type") or t_acct.get("provider") or ("imap" if aid.startswith("imap:") else "gmail")
        q = "is:unread" if kind == "imap" else "is:unread newer_than:2d in:inbox"
        if ms is not None and ms.capable(aid):
            try:
                await ms.sync(aid)
                since = int(time.time()) - 2 * 86400
                fresh = await aio.run_blocking(ms.store.unnotified, aid, since, 25)
                for m in fresh:         # newest first; announce what arrived in the last 2 days, then count everything as announced
                    snd = f"{m['from_name']} <{m['from_addr']}>" if m["from_name"] else m["from_addr"]
                    if obs is not None:
                        try:
                            await obs.observe_mail(m["msg_id"], snd, m["subject"], m["snippet"])
                        except Exception:  # noqa: BLE001
                            log.warning("observe mail failed", exc_info=True)
                    await aio.run_blocking(
                        auto.bus.publish, "mail.arrived",
                        {"id": m["msg_id"], "thread_id": m["thread_id"] or m["msg_id"], "from": snd, "subject": m["subject"],
                         "account": aid, "account_label": label}, f"mail:{aid}:{m['msg_id']}")
                if fresh:
                    await aio.run_blocking(ms.store.mark_all_notified, aid)
            except Exception:  # noqa: BLE001 - one failing mailbox never stops the others
                log.warning("poll_mail sync failed for %s", aid, exc_info=True)
            continue
        try:
            if has_router:
                rows = await xcall(google.mail.search, q, 25, account_id=aid)
            else:
                rows = await xcall(google.mail.search, q, 25)
        except Exception:  # noqa: BLE001 - one failing mailbox never stops the others
            log.warning("poll_mail search failed for %s", aid, exc_info=True)
            continue
        for m in rows:
            skey = namespace_key(aid, m["id"])
            new_keys.add(skey)
            if skey not in seen and not first:
                if obs is not None:   # PD-51: new mail becomes an episode with entity tags
                    try:
                        await obs.observe_mail(m["id"], m["from"], m["subject"], m.get("snippet", ""))
                    except Exception:  # noqa: BLE001
                        log.warning("observe mail failed", exc_info=True)
                dedupe = f"mail:{aid}:{m['id']}" if aid else f"mail:{m['id']}"
                await aio.run_blocking(
                    auto.bus.publish, "mail.arrived",
                    {"id": m["id"], "thread_id": m["thread_id"], "from": m["from"], "subject": m["subject"],
                     "account": aid, "account_label": label},
                    dedupe,
                )
    await aio.run_blocking(st.set_setting, "automation.mail_seen", sorted(seen | new_keys)[-1000:])


async def poll_calendar(auto, google):
    if google is None or not google.auth.account_id() or not google.auth.has_scope("calendar.read"):
        return
    now = datetime.datetime.now(datetime.UTC)
    for e in await xcall(google.calendar.list_events, now.isoformat(), (now + datetime.timedelta(minutes=30)).isoformat(), limit=10):
        await aio.run_blocking(auto.bus.publish, "calendar.soon", {"id": e["id"], "title": e["summary"], "message": e["summary"]},
                               f"cal:{e['id']}:{(e['start'].get('dateTime') or '')[:16]}")


# ------------------------------------------------------------------ agent tools
class WatchCreate(BaseModel):
    kind: str
    url: str = ""
    text: str = ""
    threshold: float | None = None
    percent: float | None = None
    currency: str = "USD"
    near: str = ""
    query: str = ""
    interval_min: int = Field(60, ge=15)
    goal_id: int | None = None


class WatchId(BaseModel):
    watch_id: int


class RoutineText(BaseModel):
    text: str = Field(min_length=5, max_length=1500)
    goal_id: int | None = None


class Empty(BaseModel):
    pass


class JokeArgs(BaseModel):
    category: str = Field(default="programming", description="Category: programming, tech, general")


class MotivationArgs(BaseModel):
    category: str = Field(default="focus", description="Category: focus, coding, persistence, daily")


class ScreenCardArgs(BaseModel):
    title: str = Field(..., max_length=200, description="Title of the card")
    body: str = Field(default="", max_length=20000, description="Content of the card")
    category: str = Field(default="routine", max_length=50, description="Category of the card")
    kind: str = Field(default="info", description="Kind of card (info, greeting, idea, news)")


class TodoAdd(BaseModel):
    title: str
    due: str = ""
    source: str = ""
    goal_id: int | None = None


class TodoList(BaseModel):
    done: bool | None = None


class TodoId(BaseModel):
    todo_id: int


def _brain_llm(svc, origin, **kw):
    """The brain's model handle for this component (ADR-015); the plain gateway only in a harness without a brain."""
    brain = getattr(svc, "onebrain", None)
    if brain is not None:
        from ..onebrain.brain import BrainLLM  # noqa: PLC0415 - onebrain imports planner; keep automation import-light
        return BrainLLM(brain, origin, **kw)
    return getattr(svc, "llm", None)


def _routine_journey(journeys, r, status, log_):
    """One journey row per routine run: the routine's stored steps are its plan; their tools are its capabilities. Never raises."""
    try:
        tools = [x.get("tool", "") for x in log_ if x.get("tool")]
        jid = journeys.start(origin="routine", query=r.get("source_text") or r.get("name") or "routine", shape="routine",
                             capabilities=tools, plan={"steps": [s.get("tool") for s in r.get("steps") or []]})
        journeys.finish(jid, {"done": "done", "awaiting_review": "review"}.get(status, "failed"), answer=status)
    except Exception:  # noqa: BLE001 - learning never breaks a routine
        log.warning("routine journey failed", exc_info=True)


def register_automation_tools(reg: ToolRegistry, goals: Goals, watches: Watches, ideas: Ideas, routines: Routines, todo: Todo, ask, cards: CardStore | None = None) -> list[str]:
    def watch_create(kind, url="", text="", threshold=None, percent=None, currency="USD", near="", query="", interval_min=60, goal_id=None):
        params = {k: v for k, v in {"url": url, "text": text, "threshold": threshold, "percent": percent, "currency": currency, "near": near, "query": query}.items()
                  if v not in ("", None)}
        w = watches.create(kind, params, interval_min=interval_min)
        if goal_id:
            try:
                goals.link(int(goal_id), "watch", str(w["id"]))
            except Exception:  # noqa: BLE001
                log.debug("failed to link watch %s to goal %s", w["id"], goal_id, exc_info=True)
        return f"watching: {w['name']} (every {w['interval_min']} min, watch #{w['id']})"

    def watch_list():
        return "\n".join(f"#{w['id']} {w['name']} [{w['status']}] last={w['last_value'] or '-'} alerts={w['alerts']}" for w in watches.list()) or "no watches"

    def watch_delete(watch_id):
        watches.delete(watch_id)
        return f"deleted watch #{watch_id}"

    def idea_list():
        rows = ideas.list("new", 10)
        return Untrusted("ideas", "\n".join(f"#{i['id']} {i['title']} — {i['evidence'][0]['quote']}" for i in rows) or "no ideas right now", data=rows)

    def get_joke(category="programming"):
        return humor.tell_joke(category, ask=ask)

    def get_motivation(category="focus"):
        return humor.give_motivation(category, ask=ask)

    def screen_card(title, body="", category="routine", kind="info"):
        c = cards or CardStore(goals.st)
        day = datetime.datetime.now(datetime.UTC).date().isoformat()
        # one card per title per day: a routine that fires again refreshes its card instead of stacking copies
        cid = c.upsert(f"screen:{day}:{category}:{title}", day, kind if kind in KINDS else "info", title, body, category)
        return f"created Today card #{cid}: {title}"

    @aio.dual  # agent tool handlers are still invoked synchronously by the executor
    async def routine_create(text, goal_id=None):
        r = await routines.parse(text, lambda kind, p: ask(p))
        if goal_id:
            try:
                goals.link(int(goal_id), "routine", str(r["id"]))
            except Exception:  # noqa: BLE001
                log.debug("failed to link routine %s to goal %s", r["id"], goal_id, exc_info=True)
        return (f"drafted routine #{r['id']} “{r['name']}”: {r['summary']}. It is OFF until the user reviews and switches it on in Routines. "
                f"Steps: " + ", ".join(f"{x['tool']}({'asks first' if x['asks_first'] else x['risk'].lower()})" for x in r["risks"]))

    def todo_add(title, due="", source="", goal_id=None):
        t = todo.add(title, due, source, goal_id)
        return f"added to-do #{t['id']} “{t['title']}”" + (f" due {t['due']}" if t["due"] else "")

    def todo_list(done=None):
        rows = todo.list(done)
        return "\n".join(f"#{t['id']} [{'x' if t['done'] else ' '}] {t['title']}" + (f" (due {t['due']})" if t["due"] else "") for t in rows) or "no to-dos"

    def todo_done(todo_id):
        t = todo.done(todo_id)
        return f"to-do #{t['id']} “{t['title']}” marked done"

    def todo_remove(todo_id):
        todo.remove(todo_id)
        return f"removed to-do #{todo_id}"

    W = Risk.WRITE_LOCAL
    T = Tool
    tools = [
        T("watch_create", "Watch a web page or a source and alert when something changes. Kinds: change, contains, absent, price_below, price_drop_percent, mail_arrival.",
          WatchCreate, W, watch_create, tags=("network",)),
        T("watch_list", "List watches and their last values.", Empty, Risk.READ, watch_list),
        T("watch_delete", "Delete a watch.", WatchId, W, watch_delete),
        T("idea_list", "List current suggestions with the evidence behind them.", Empty, Risk.READ, idea_list, untrusted_output=True),
        T("get_joke", "Get a witty, clean developer joke for morning briefings or motivation.", JokeArgs, Risk.READ, get_joke),
        T("get_motivation", "Get an inspiring developer motivational quote or reflection.", MotivationArgs, Risk.READ, get_motivation),
        T("screen_card", "Emit a card onto the Today screen for the user.", ScreenCardArgs, W, screen_card),
        T("routine_create", "Draft an automation routine from a sentence. It stays OFF until the user reviews and enables it.", RoutineText, W, routine_create),
        T("todo_add", "Add a to-do item, optionally with a due date and a link to a goal.", TodoAdd, W, todo_add),
        T("todo_list", "List to-do items, optionally filtered to done or not-done.", TodoList, Risk.READ, todo_list),
        T("todo_done", "Mark a to-do item done.", TodoId, W, todo_done),
        T("todo_remove", "Remove a to-do item.", TodoId, W, todo_remove),
    ]
    for t in tools:
        reg.register(t, replace=True)
    return [t.name for t in tools]


# ------------------------------------------------------------------ API
class GoalBody(BaseModel):
    title: str
    outcome: str = ""
    target_date: str = ""
    milestones: list[dict | str] = []


class GoalUpdate(BaseModel):
    title: str | None = None
    outcome: str | None = None
    target_date: str | None = None


class StatusBody(BaseModel):
    status: str


class MilestoneBody(BaseModel):
    title: str
    due: str = ""


class DoneBody(BaseModel):
    done: bool = True


class WatchBody(BaseModel):
    kind: str
    params: dict
    name: str = ""
    interval_min: int = 60
    goal_id: int | None = None


class TodoBody(BaseModel):
    title: str
    due: str = ""
    source: str = ""
    goal_id: int | None = None


class AcceptBody(BaseModel):
    prompt: str | None = None


class EditBody(BaseModel):
    title: str | None = None
    prompt: str | None = None


class ParseBody(BaseModel):
    text: str = Field(min_length=5, max_length=1500)


class SpecBody(BaseModel):
    spec: dict
    source_text: str = ""
    goal_id: int | None = None


class PlanApprove(BaseModel):
    milestones: list[int] | None = None   # 1-based picks from the proposal; None = all
    tasks: list[int] | None = None


class PrefsBody(BaseModel):
    categories: dict | None = None
    quiet_start: str | None = None
    quiet_end: str | None = None
    quiet_enabled: bool | None = None


def _goal_todos(a, gid: int) -> list[dict]:
    """To-dos linked to a goal (`todo.goal_id`, e.g. from an approved plan); [] when the to-do table is not there."""
    try:
        return [dict(r) for r in a.goals.st.conn.execute(
            "select id, title, done, due from todo where goal_id=? order by done, id", (gid,)).fetchall()]
    except Exception:  # noqa: BLE001 - sqlite3.OperationalError on an install without to-dos
        return []


def _goal_seed(a, g: dict) -> str:
    """The first chat message of a goal's Discuss chat: what the goal is and where it stands."""
    lines = [f"Let's talk about your goal: **{g['title']}** ({round(g['progress'] * 100)}% done, {g['status']})"]
    if g.get("outcome"):
        lines.append(f"Outcome: {g['outcome']}")
    if g.get("target_date"):
        left = g.get("days_left")
        lines.append(f"Target date: {g['target_date']}" + (f" ({left} days left)" if left is not None and left >= 0 else " (past)" if left is not None else ""))
    if g["milestones"]:
        lines.append("\nMilestones:")
        for m in g["milestones"]:
            mark = "[x]" if m["status"] == "done" else "[ ]"
            lines.append(f"- {mark} {m['title']}" + (f" (due {m['due']}{', overdue' if m.get('overdue') else ''})" if m["due"] else ""))
    else:
        lines.append("\nNo milestones yet. Ask me to plan it, or type /plan " + g["title"])
    conn = a.goals.st.conn
    linked = []
    for link in g.get("links", []):
        kind, ref = link["kind"], link["ref"]
        row = None
        try:
            if kind == "task" and str(ref).isdigit():
                row = conn.execute("select message t, status s from task where id=?", (int(ref),)).fetchone()
            elif kind == "note":
                row = conn.execute("select title t, status s from note where id=?", (ref,)).fetchone()
        except Exception:  # noqa: BLE001 - a missing table: list the link without a title
            row = None
        linked.append(f"- {kind}: {str(row['t'])[:80]} ({row['s']})" if row is not None else f"- {kind} {ref}")
    linked += [f"- to-do: {t['title'][:80]} ({'done' if t['done'] else 'open'})" for t in _goal_todos(a, g["id"])]
    if linked:
        lines.append("\nLinked:")
        lines.extend(linked[:20])
    lines.append("\nWhat would you like to do - review progress, plan the next step, or adjust the milestones?")
    return "\n".join(lines)


def _register_goal_routes(r, a):
    @r.get("/api/goals")
    @offload
    def goals(status: str = ""):
        return {"goals": a.goals.list(status or None)}

    @r.post("/api/goals")
    @offload
    def goal_create(b: GoalBody):
        return a.goals.create(b.title, b.outcome, b.target_date, b.milestones)

    @r.post("/api/goals/{gid}/plan")
    async def goal_plan(gid: int):
        """H1 proposes milestones + first tasks; nothing is created until the user approves (PD-43)."""
        return await a.planner.propose(gid)

    @r.get("/api/goals/plan/{pid}")
    @offload
    def goal_plan_get(pid: int):
        return a.planner.get(pid)

    @r.post("/api/goals/plan/{pid}/approve")
    @offload
    def goal_plan_approve(pid: int, b: PlanApprove | None = None):
        return a.planner.approve(pid, b.milestones if b else None, b.tasks if b else None)

    @r.post("/api/goals/plan/{pid}/reject")
    @offload
    def goal_plan_reject(pid: int):
        return a.planner.reject(pid)

    @r.get("/api/goals/{gid}/velocity")
    @offload
    def goal_velocity(gid: int):
        return a.planner.velocity(gid)

    @r.get("/api/goals/{gid}")
    @offload
    def goal(gid: int):
        return a.goals.get(gid)

    @r.get("/api/goals/{gid}/links")
    @offload
    def goal_links(gid: int):
        a.goals._row(gid)
        g = a.goals.get(gid)
        links = g.get("links", [])

        task_refs = [l["ref"] for l in links if l["kind"] == "task"]
        watch_refs = [l["ref"] for l in links if l["kind"] == "watch"]
        routine_refs = [l["ref"] for l in links if l["kind"] == "routine"]
        note_refs = [l["ref"] for l in links if l["kind"] == "note"]

        # Only the ref-parsing ("task-3" -> 3) may legitimately fail here (a malformed ref); a lookup
        # that raises is a real bug (bad SQL, a missing table) and must surface, not be reported to
        # the user as a fake "unknown" row (C-T4 - this exact shape hid `task.prompt` vs `task.message`
        # selecting a column that has never existed).
        tasks = []
        for ref in task_refs:
            try:
                tid = int(str(ref).replace("task-", "").replace("task #", "").strip())
            except (ValueError, TypeError):
                tasks.append({"id": ref, "title": f"Task {ref}", "status": "unknown"})
                continue
            r = a.goals.st.conn.execute("select id, message, status from task where id=?", (tid,)).fetchone()
            tasks.append({"id": r["id"], "title": r["message"][:80], "status": r["status"]} if r is not None
                        else {"id": tid, "title": f"Task #{tid}", "status": "unknown"})

        watches = []
        for ref in watch_refs:
            try:
                wid = int(str(ref).replace("watch #", "").strip())
            except (ValueError, TypeError):
                watches.append({"id": ref, "name": f"Watch #{ref}", "status": "unknown", "last_value": ""})
                continue
            try:
                w = a.watches.get(wid)
            except NotFound:
                watches.append({"id": wid, "name": f"Watch #{wid}", "status": "unknown", "last_value": ""})
                continue
            watches.append({"id": w["id"], "name": w["name"], "status": w["status"], "last_value": w.get("last_value", "")})

        routines = []
        for ref in routine_refs:
            try:
                rid = int(str(ref).replace("routine #", "").strip())
            except (ValueError, TypeError):
                routines.append({"id": ref, "name": f"Routine #{ref}", "status": "unknown", "trigger": {}})
                continue
            try:
                rt = a.routines.get(rid)
            except NotFound:
                routines.append({"id": rid, "name": f"Routine #{rid}", "status": "unknown", "trigger": {}})
                continue
            routines.append({"id": rt["id"], "name": rt["name"], "status": rt["status"], "trigger": rt.get("trigger", {})})

        notes = []
        for ref in note_refs:
            n = a.goals.st.conn.execute("select id, title, status, kind, session from note where id=?", (ref,)).fetchone()
            notes.append({k: n[k] for k in ("id", "title", "status", "kind", "session")} if n is not None
                         else {"id": ref, "title": f"Note {ref}", "status": "unknown", "kind": "", "session": ""})

        todos = [{"id": t["id"], "title": t["title"], "done": bool(t["done"]), "due": t.get("due", "")}
                 for t in _goal_todos(a, gid)]

        return {
            "goal_id": gid,
            "tasks": tasks,
            "watches": watches,
            "routines": routines,
            "notes": notes,
            "todos": todos,
        }

    @r.post("/api/goals/{gid}/discuss")
    @offload
    def goal_discuss(gid: int):
        """Open (or reuse) the chat `goal-<id>`, seeded once with the goal, its milestones, progress and linked items - like a card's
        Discuss. The seed is the assistant's own message, so the next turn has the goal in the conversation."""
        g = a.goals.get(gid)
        st = a.goals.st
        sid = f"goal-{gid}"
        if st.get_session(sid) is None:
            st.create_session(title=g["title"][:60], sid=sid)
            st.add_chat(sid, "assistant", "text", _goal_seed(a, g), client_id="goal-seed", meta={"goal_id": gid})
        return {"session_id": sid}

    @r.put("/api/goals/{gid}")
    @offload
    def goal_update(gid: int, b: GoalUpdate):
        return a.goals.update(gid, title=b.title, outcome=b.outcome, target_date=b.target_date)

    @r.put("/api/goals/{gid}/status")
    @offload
    def goal_status(gid: int, b: StatusBody):
        return a.goals.set_status(gid, b.status)

    @r.post("/api/goals/{gid}/milestones")
    @offload
    def ms_add(gid: int, b: MilestoneBody):
        return a.goals.add_milestone(gid, b.title, b.due)

    @r.put("/api/milestones/{mid}")
    @offload
    def ms_done(mid: int, b: DoneBody):
        return a.goals.set_milestone(mid, b.done)


def _register_watch_routes(r, a):
    @r.get("/api/watches")
    @offload
    def watches():
        return {"watches": a.watches.list()}

    @r.post("/api/watches")
    @offload
    def watch_create(b: WatchBody):
        w = a.watches.create(b.kind, b.params, b.name, b.interval_min)
        if b.goal_id:
            try:
                a.goals.link(int(b.goal_id), "watch", str(w["id"]))
            except Exception:  # noqa: BLE001
                log.debug("failed to link watch %s to goal %s", w["id"], b.goal_id, exc_info=True)
        return w

    @r.get("/api/watches/{wid}")
    @offload
    def watch(wid: int):
        return {**a.watches.get(wid), "observations": a.watches.observations(wid, 30)}

    @r.post("/api/watches/{wid}/check")
    async def watch_check(wid: int):
        return await a.watches.check(wid)

    @r.post("/api/watches/{wid}/pause")
    @offload
    def watch_pause(wid: int):
        return a.watches.pause(wid)

    @r.post("/api/watches/{wid}/resume")
    @offload
    def watch_resume(wid: int):
        return a.watches.resume(wid)

    @r.delete("/api/watches/{wid}")
    @offload
    def watch_delete(wid: int):
        a.watches.delete(wid)
        return {"deleted": wid}


def _register_todo_routes(r, a):
    @r.get("/api/todo")
    @offload
    def todos(done: bool | None = None):
        return {"todo": a.todo.list(done)}

    @r.post("/api/todo")
    @offload
    def todo_create(b: TodoBody):
        return a.todo.add(b.title, b.due, b.source, b.goal_id)

    @r.post("/api/todo/{tid}/done")
    @offload
    def todo_mark_done(tid: int):
        return a.todo.done(tid)

    @r.delete("/api/todo/{tid}")
    @offload
    def todo_delete(tid: int):
        a.todo.remove(tid)
        return {"deleted": tid}

    @r.post("/api/todo/google-sync")
    async def todo_google_sync():
        """Manual "Sync now" (C-U5): runs one Google Tasks sync pass immediately, regardless of whether the
        automatic periodic sync toggle is on. Raises AUTH_REQUIRED (mapped to a normal HTTP error by the
        installed error handlers) if the `tasks` scope was never connected."""
        return await a.google_tasks_sync()


def _register_idea_routes(r, a):
    @r.get("/api/ideas")
    @offload
    def ideas(status: str = "new"):
        return {"ideas": a.ideas.list(status)}

    @r.post("/api/ideas/refresh")
    async def ideas_refresh():
        return {"new": await a.ideas.refresh()}

    @r.post("/api/ideas/{iid}/accept")
    @offload
    def idea_accept(iid: int, b: AcceptBody | None = None):
        return a.ideas.accept(iid, b.prompt if b else None)

    @r.put("/api/ideas/{iid}")
    @offload
    def idea_edit(iid: int, b: EditBody):
        return a.ideas.edit(iid, b.title, b.prompt)

    @r.post("/api/ideas/{iid}/dismiss")
    @offload
    def idea_dismiss(iid: int):
        return a.ideas.dismiss(iid)


def _register_routine_routes(r, a, ask):
    @r.get("/api/routines")
    @offload
    def routines():
        return {"routines": a.routines.list()}

    @r.post("/api/routines/parse")
    async def routine_parse(b: ParseBody):
        if ask is None:
            raise Validation("no model is available to read that")
        return await a.routines.parse(b.text, lambda kind, p: ask(p))

    @r.post("/api/routines")
    @offload
    def routine_create(b: SpecBody):
        res = a.routines.create(b.spec, b.source_text)
        if b.goal_id:
            try:
                a.goals.link(int(b.goal_id), "routine", str(res["id"]))
            except Exception:  # noqa: BLE001
                log.debug("failed to link routine %s to goal %s", res["id"], b.goal_id, exc_info=True)
        return res

    @r.put("/api/routines/{rid}/status")
    @offload
    def routine_status(rid: int, b: StatusBody):
        return a.routines.set_status(rid, b.status)

    @r.post("/api/routines/{rid}/run")
    async def routine_run(rid: int):
        return await a.routines.run(rid)

    @r.post("/api/routines/{rid}/runs/{run_id}/resume")
    async def routine_run_resume(rid: int, run_id: int):
        return await a.routines.resume(rid, run_id)

    @r.get("/api/routines/{rid}/runs")
    @offload
    def routine_runs(rid: int):
        return {"runs": a.routines.runs(rid)}

    @r.delete("/api/routines/{rid}")
    @offload
    def routine_delete(rid: int):
        a.routines.delete(rid)
        return {"deleted": rid}


def _register_inbox_routes(r, a):
    @r.get("/api/inbox")
    @offload
    def inbox(category: str = "", unread: bool = False):
        return {"items": a.inbox.list(category, unread), "counts": a.inbox.counts()}

    @r.get("/api/inbox/counts")
    @offload
    def inbox_counts():
        return a.inbox.counts()

    @r.post("/api/inbox/{iid}/read")
    @offload
    def inbox_read(iid: int):
        a.inbox.mark_read(iid)
        return a.inbox.counts()

    @r.post("/api/inbox/read-all")
    @offload
    def inbox_read_all(category: str = ""):
        a.inbox.mark_read(None, category)
        return a.inbox.counts()

    @r.post("/api/inbox/{iid}/dismiss")
    @offload
    def inbox_dismiss(iid: int):
        a.inbox.dismiss(iid)
        return a.inbox.counts()

    @r.get("/api/inbox/prefs")
    @offload
    def prefs():
        return {**a.inbox.prefs(), "labels": CATEGORIES}

    @r.put("/api/inbox/prefs")
    @offload
    def set_prefs(b: PrefsBody):
        return a.inbox.set_prefs(b.categories, b.quiet_start, b.quiet_end, b.quiet_enabled)

    @r.get("/api/inbox/digest")
    @offload
    def digest(category: str = ""):
        return a.inbox.digest(category)

    @r.get("/api/automation/events")
    @offload
    def events():
        return {"events": a.bus.recent(50)}


def make_automation_api(a, ask=None) -> APIRouter:
    r = APIRouter()
    _register_goal_routes(r, a)
    _register_watch_routes(r, a)
    _register_todo_routes(r, a)
    _register_idea_routes(r, a)
    _register_routine_routes(r, a, ask)
    _register_inbox_routes(r, a)
    return r
