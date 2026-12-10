"""Browser tools for the agent (A-BR4). Registered in the ToolRegistry so policy, taint, review and receipts apply.

Risk is dynamic: clicking "Next" is local, clicking "Send message" is an external write, "Pay now" is financial,
typing into a password field is a credential use, pressing Enter may submit a form. Page content is Untrusted."""
import logging
import os
import time
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from .. import aio
from ..errors import NeedsUser, NotFound, StaleRef, Validation
from ..tools_registry import Risk, Tool, ToolRegistry, Untrusted
from .challenge import challenge_reason
from .snapshot import (
    _UNKNOWN,
    MAX_SEARCH_CHARS,
    classify_click,
    diff_snapshot,
    format_query,
    format_snapshot,
    format_tree,
    is_safe_search_input,
    match_target,
    target_of,
)

log = logging.getLogger("kai.browser.tools")


class Open(BaseModel):
    url: str
    session_id: str | None = None
    isolated: bool = False  # own throwaway context (no shared cookies/logins); for parallel runs


class Sess(BaseModel):
    session_id: str | None = None


class SnapArgs(BaseModel):
    session_id: str | None = None
    mode: Literal["full", "tree", "diff"] = Field(default="full", description="full = controls and page text; tree = controls only, NO page text")
    query: str | None = Field(default=None, max_length=80)   # only elements matching this word (e.g. "search", "add to cart")


class Ref(BaseModel):
    ref: str
    session_id: str | None = None


class Type(BaseModel):
    ref: str
    text: str = Field(max_length=10_000)
    clear: bool = True
    submit: bool = False
    session_id: str | None = None


class Secret(BaseModel):
    ref: str
    handle: str
    submit: bool = False
    session_id: str | None = None


class Press(BaseModel):
    key: str
    session_id: str | None = None


class Select(BaseModel):
    ref: str
    option: str
    session_id: str | None = None


class Drag(BaseModel):
    ref_from: str
    ref_to: str
    session_id: str | None = None


class Upload(BaseModel):
    ref: str
    path: str = Field(max_length=1000)
    session_id: str | None = None


class Shot(BaseModel):
    ref: str | None = None  # element screenshot when given
    session_id: str | None = None


class Look(BaseModel):
    question: str = "what is on this page and what should I click or type next?"
    session_id: str | None = None


class Idle(BaseModel):
    seconds: float = 10
    session_id: str | None = None


class LogArgs(BaseModel):
    limit: int = Field(default=50, ge=1, le=200)
    clear: bool = False
    session_id: str | None = None


class EvalArgs(BaseModel):
    expression: str = Field(min_length=1, max_length=4000)
    session_id: str | None = None


class CookiesGet(BaseModel):
    reveal: bool = False  # values are hidden unless asked for
    session_id: str | None = None


class CookiesSet(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    value: str = Field(max_length=4000)
    domain: str = ""      # only ever the open site; anything else is refused
    path: str = "/"
    session_id: str | None = None


class Scroll(BaseModel):
    dy: int = 600
    session_id: str | None = None


class Find(BaseModel):
    text: str
    session_id: str | None = None


class Wait(BaseModel):
    text: str = ""
    seconds: float = 0
    session_id: str | None = None


class TabOpen(BaseModel):
    url: str = ""
    session_id: str | None = None


class Tab(BaseModel):
    tab_id: str
    session_id: str | None = None


class DialogArgs(BaseModel):
    action: Literal["accept", "dismiss"]
    text: str | None = Field(default=None, max_length=1000)  # answer for a prompt() dialog
    session_id: str | None = None


class Attach(BaseModel):
    cdp_url: str = "http://127.0.0.1:9222"
    url: str = ""


class AskUser(BaseModel):
    reason: str
    kind: str = "other"  # login | 2fa | captcha | payment | choice | other


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def register_browser_tools(reg: ToolRegistry, mgr, vault=None, on_handoff=None, importer=None, vision=None) -> list[str]:
    def sid_of(a: dict) -> str:
        sid = a.get("session_id") or mgr.default_session()
        if not sid:
            raise NotFound("no browser session is open", "Call browser_open first")
        return sid

    def domain(a: dict) -> str:
        try:
            return _host(a["url"]) if a.get("url") else _host(mgr.url_of(sid_of(a)))
        except Exception:  # noqa: BLE001
            return ""

    def imported_floor(a: dict) -> Risk:
        """A site whose cookies were copied from the user's own profile is a real logged-in session: acting on it is
        always an external write (reviewed), whatever the element looks like (X-B8)."""
        try:
            host = _host(mgr.url_of(sid_of(a)))
        except Exception:  # noqa: BLE001
            return Risk.READ
        return Risk.WRITE_EXTERNAL if importer is not None and importer.is_imported(host) else Risk.READ

    def click_risk(a: dict) -> Risk:
        try:
            e = mgr.sessions[sid_of(a)].elements.get(a["ref"], {})
        except Exception:  # noqa: BLE001
            return Risk.WRITE_LOCAL
        kind = classify_click(e.get("role", ""), e.get("name", ""), e.get("type", ""), e["form"] if "form" in e else _UNKNOWN)
        return max(imported_floor(a), {"financial": Risk.FINANCIAL, "external": Risk.WRITE_EXTERNAL}.get(kind, Risk.WRITE_LOCAL))

    def type_risk(a: dict) -> Risk:
        try:
            e = mgr.sessions[sid_of(a)].elements.get(a["ref"], {})
        except Exception:  # noqa: BLE001
            return Risk.WRITE_LOCAL
        if e.get("type") == "password":
            return Risk.CREDENTIAL  # secrets must go through fill_secret, never through the model
        if a.get("submit") and not (is_safe_search_input(e) and len(str(a.get("text") or "")) <= MAX_SEARCH_CHARS):
            return max(imported_floor(a), Risk.WRITE_EXTERNAL)   # submitting anything but a plain same-site GET search
        return max(imported_floor(a), Risk.WRITE_LOCAL)

    def dialog_risk(a: dict) -> Risk:
        """Accepting a confirm/prompt/beforeunload answers a question the page asked (e.g. "delete everything?"): reviewed.
        Dismissing, or accepting a plain alert, changes nothing."""
        if a.get("action") != "accept":
            return Risk.WRITE_LOCAL
        try:
            info = mgr.sessions[sid_of(a)].dialog_info
        except Exception:  # noqa: BLE001
            info = None
        if info is None or info.get("type") == "alert":  # nothing open (the call will say so) or an info-only alert
            return Risk.WRITE_LOCAL
        return Risk.WRITE_EXTERNAL

    def press_risk(a: dict) -> Risk:
        if a.get("key") != "Enter":
            return max(imported_floor(a), Risk.WRITE_LOCAL)
        try:
            focus = mgr.sessions[sid_of(a)].focus
        except Exception:  # noqa: BLE001 - unknown session: Enter stays an external write
            focus = None
        return max(imported_floor(a), Risk.WRITE_LOCAL if is_safe_search_input(focus) else Risk.WRITE_EXTERNAL)

    # ---- what a human sees on a review card (PB-07 / BF-A3): the real target, never a bare ref, never a secret value
    def _short(text, n=80) -> str:
        t = " ".join(str(text or "").split())
        return t if len(t) <= n else t[: n - 1] + "…"

    def _element(a: dict, key: str = "ref") -> dict:
        try:
            return mgr.sessions[sid_of(a)].elements.get(a.get(key)) or {}
        except Exception:  # noqa: BLE001 - no session / no snapshot: describe by ref
            return {}

    def _what(a: dict, key: str = "ref") -> str:
        e = _element(a, key)
        if not e:
            return f"element {a.get(key)}"
        label = _short(e.get("name"), 60)
        return f"{e.get('role') or 'element'} '{label}'" if label else str(e.get("role") or "element")

    def _on(a: dict) -> str:
        h = domain(a)
        return f" on {h}" if h else ""

    def preview_click(a: dict) -> str:
        return f"Click {_what(a)}{_on(a)}"

    def preview_hover(a: dict) -> str:
        return f"Hover over {_what(a)}{_on(a)}"

    def preview_type(a: dict) -> str:
        if _element(a).get("type") == "password":
            return f"Type a password into {_what(a)}{_on(a)} (value hidden)"
        return f"Type '{_short(a.get('text'))}' into {_what(a)}{_on(a)}" + (" and submit" if a.get("submit") else "")

    def preview_press(a: dict) -> str:
        try:
            focus = mgr.sessions[sid_of(a)].focus
        except Exception:  # noqa: BLE001
            focus = None
        where = (f"focus is on {focus.get('role') or 'element'} '{_short(focus.get('name'), 60)}'" if focus
                 else "nothing in particular is focused")
        return f"Press {a.get('key')} ({where}){_on(a)}"

    def preview_select(a: dict) -> str:
        return f"Choose '{_short(a.get('option'), 60)}' in {_what(a)}{_on(a)}"

    def preview_drag(a: dict) -> str:
        return f"Drag {_what(a, 'ref_from')} onto {_what(a, 'ref_to')}{_on(a)}"

    def preview_upload(a: dict) -> str:
        return f"Upload '{os.path.basename(str(a.get('path') or ''))}' into {_what(a)}{_on(a)}"

    def preview_secret(a: dict) -> str:
        return f"Fill saved secret '{_short(a.get('handle'), 40)}' into {_what(a)}{_on(a)}"

    def target_for(a: dict) -> dict:
        """Facts that identify the element(s) an action points at, stored with the review (PB-12)."""
        out: dict = {}
        for key in ("ref", "ref_from", "ref_to"):
            e = _element(a, key) if a.get(key) else {}
            if e:
                out[key] = target_of(e, domain(a))
        if out:
            out["_domain"] = domain(a)
        return out

    async def rebind(a: dict, target: dict) -> dict:
        """An approved action runs against the page as it is NOW. Refs still alive are kept; a dead ref is re-found by role + name
        (+ heading) only when exactly one element matches, on the same site; otherwise STALE_REF and nothing runs."""
        sid = sid_of(a)
        host = target.get("_domain")
        if host and domain(a) != host:
            raise StaleRef(f"the page moved from {host} to {domain(a)} while the approval waited - nothing was done. "
                           "Take a fresh browser_snapshot and propose the action again",
                           "Take a fresh browser_snapshot and propose the action again")
        out, snap = dict(a), None
        for key, t in target.items():
            if key.startswith("_") or not a.get(key):
                continue
            if await mgr.ref_check(sid, a[key]) == "ok":
                continue
            snap = snap or await mgr.snapshot(sid)
            el, why = match_target(snap["elements"], t, domain(a))
            if el is None:
                raise StaleRef(f"the {t.get('role')} '{t.get('name')}' you approved is no longer there ({why}) - nothing was done. "
                               "Take a fresh browser_snapshot and propose the action again",
                               "Take a fresh browser_snapshot and propose the action again")
            out[key] = el["ref"]
        return out

    async def check_ref(a: dict) -> dict:
        """Runs before risk classification/review (Tool.prepare_fn): a ref that names nothing current must not burn a human
        approval on an action that is guaranteed to fail (or, worse, act on a different element). Checks the cache AND the
        live page: a ref from before a navigation, a hallucinated ref, or an element a re-render removed all fail here with
        STALE_REF and tell the model to re-snapshot."""
        try:
            sid = sid_of(a)
            mgr.sessions[sid]
        except Exception:  # noqa: BLE001 - no/unknown session: let the real call raise its own clear error
            return a
        ref = a.get("ref")
        state = await mgr.ref_check(sid, ref)
        if state == "ok":
            return a
        why = {"page_changed": "the page changed since your last snapshot",
               "unknown": "it is not in the latest snapshot",
               "gone": "the page re-rendered and the element left it"}[state]
        raise StaleRef(f"no element with ref '{ref}' on the current page ({why}) - refs go stale after the page changes. "
                       "Take a fresh browser_snapshot and use one of its [eN] refs",
                       "Take a fresh browser_snapshot and use one of its [eN] refs")

    def _guard_challenge(url, title, text=""):
        m = challenge_reason(url, title, text)
        if m:
            raise NeedsUser(f"This looks like a bot-verification page ({m}); I don't solve those.",
                            "Solve it in the browser (Take control), then say Done")

    # ---- READ
    @aio.dual
    async def open_(url, session_id=None, isolated=False):
        """A model asked to reuse its open session (the prompt tells it to) will still sometimes just omit
        session_id out of habit - that must not silently spawn a new one and burn a session slot. If it didn't say
        which session, and one is already open, go there instead of starting a fresh one."""
        sid = session_id or (None if isolated else mgr.default_session())
        r = await (mgr.open(url, session_id=sid) if sid else mgr.open(url, isolated=isolated))
        _guard_challenge(r["url"], r["title"])
        return Untrusted("browser", f"Opened session {r['id']}: {r['title']} ({r['url']})")

    def _dialog_note(sid):
        """Prefix for observations: an open dialog (the page is frozen) or dialogs we had to dismiss. Reported once."""
        st = mgr.dialog_state(sid)
        lines = [f"[{r}]" for r in st["reports"]]
        if st["open"]:
            d = st["open"]
            lines.append(f"A {d['type']} dialog is open: {d['message']!r}. The page is blocked until you call "
                         "browser_dialog(action='accept'|'dismiss').")
        return "\n".join(lines), bool(st["open"])

    @aio.dual
    async def dialog(action, text=None, session_id=None):
        r = await mgr.dialog(sid_of({"session_id": session_id}), action, text)
        return Untrusted("browser", f"{action}ed the {r['dialog']['type']} dialog" if r["dialog"] else action)

    @aio.dual
    async def snapshot(session_id=None, mode="full", query=None):
        sid = sid_of({"session_id": session_id})
        note, blocked = _dialog_note(sid)
        if blocked:
            return Untrusted("browser", note)
        snap = await mgr.snapshot(sid)
        _guard_challenge(snap["url"], snap["title"], snap.get("text", ""))
        pre = note + "\n" if note else ""
        if query and query.strip():
            return Untrusted("browser", pre + format_query(snap, query))
        if mode == "tree":
            return Untrusted("browser", pre + format_tree(snap))
        if mode == "diff":
            return Untrusted("browser", pre + diff_snapshot(mgr.sessions[sid].prev_snap, snap))
        # small models have small context windows: show the first 80 elements and 2500 characters of text
        return Untrusted("browser", pre + format_snapshot(snap, max_text=2500, max_elements=80))

    @aio.dual
    async def read(session_id=None):
        sid = sid_of({"session_id": session_id})
        note, blocked = _dialog_note(sid)
        if blocked:
            return Untrusted("browser", note)
        r = await mgr.read(sid)
        _guard_challenge(r["url"], r["title"], r["text"])
        return Untrusted("browser", f"{r['title']} — {r['url']}\n{r['text'][:12000]}")

    @aio.dual
    async def find(text, session_id=None):
        hits = await mgr.find_text(sid_of({"session_id": session_id}), text)
        return Untrusted("browser", "\n".join(hits) if hits else "no matches")

    @aio.dual
    async def scroll(dy=600, session_id=None):
        await mgr.scroll(sid_of({"session_id": session_id}), dy)
        return f"scrolled {dy}"

    @aio.dual
    async def hover(ref, session_id=None):
        await mgr.hover(sid_of({"session_id": session_id}), ref)
        return f"hovering {ref}"

    def _history_tool(how):
        @aio.dual
        async def go(session_id=None):
            r = await mgr.history(sid_of({"session_id": session_id}), how)
            if r.get("note"):
                return r["note"]
            _guard_challenge(r["url"], r["title"])
            return Untrusted("browser", f"{how}: now at {r['title']} ({r['url']})")
        return go

    def _tab_line(t):
        return f"[{t['tab_id']}]{' *' if t['active'] else ''} {t['title']} ({t['url']})"

    @aio.dual
    async def tabs_list(session_id=None):
        tabs = await mgr.tabs(sid_of({"session_id": session_id}))
        return Untrusted("browser", "\n".join(_tab_line(t) for t in tabs) + "\n(* = active tab)")

    @aio.dual
    async def tab_new(url="", session_id=None):
        t = await mgr.tab_new(sid_of({"session_id": session_id}), url)
        _guard_challenge(t["url"], t["title"])
        return Untrusted("browser", "opened " + _tab_line(t))

    @aio.dual
    async def tab_switch(tab_id, session_id=None):
        t = await mgr.tab_switch(sid_of({"session_id": session_id}), tab_id)
        return Untrusted("browser", "switched to " + _tab_line(t))

    @aio.dual
    async def tab_close(tab_id, session_id=None):
        r = await mgr.tab_close(sid_of({"session_id": session_id}), tab_id)
        return f"closed {tab_id}; active tab is {r['active']}"

    @aio.dual
    async def screenshot(ref=None, session_id=None):
        sid = sid_of({"session_id": session_id})
        png = await (mgr.element_screenshot(sid, ref) if ref else mgr.screenshot(sid))
        d = mgr.root / "screens"
        p = d / f"{int(time.time() * 1000)}.png"

        def save():
            d.mkdir(exist_ok=True)
            p.write_bytes(png)
        await aio.run_blocking(save)
        return f"screenshot saved: {p} ({len(png)} bytes)"

    @aio.dual
    async def look_at_page(question="", session_id=None):
        return await vision.look(sid_of({"session_id": session_id}), question)

    # ---- interact
    @aio.dual
    async def click(ref, session_id=None):
        r = await mgr.click(sid_of({"session_id": session_id}), ref)
        if r.get("dialog"):
            return Untrusted("browser", f"clicked {ref}; a {r['dialog']['type']} dialog opened: {r['dialog']['message']!r}. "
                             "Answer it with browser_dialog(action='accept'|'dismiss').")
        if r["navigated"]:
            _guard_challenge(r["url"], r["title"])
        return Untrusted("browser", f"clicked {ref}; now at {r['title']} ({r['url']})" + (" [navigated]" if r["navigated"] else ""))

    @aio.dual
    async def drag(ref_from, ref_to, session_id=None):
        await mgr.drag(sid_of({"session_id": session_id}), ref_from, ref_to)
        return f"dragged {ref_from} onto {ref_to}"

    @aio.dual
    async def upload(ref, path, session_id=None):
        r = await mgr.upload(sid_of({"session_id": session_id}), ref, path)
        return f"uploaded {r['uploaded']} into {ref}"

    @aio.dual
    async def wait_idle(seconds=10, session_id=None):
        r = await mgr.wait_idle(sid_of({"session_id": session_id}), seconds)
        return "network idle" if r["idle"] else "network still busy after the wait"

    def _log_tool(which):
        @aio.dual
        async def log_(limit=50, clear=False, session_id=None):
            rows = mgr.logs(sid_of({"session_id": session_id}), which, limit, clear)
            return Untrusted("browser", "\n".join(rows) if rows else f"no {which} messages recorded")
        return log_

    @aio.dual
    async def evaluate_js(expression, session_id=None):
        return Untrusted("browser", await mgr.evaluate(sid_of({"session_id": session_id}), expression))

    @aio.dual
    async def cookies_get(reveal=False, session_id=None):
        rows = await mgr.cookies(sid_of({"session_id": session_id}))
        lines = [f"{c['name']}={c['value'] if reveal else '[hidden]'} domain={c['domain']} path={c['path']} "
                 f"secure={c.get('secure')} httpOnly={c.get('httpOnly')} expires={c.get('expires')}" for c in rows]
        return Untrusted("browser", "\n".join(lines) or "no cookies for this site")

    @aio.dual
    async def cookies_set(name, value, domain="", path="/", session_id=None):
        r = await mgr.set_cookie(sid_of({"session_id": session_id}), name, value, domain, path)
        return f"cookie {r['set']} set for {r['host']}"

    @aio.dual
    async def pdf_export(session_id=None):
        data = await mgr.pdf(sid_of({"session_id": session_id}))
        d = mgr.root / "pdfs"
        p = d / f"{int(time.time() * 1000)}.pdf"

        def save():
            d.mkdir(exist_ok=True)
            p.write_bytes(data)
        await aio.run_blocking(save)
        return f"pdf saved: {p} ({len(data)} bytes)"

    @aio.dual
    async def type_(ref, text, clear=True, submit=False, session_id=None):
        await mgr.type(sid_of({"session_id": session_id}), ref, text, clear=clear, submit=submit)
        return f"typed {len(text)} characters into {ref}"

    @aio.dual
    async def press(key, session_id=None):
        await mgr.press(sid_of({"session_id": session_id}), key)
        return f"pressed {key}"

    @aio.dual
    async def select(ref, option, session_id=None):
        await mgr.select(sid_of({"session_id": session_id}), ref, option)
        return f"selected {option}"

    @aio.dual
    async def wait(text="", seconds=0, session_id=None):
        r = await mgr.wait_for(sid_of({"session_id": session_id}), text, seconds)
        return str(r)

    @aio.dual
    async def fill_secret(ref, handle, submit=False, session_id=None):
        if vault is None:
            raise Validation("no vault configured")
        value = vault.reveal(handle)   # value stays inside this function: never returned, logged or sent to the model
        sid = sid_of({"session_id": session_id})
        mgr.mark_sensitive(sid)  # replay frames are dropped from now until the next navigation (X-B6)
        await mgr.type(sid, ref, value, submit=submit)
        return f"filled {ref} from secret {handle}"

    @aio.dual
    async def download(session_id=None):
        r = await mgr.collect_downloads(sid_of({"session_id": session_id}))
        return f"saved {len(r['files'])} file(s): " + ", ".join(f['name'] for f in r["files"]) + \
            (f"; rejected {[(f['name'], f['code']) for f in r['failures']]}" if r["failures"] else "")

    @aio.dual
    async def close(session_id=None):
        await mgr.close(sid_of({"session_id": session_id}))
        return "closed"

    @aio.dual
    async def attach(cdp_url="http://127.0.0.1:9222", url=""):
        r = await mgr.attach(cdp_url, url)
        return Untrusted("browser", f"Attached to your browser in a new tab. Session {r['id']}: {r['title']} ({r['url']})")

    async def check_refs(a: dict) -> dict:
        for k in ("ref_from", "ref_to"):
            await check_ref({**a, "ref": a.get(k)})
        return a

    def ask_user(reason, kind="other"):
        if on_handoff:
            on_handoff(reason, kind)
        raise NeedsUser(reason, "The user must act in the browser, then say Done")

    T = Tool
    tools = [
        T("browser_open", "Open a public web page in a persistent browser session.", Open, Risk.READ, open_,
          untrusted_output=True, domain_fn=domain),
        T("browser_snapshot", "List the clickable/typeable elements (with refs like e12) and visible text of the current page. "
          "mode='tree' is a compact refs-only list (cheaper); mode='diff' shows only what changed since the last snapshot.",
          SnapArgs, Risk.READ, snapshot, untrusted_output=True, domain_fn=domain),
        T("browser_read", "Read the visible text of the current page.", Sess, Risk.READ, read, untrusted_output=True,
          domain_fn=domain),
        T("browser_find", "Find text on the current page.", Find, Risk.READ, find, untrusted_output=True),
        T("browser_scroll", "Scroll the page by dy pixels (positive = down).", Scroll, Risk.READ, scroll),
        T("browser_screenshot", "Save a screenshot of the current page (or of one element when ref is given) and return its path.", Shot, Risk.READ, screenshot),
        T("look_at_page", "LOOK at the page (a screenshot read by a vision model) and get what is visible and where to click or type. "
          "Use when a snapshot is blank or unclear, a popup may be in the way, or before a risky click. Costs money: not every step.",
          Look, Risk.READ, look_at_page, untrusted_output=True, domain_fn=domain),
        T("browser_hover", "Move the pointer over an element by ref (opens menus/tooltips). Take a new snapshot after.",
          Ref, Risk.READ, hover, domain_fn=domain, prepare_fn=check_ref, preview_fn=preview_hover),
        T("browser_back", "Go back one page in the browser history.", Sess, Risk.READ, _history_tool("back"),
          untrusted_output=True, domain_fn=domain),
        T("browser_forward", "Go forward one page in the browser history.", Sess, Risk.READ, _history_tool("forward"),
          untrusted_output=True, domain_fn=domain),
        T("browser_reload", "Reload the current page.", Sess, Risk.READ, _history_tool("reload"), untrusted_output=True,
          domain_fn=domain),
        T("browser_tabs_list", "List the tabs of the browser session (popups and new-tab links appear here).", Sess,
          Risk.READ, tabs_list, untrusted_output=True),
        T("browser_tab_new", "Open a new tab (optionally at a URL) and make it active.", TabOpen, Risk.READ, tab_new,
          untrusted_output=True, domain_fn=domain),
        T("browser_tab_switch", "Make a tab the active one by its tab id.", Tab, Risk.READ, tab_switch,
          untrusted_output=True, domain_fn=domain),
        T("browser_tab_close", "Close a tab by its tab id (the last tab cannot be closed).", Tab, Risk.WRITE_LOCAL,
          tab_close, domain_fn=domain),
        T("browser_dialog", "Accept or dismiss the open JavaScript dialog (alert/confirm/prompt); text answers a prompt.",
          DialogArgs, Risk.WRITE_LOCAL, dialog, risk_fn=dialog_risk,
          domain_fn=domain),
        T("browser_click", "Click an element by ref from the latest snapshot.", Ref, Risk.WRITE_LOCAL, click,
          tags=("interact",), risk_fn=click_risk, domain_fn=domain, untrusted_output=True, prepare_fn=check_ref,
          preview_fn=preview_click, target_fn=target_for, rebind_fn=rebind),
        T("browser_type", "Type text into an element by ref (never use for passwords: use browser_fill_secret).", Type,
          Risk.WRITE_LOCAL, type_, tags=("interact",), risk_fn=type_risk, domain_fn=domain, prepare_fn=check_ref,
          preview_fn=preview_type, target_fn=target_for, rebind_fn=rebind),
        T("browser_drag", "Drag one element onto another (both by ref from the latest snapshot).", Drag, Risk.WRITE_LOCAL, drag,
          tags=("interact",), domain_fn=domain, prepare_fn=check_refs, preview_fn=preview_drag, target_fn=target_for, rebind_fn=rebind),
        T("browser_upload", "Put a file from the Documents/downloads folders into a file input (by ref).", Upload, Risk.WRITE_LOCAL,
          upload, tags=("interact",), domain_fn=domain, prepare_fn=check_ref, preview_fn=preview_upload, target_fn=target_for, rebind_fn=rebind),
        T("browser_wait_idle", "Wait until the page's network activity goes quiet (max 30 s).", Idle, Risk.READ, wait_idle,
          domain_fn=domain),
        T("browser_pdf_export", "Save the current page as a PDF and return its path.", Sess, Risk.READ, pdf_export, domain_fn=domain),
        T("browser_console_log", "Recent browser console messages (newest last; secrets redacted).", LogArgs, Risk.READ,
          _log_tool("console"), untrusted_output=True, domain_fn=domain),
        T("browser_network_log", "Recent network requests with status (urls redacted, no headers).", LogArgs, Risk.READ,
          _log_tool("network"), untrusted_output=True, domain_fn=domain),
        T("browser_evaluate_js", "HIGH RISK: run JavaScript in the page and return the JSON result. Denied unless the user "
          "granted 'script' for this site; always reviewed.", EvalArgs, Risk.DESTRUCTIVE, evaluate_js, tags=("script",),
          domain_fn=domain, untrusted_output=True),
        T("browser_cookies_get", "HIGH RISK: list the open site's cookies (values hidden unless reveal=true). Denied unless "
          "the user granted 'cookies' for this site.", CookiesGet, Risk.CREDENTIAL, cookies_get, tags=("cookies",),
          domain_fn=domain, untrusted_output=True),
        T("browser_cookies_set", "HIGH RISK: set a cookie on the open site. Denied unless the user granted 'cookies' for "
          "this site.", CookiesSet, Risk.CREDENTIAL, cookies_set, tags=("cookies",), domain_fn=domain),
        T("browser_press", "Press a key (Enter, Tab, Escape, arrows, ...).", Press, Risk.WRITE_LOCAL, press,
          tags=("interact",), risk_fn=press_risk, domain_fn=domain, preview_fn=preview_press),
        T("browser_select", "Choose an option in a dropdown by ref.", Select, Risk.WRITE_LOCAL, select,
          tags=("interact",), risk_fn=lambda a: max(imported_floor(a), Risk.WRITE_LOCAL), domain_fn=domain, prepare_fn=check_ref,
          preview_fn=preview_select, target_fn=target_for, rebind_fn=rebind),
        T("browser_wait", "Wait for text to appear or for some seconds (max 10).", Wait, Risk.WRITE_LOCAL, wait,
          tags=("interact",), domain_fn=domain),
        T("browser_fill_secret", "Type a saved secret (by vault handle) into a field without revealing it.", Secret,
          Risk.CREDENTIAL, fill_secret, tags=("login",), domain_fn=domain, prepare_fn=check_ref, preview_fn=preview_secret, target_fn=target_for, rebind_fn=rebind),
        T("browser_download", "Save files the page just downloaded into Documents.", Sess, Risk.WRITE_LOCAL, download),
        T("browser_close", "Close a browser session (profile and logins are kept).", Sess, Risk.WRITE_LOCAL, close),
        T("browser_attach", "Use the user's own logged-in Chrome/Edge (needs its debugging port) in a new tab.", Attach,
          Risk.CREDENTIAL, attach, untrusted_output=True),
        T("request_user", "Ask the user to act (login, 2FA, captcha, payment, a choice) and wait.", AskUser, Risk.READ, ask_user),
    ]
    probes = {"browser_pdf_export": (lambda: bool(mgr.headless), "PDF export needs a headless browser"),
              "look_at_page": ((lambda: vision is not None and vision.available()[0]),
                               "looking at screenshots needs the Claude CLI (signed in)")}
    for t in tools:
        probe, why = probes.get(t.name, (None, ""))
        reg.register(t, replace=True, probe=probe, degraded_reason=why)
    return [t.name for t in tools if reg.has(t.name)]
