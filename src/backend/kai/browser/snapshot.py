"""Structured page perception (A-BR3): interactive elements with stable refs (e1, e2, ...) + visible text.

Runs as injected JS (open shadow roots and same-origin iframes included). Refs survive re-renders because the
element -> id mapping is a WeakMap. Actions resolve a ref to viewport coordinates, so shadow DOM and iframes work."""
import json
import re
from urllib.parse import urlparse

JS_SNAPSHOT = r"""
(base) => {
  const S = (window.__kk = window.__kk || { next: 1, ids: new WeakMap(), els: new Map() });
  // refs are unique for the whole browser session: a new document must not hand out numbers an older page already used
  if (base && S.next < base) S.next = base;
  const SEL = 'a[href],button,input:not([type=hidden]),select,textarea,summary,[role=button],[role=link],[role=checkbox],' +
    '[role=radio],[role=tab],[role=menuitem],[role=switch],[role=combobox],[role=textbox],[role=option],' +
    '[contenteditable=""],[contenteditable=true],[tabindex]:not([tabindex="-1"]),[onclick]';
  const out = [], texts = [];
  const vis = (el, win) => {
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return false;
    const cs = win.getComputedStyle(el);
    return cs.visibility !== 'hidden' && cs.display !== 'none' && cs.opacity !== '0';
  };
  const txt = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const nameOf = (el, doc) => {
    let n = el.getAttribute('aria-label');
    if (!n) {
      const lb = el.getAttribute('aria-labelledby');
      if (lb) n = lb.split(/\s+/).map(i => { const e = doc.getElementById(i); return e ? e.textContent : ''; }).join(' ');
    }
    if (!n && el.id) { const l = doc.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) n = l.textContent; }
    if (!n && el.closest) { const l = el.closest('label'); if (l) n = l.textContent; }
    if (!n) n = el.getAttribute('alt') || el.getAttribute('title') || el.getAttribute('placeholder');
    if (!n && el.tagName === 'INPUT' && ['submit', 'button', 'reset'].includes(el.type)) n = el.value;
    if (!n) n = el.innerText || el.textContent;
    return txt(n).slice(0, 120);
  };
  const roleOf = (el) => {
    const r = el.getAttribute('role');
    if (r) return r;
    const t = el.tagName.toLowerCase();
    if (t === 'a') return 'link';
    if (t === 'button' || t === 'summary') return 'button';
    if (t === 'select') return 'combobox';
    if (t === 'textarea') return 'textbox';
    if (t === 'input') {
      const ty = (el.type || 'text').toLowerCase();
      if (ty === 'checkbox') return 'checkbox';
      if (ty === 'radio') return 'radio';
      if (['submit', 'button', 'reset', 'image'].includes(ty)) return 'button';
      return 'textbox';
    }
    return el.isContentEditable ? 'textbox' : 'generic';
  };
  // PB-10: facts the risk classifier needs to tell a plain same-site GET search from anything that merely looks like one
  const SEARCHISH = /(^|[^a-z])(search|query|keywords?)([^a-z]|$)/i;
  const NOT_TEXT = ['password', 'file', 'hidden', 'checkbox', 'radio', 'submit', 'button', 'image', 'reset', 'email', 'tel', 'number', 'date'];
  const searchish = (el) => {
    const r = el.getAttribute('role'), t = el.tagName;
    if (!(t === 'INPUT' || t === 'TEXTAREA' || r === 'searchbox' || r === 'combobox' || r === 'textbox')) return false;
    const ty = (el.type || '').toLowerCase();
    if (NOT_TEXT.includes(ty)) return false;
    if (ty === 'search' || r === 'searchbox') return true;
    const nm = el.getAttribute('name') || '';
    return nm === 'q' || nm === 's' || SEARCHISH.test([el.getAttribute('aria-label'), el.getAttribute('placeholder'), nm, el.id].join(' '));
  };
  const formInfo = (el) => {
    const f = el.form || (el.closest && el.closest('form'));
    if (!f) return null;
    // The button that submits can override the form's destination and method (formaction / formmethod): a text box is submitted by the
    // form's FIRST submit button, a button submits itself. Judge the form as it will really send.
    const btn = (el.matches && el.matches('button,input[type=submit],input[type=image]')) ? el
      : f.querySelector('button:not([type]),button[type=submit],input[type=submit],input[type=image]');
    const actionAttr = (btn && btn.getAttribute('formaction')) || f.getAttribute('action');
    const methodAttr = (btn && btn.getAttribute('formmethod')) || f.getAttribute('method');
    let same = false;
    try {
      const u = new URL(actionAttr || location.href, location.href);
      same = (u.protocol === 'http:' || u.protocol === 'https:') && u.origin === location.origin;
    } catch (e) { /* unparsable action: not same-origin */ }
    const fields = Array.from(f.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=image]):not([type=reset]),textarea,select'));
    const sensitive = !!f.querySelector('input[type=password],input[type=file],textarea,input[autocomplete^="cc-"],input[name*="card" i],input[name*="cvv" i]');
    const searchForm = !!(f.getAttribute('role') === 'search' || f.closest('[role=search],search') || fields.some(searchish));
    return { method: (methodAttr || 'get').toLowerCase(), same_origin: same, sensitive, search: searchForm && fields.length <= 4 };
  };
  const offset = (win) => {
    let x = 0, y = 0, w = win;
    while (w !== w.top && w.frameElement) { const r = w.frameElement.getBoundingClientRect(); x += r.left; y += r.top; w = w.parent; }
    return [x, y];
  };
  let lastHeading = '';   // PB-11: nearest heading above an element, to tell two same-named controls apart
  const walk = (root, doc, win) => {
    let els;
    try { els = root.querySelectorAll('*'); } catch (e) { return; }
    for (const el of els) {
      if (/^H[1-6]$/.test(el.tagName)) lastHeading = txt(el.textContent).slice(0, 60);
      if (el.shadowRoot) walk(el.shadowRoot, doc, win);
      if (el.tagName === 'IFRAME') {
        try { const d = el.contentDocument; if (d && d.body) { texts.push(d.body.innerText); walk(d, d, el.contentWindow); } } catch (e) { /* cross-origin */ }
      }
      if (!el.matches(SEL) || !vis(el, win)) continue;
      let id = S.ids.get(el);
      if (!id) { id = 'e' + S.next++; S.ids.set(el, id); }
      S.els.set(id, el);
      const r = el.getBoundingClientRect(), [ox, oy] = offset(win);
      const role = roleOf(el);
      out.push({ ref: id, role, name: nameOf(el, doc), tag: el.tagName.toLowerCase(), type: el.type || '',
        value: (el.value !== undefined && role !== 'button') ? String(el.value).slice(0, 200) : '',
        checked: !!el.checked, disabled: !!el.disabled, href: el.tagName === 'A' ? el.getAttribute('href') : '',
        search: searchish(el), form: formInfo(el), near: lastHeading,
        frame: win === window ? '' : (() => { try { return win.location.pathname || 'iframe'; } catch (e) { return 'iframe'; } })(),
        x: Math.round(r.left + ox), y: Math.round(r.top + oy), w: Math.round(r.width), h: Math.round(r.height) });
    }
    if (root.host) texts.push(root.textContent);
  };
  walk(document, document, window);
  const seen = new Map(), total = new Map();
  for (const e of out) { const k = e.role + '\u0000' + e.name; total.set(k, (total.get(k) || 0) + 1); }
  for (const e of out) { const k = e.role + '\u0000' + e.name; e.ordinal = seen.get(k) || 0; seen.set(k, e.ordinal + 1); e.count = total.get(k); }
  for (const [k, el] of Array.from(S.els)) if (!el.isConnected) S.els.delete(k);
  const body = document.body ? document.body.innerText : '';
  return { url: location.href, title: document.title, text: [body, ...texts].join('\n'),
           elements: out.slice(0, 400), truncated_elements: out.length > 400,
           scroll: { y: Math.round(window.scrollY), h: document.documentElement.scrollHeight, vh: window.innerHeight },
           next: S.next };
}
"""

JS_ALIVE = r"""
(ref) => { const S = window.__kk; const el = S && S.els.get(ref); return !!(el && el.isConnected); }
"""

JS_RECT = r"""
(ref) => {
  const S = window.__kk; const el = S && S.els.get(ref);
  if (!el || !el.isConnected) return null;
  el.scrollIntoView({ block: 'center', inline: 'center' });
  const r = el.getBoundingClientRect(); let x = r.left, y = r.top, w = el.ownerDocument.defaultView;
  while (w !== w.top && w.frameElement) { const f = w.frameElement.getBoundingClientRect(); x += f.left; y += f.top; w = w.parent; }
  return { x: x + r.width / 2, y: y + r.height / 2, tag: el.tagName.toLowerCase(), type: el.type || '' };
}
"""

JS_SCROLL_Y = "() => Math.round(window.scrollY)"
JS_CAN_SCROLL = """
(dy) => { const e = document.documentElement; return dy > 0 ? window.scrollY + window.innerHeight < e.scrollHeight - 1 : window.scrollY > 0; }
"""

JS_SET_SELECT = r"""
([ref, option]) => {
  const el = window.__kk.els.get(ref); if (!el || el.tagName !== 'SELECT') return false;
  const o = Array.from(el.options).find(o => o.value === option || o.text.trim() === option);
  if (!o) return false;
  el.value = o.value; el.dispatchEvent(new Event('input', { bubbles: true })); el.dispatchEvent(new Event('change', { bubbles: true }));
  return true;
}
"""

JS_FOCUS_CLEAR = r"""
([ref, clear]) => {
  const el = window.__kk.els.get(ref); if (!el) return false;
  el.focus();
  if (clear && 'value' in el) { el.value = ''; el.dispatchEvent(new Event('input', { bubbles: true })); }
  return true;
}
"""


_REJECT = re.compile(r"\b(reject|decline|deny|refuse)\b|only (necessary|essential)|necessary only|essential\b.*\bonly|continue without|no,? thanks", re.I)
_ACCEPT = re.compile(r"\b(accept|agree|allow all|got it)\b", re.I)
_CLOSE = re.compile(r"^\s*(close|dismiss|×|x)\s*$", re.I)
_COOKIE_TEXT = re.compile(r"\bcookies?\b|\bconsent\b", re.I)


def consent_hint(snap: dict) -> str | None:
    """A cookie/consent banner is a common reason a small model gets stuck. When one is open, say so and point at the least invasive
    way out (reject / only necessary / close). It never points at an accept button: tracking is not accepted on the user's behalf."""
    clickable = [e for e in snap["elements"] if e.get("role") in ("button", "link")]
    reject = next((e for e in clickable if _REJECT.search(e.get("name") or "")), None)
    accept = next((e for e in clickable if _ACCEPT.search(e.get("name") or "")), None)
    talks = bool(_COOKIE_TEXT.search((snap.get("text") or "")[:3000]))
    way_out = reject if reject and (accept or talks) else (next((e for e in clickable if _CLOSE.match(e.get("name") or "")), None) if accept and talks else None)
    if way_out is not None:
        return (f"BANNER: a cookie/consent banner is open. Dismiss it with [{way_out['ref']}] {way_out['role']} \"{way_out['name']}\" "
                "(never accept tracking).")
    if accept and talks:
        return "BANNER: a cookie banner has no reject option. If it blocks the page use request_user; never accept tracking."
    return None


BLANK_NOTE = ("NOTE: the page looks empty (no title, no controls, no text): it may still be loading, be blocked, or be a bot check. "
              "Try browser_wait once, then browser_snapshot; if it stays empty use request_user.")
MAX_LANDMARKS = 12


def _landmark(e: dict) -> bool:
    """Controls a task almost always needs: a search box, or the submit button of a search form."""
    form = e.get("form") or {}
    return bool(e.get("search")) or (e.get("role") == "button" and bool(form.get("search")) and form.get("method") == "get")


def prioritize(snap: dict, limit: int) -> tuple[list[dict], int]:
    """Which elements to show when there are more than `limit`: search controls first (they sit at the end of long pages), then what
    is on screen, then the rest in page order. The result is returned in page order. Returns (shown, hidden_count)."""
    els = snap["elements"]
    if len(els) <= limit:
        return els, 0
    vh = (snap.get("scroll") or {}).get("vh") or 800
    chosen: list[int] = [i for i, e in enumerate(els) if _landmark(e)][:min(MAX_LANDMARKS, limit)]
    taken = set(chosen)
    for want in (lambda e: 0 <= e.get("y", -1) < vh, lambda e: True):   # on screen first, then everything else
        for i, e in enumerate(els):
            if len(chosen) >= limit:
                break
            if i not in taken and want(e):
                chosen.append(i)
                taken.add(i)
    shown = [els[i] for i in sorted(chosen)]
    return shown, len(els) - len(shown)


def format_query(snap: dict, query: str, limit: int = 20) -> str:
    """Only the elements that match `query` (name, role, heading above, or what it is: "search" finds search boxes and their button),
    best first: exact name, then name starts with it, then contains it."""
    q = " ".join(str(query or "").split()).lower()
    scored: list[tuple[int, int, dict]] = []
    for i, e in enumerate(snap["elements"]):
        name = " ".join(str(e.get("name") or "").split()).lower()
        if q == name:
            rank = 0
        elif name.startswith(q):
            rank = 1
        elif q in name:
            rank = 2
        elif q in str(e.get("role") or "").lower() or q in str(e.get("near") or "").lower() or (q == "search" and _landmark(e)):
            rank = 3
        else:
            continue
        scored.append((rank, i, e))
    scored.sort(key=lambda t: (t[0], t[1]))
    head = f"URL: {snap['url']}\nTITLE: {snap['title']}"
    if not scored:
        return head + f"\nno element matches '{q}' among the {len(snap['elements'])} on this page (try browser_read, a different word, or scroll)"
    lines = [_full_line(e) for _, _, e in scored[:limit]]
    more = f" (showing the best {limit})" if len(scored) > limit else ""
    return head + f"\n{len(scored)} matches for '{q}'{more}:\n" + "\n".join(lines)


def _full_line(e: dict) -> str:
    bits = [f"[{e['ref']}] {e['role']} \"{e['name']}\""]
    if e.get("value"):
        bits.append(f"value={json.dumps(e['value'])}")
    if e.get("role") in ("checkbox", "radio"):
        bits.append("checked" if e.get("checked") else "unchecked")
    if e.get("disabled"):
        bits.append("disabled")
    if e.get("href"):
        bits.append(f"href={e['href'][:100]}")
    return " ".join(bits)


def format_snapshot(snap: dict, max_text=6000, max_elements=400) -> str:
    """Compact text the model reads. Elements first (what it can act on), then visible page text."""
    lines = [f"URL: {snap['url']}", f"TITLE: {snap['title']}",
             f"SCROLL: {snap['scroll']['y']}/{snap['scroll']['h']} (viewport {snap['scroll']['vh']})"]
    if hint := consent_hint(snap):
        lines.append(hint)
    if snap.get("blank"):
        lines.append(BLANK_NOTE)
    lines.append("ELEMENTS:")
    shown, hidden = prioritize(snap, max_elements)
    for e in shown:
        bits = [f"[{e['ref']}] {e['role']} \"{e['name']}\""]
        if e["value"]:
            bits.append(f"value={json.dumps(e['value'])}")
        if e["role"] in ("checkbox", "radio"):
            bits.append("checked" if e["checked"] else "unchecked")
        if e["disabled"]:
            bits.append("disabled")
        if e["href"]:
            bits.append(f"href={e['href'][:100]}")
        lines.append(" ".join(bits))
    if hidden:
        lines.append(f"... {hidden} more elements not shown (scroll, browser_snapshot with query=\"<word>\", or browser_find)")
    if not snap["elements"]:
        lines.append("(none)")
    text = (snap["text"] or "").strip()
    lines += ["TEXT:", text[:max_text] + (" …[truncated]" if len(text) > max_text else "")]
    return "\n".join(lines)


def _el_line(e: dict) -> str:
    bits = [f"[{e['ref']}] {e['role']} \"{e['name']}\""]
    if e["value"]:
        bits.append(f"value={json.dumps(e['value'])}")
    if e["role"] in ("checkbox", "radio"):
        bits.append("checked" if e["checked"] else "unchecked")
    if e["disabled"]:
        bits.append("disabled")
    return " ".join(bits)


def format_tree(snap: dict, max_elements=80) -> str:
    """`tree` mode (X-B5): role, name, value, ref only - no scroll header, hrefs or page text (use browser_read for text)."""
    shown, hidden = prioritize(snap, max_elements)
    lines = ([f"{snap['title']} - {snap['url']}"] + ([hint] if (hint := consent_hint(snap)) else [])
             + ([BLANK_NOTE] if snap.get("blank") else []) + [_el_line(e) for e in shown])
    if hidden:
        lines.append(f"... {hidden} more elements not shown (use query=\"<word>\" to find one)")
    if not snap["elements"]:
        lines.append("(no interactive elements)")
    return "\n".join(lines)


def _key(e: dict) -> tuple:
    return (e["role"], e["name"], e["value"], e["checked"], e["disabled"])


def diff_snapshot(prev: dict | None, cur: dict) -> str:
    """`diff` mode (X-B5): only elements added (+), removed (-) or changed (~) since `prev`. No baseline or a different
    URL (navigation) falls back to a full snapshot, because refs and context are then all new."""
    if prev is None or prev["url"] != cur["url"]:
        return format_snapshot(cur, max_text=2500, max_elements=80)
    old, new = {e["ref"]: e for e in prev["elements"]}, {e["ref"]: e for e in cur["elements"]}
    lines = [f"+ {_el_line(e)}" for r, e in new.items() if r not in old]
    lines += [f"- {_el_line(e)}" for r, e in old.items() if r not in new]
    lines += [f"~ {_el_line(e)}" for r, e in new.items() if r in old and _key(e) != _key(old[r])]
    if prev["text"] != cur["text"]:
        lines.append("(page text changed - use browser_read)")
    if not lines:
        return f"URL: {cur['url']}\nno changes since the previous snapshot"
    return f"URL: {cur['url']} (changes since the previous snapshot)\n" + "\n".join(lines)


SENSITIVE_FINANCIAL = ("pay", "buy", "purchase", "place order", "checkout", "donate", "subscribe", "add payment")
SENSITIVE_EXTERNAL = ("submit", "send", "post", "publish", "book", "reserve", "confirm", "register", "sign up",
                      "apply", "delete", "remove", "cancel", "unsubscribe", "transfer", "reply", "share")


def _href_host(href, page_host: str = "") -> str:
    """The other site a link goes to, or "" for a same-site link (relative, or absolute to the page's own host)."""
    h = str(href or "").strip()
    if not re.match(r"^(https?:)?//", h, re.I):
        return ""
    host = (urlparse(h if "://" in h else "http:" + h).hostname or "").lower()
    return "" if host == (page_host or "").lower() else host


def target_of(e: dict, page_host: str = "") -> dict:
    """What identifies an element across snapshots (kept with a review so an approval can find it again, PB-11/PB-12). `href_host` is
    the OTHER site a link points to (empty for same-site links), so an approved link cannot later be swapped for one to somewhere else."""
    out = {k: e.get(k) for k in ("role", "name", "type", "ordinal", "count", "near", "frame") if e.get(k) not in (None, "")}
    if h := _href_host(e.get("href"), page_host):
        out["href_host"] = h
    return out


def _norm(text) -> str:
    return " ".join(str(text or "").split()).lower()


def match_target(elements: list[dict], target: dict, page_host: str = "") -> tuple[dict | None, str]:
    """Find the ONE element a target describes: same role, same name (case/space-insensitive), same type when given. If several
    qualify, the heading they sit under decides; still several = ambiguous. Never guesses (returns None and why): acting on a
    different element than the one a human approved is worse than failing."""
    role, name = target.get("role"), _norm(target.get("name"))
    pool = [e for e in elements if e.get("role") == role and _norm(e.get("name")) == name
            and (not target.get("type") or e.get("type") == target.get("type"))
            and _href_host(e.get("href"), page_host) == (target.get("href_host") or "")]   # same destination site as when approved
    if len(pool) == 1:
        return pool[0], "exact"
    if not pool:
        return None, "none on the page"
    near = _norm(target.get("near"))
    if near:
        narrowed = [e for e in pool if _norm(e.get("near")) == near]
        if len(narrowed) == 1:
            return narrowed[0], "exact under the same heading"
    return None, f"{len(pool)} matches"


MAX_SEARCH_CHARS = 120   # a longer "query" is not a search a person typed; it could be data being sent out


def safe_search_form(form: dict | None) -> bool:
    """A plain search form: GET, same origin as the page, looks like a search, and holds no password/file/card/free-text field.
    Submitting it is a navigation, not a change on a server (PB-10, BF-A4)."""
    return bool(form) and form.get("method") == "get" and bool(form.get("same_origin")) and bool(form.get("search")) \
        and not form.get("sensitive")


def is_safe_search_input(e: dict | None) -> bool:
    """A search-like text box inside a safe search form; anything else (no form, POST, cross-site, script-driven) is not."""
    return bool(e) and bool(e.get("search")) and e.get("type") != "password" and safe_search_form(e.get("form"))


_UNKNOWN = object()   # "we were not told whether the element is in a form": keep the conservative old behaviour
_BENIGN_UI = re.compile(
    r"^\s*(reject( all)?|decline( all)?|deny( all)?|refuse( all)?|only necessary|necessary only|essential( cookies)? only|"
    r"continue without accepting|no,? thanks|close|dismiss|x|menu|open menu|(show|see|view) (more|less|all)|read more|"
    r"expand|collapse|next|previous|prev|back|filters?|sort( by)?)\s*$", re.I)


def classify_click(role: str, name: str, type_: str = "", form=_UNKNOWN) -> str:
    """Heuristic risk of clicking an element: 'financial' | 'external' | 'local'. `form` (from the snapshot) lets the submit
    button of a safe search form count as local, but only when nothing in its own name says otherwise."""
    n = (name or "").lower()
    if role == "button" or type_ == "submit" or role == "link":
        if any(w in n for w in SENSITIVE_FINANCIAL):
            return "financial"
        if role != "link" and (type_ == "submit" or any(w in n for w in SENSITIVE_EXTERNAL)):
            if type_ == "submit" and not any(w in n for w in SENSITIVE_EXTERNAL):
                if form is not _UNKNOWN and safe_search_form(form):
                    return "local"
                # a <button> outside any <form> reports type "submit" by default but submits nothing; well-known UI-only names
                # (cookie banner buttons, menus, "show more", paging) are local. Any other name keeps the conservative default.
                if form is None and _BENIGN_UI.match(name or ""):
                    return "local"
            return "external"
        if role == "link" and any(w in n for w in ("delete", "unsubscribe", "sign out", "log out")):
            return "external"
    return "local"
