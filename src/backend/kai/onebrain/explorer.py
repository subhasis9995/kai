"""Explorer (PO-60..65, SPEC-onebrain OB-9): ideas from what is new in the world, not from what the user already did.

A daily brain goal (and the `explore_ideas` capability on demand):
  1 gather   fresh signals: GitHub trending, Hugging Face trending models/spaces/papers, arXiv, Show HN, Product Hunt,
             Reddit "somebody make this", tech/business/world news (`feeds.DEFAULT_FEEDS["explore"]`, each item dated)
  2 filter   papers <= 14 days old, everything else <= 7; urls already shown in the last 30 days; topics the user said no to
  3 rank     per lens: novelty (far from the user's own past work) + momentum (stars/likes/points) + fit (profile, goals)
  4 draft    one brain `think` (H1, local fallback): per lens one idea - what's new (cited) / why you / learn or build it with
             which tool / first step <= 30 min / effort
  5 guard    every idea cites a fresh signal of its lens; every number in it appears in the cited text; at most ONE idea may
             extend the user's past work; no repeat of an idea from the last 30 days; nothing on an avoided topic
  6 present  Today ideas deck (cards kind=idea, category=lens label, sources = the cited links)
  7 learn    card feedback: more like this / not for me -> lens weights and 30-day topic cooldowns

Nothing here invents a fact: the model only connects cited signals to the user; the guards drop what it cannot back."""
from __future__ import annotations

import datetime
import logging
import math
import re
from dataclasses import dataclass

from .. import aio, feeds, prompts
from ..errors import AppError
from ..llm import aw
from .journey import _first_json_array, _toks
from .request import Request

log = logging.getLogger("kai.onebrain.explorer")
SCHEMA = """
create table if not exists explore_seen(url text primary key, ts text not null, lens text not null default '');
"""
MAX_AGE_DAYS = {"paper": 14}
DEFAULT_AGE_DAYS = 7
SEEN_DAYS = 30
COOLDOWN_DAYS = 30
CANDIDATES_PER_LENS = 4
EXTEND_SIM = 0.6
REPEAT_SIM = 0.5
W_NOVELTY, W_MOMENTUM, W_FIT = 0.45, 0.30, 0.25
SETTING_WEIGHTS, SETTING_AVOID, SETTING_LENSES, SETTING_COOLDOWN = "explore.lens_weights", "explore.avoid", "explore.lenses", "explore.cooldown"
_URL = re.compile(r"https?://[^\s)\]]+")
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


@dataclass(frozen=True)
class Lens:
    key: str
    label: str
    kinds: tuple
    ask: str


LENSES = {l.key: l for l in (
    Lens("app_gap", "App gap", ("app_gap", "launch"), "a new app (Android first) that fills a gap people say they have"),
    Lens("solo_venture", "Solo venture", ("launch", "news", "app_gap"), "a small business one person can start with AI"),
    Lens("learn_now", "Learn now", ("paper", "model", "repo"), "a new AI skill, model or paper worth learning this week, and the tool to learn it with"),
    Lens("open_source", "Open source", ("repo", "model", "space"), "a new open-source project to try, build on or contribute to"),
    Lens("act_on_events", "Act on events", ("news",), "a concrete action the user can take because of this event"),
)}


def _now():
    return datetime.datetime.now(datetime.UTC)


def _sim(a: str, b: str) -> float:
    x, y = _toks(a), _toks(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def _overlap(a: str, b: str) -> float:
    """Share of the smaller text's words found in the other: 'is this idea about that past request?' (Jaccard punishes length)."""
    x, y = _toks(a), _toks(b)
    return len(x & y) / min(len(x), len(y)) if x and y else 0.0


def _date_numbers(dates) -> set[str]:
    """Year, month and day of the cited signals' dates (and today) in every common spelling: a model that says "released on
    October 6, 2026" quotes the source's date, not an invented number (live run 2026-10-09 dropped every idea over this)."""
    out: set[str] = set()
    for d in dates:
        try:
            dt = datetime.date.fromisoformat(str(d or "")[:10])
        except ValueError:
            continue
        out |= {str(dt.year), f"{dt.month:02d}", str(dt.month), f"{dt.day:02d}", str(dt.day), dt.isoformat()}
    return out


def _text(it: dict) -> str:
    return f"{it.get('title', '')} {it.get('summary', '')}"


class Explorer:
    def __init__(self, store, cards, brain, gather, *, profile=None, journeys=None, clock=_now):
        """`gather(sources, max_age_hours) -> (items, failures)` (feeds.gather); `brain` is the one brain (its `think` is the
        model door); `profile.get()` gives interests/role/goals text; `journeys` gives the user's own past requests."""
        self.st, self.cards, self.brain, self.gather = store, cards, brain, gather
        self.profile, self.journeys, self.clock = profile, journeys, clock
        with store.conn:
            store.conn.executescript(SCHEMA)

    # ---------------------------------------------------------------- settings / learning
    def _setting(self, key, default):
        try:
            return self.st.get_setting(key, default)
        except Exception:  # noqa: BLE001
            return default

    def weights(self) -> dict[str, float]:
        w = self._setting(SETTING_WEIGHTS, {}) or {}
        return {k: float(w.get(k, 1.0)) for k in LENSES}

    def lenses(self) -> list[Lens]:
        on = self._setting(SETTING_LENSES, None)
        return [LENSES[k] for k in (on or list(LENSES)) if k in LENSES]

    def avoid(self) -> list[str]:
        out = [str(x) for x in (self._setting(SETTING_AVOID, []) or [])]
        now = self.clock()
        for topic, until in (self._setting(SETTING_COOLDOWN, {}) or {}).items():
            try:
                if datetime.datetime.fromisoformat(until) > now:
                    out.append(topic)
            except ValueError:
                continue
        return out

    def learn(self) -> dict:
        """PO-64: card feedback since the last run -> lens weights and topic cooldowns. Never raises."""
        try:
            if not self.st.conn.execute("select 1 from sqlite_master where name='brain_feedback'").fetchone():
                return {}
            rows = self.st.conn.execute(
                "select f.id, f.signal, f.note, c.category, c.title from brain_feedback f join card c on f.target='card' and f.ref=cast(c.id as text) "
                "where c.uid like 'explore:%' and f.id > ? order by f.id", (int(self._setting("explore.feedback_upto", 0) or 0),)).fetchall()
            if not rows:
                return {}
            w = self.weights()
            cool = dict(self._setting(SETTING_COOLDOWN, {}) or {})
            by_label = {l.label: l.key for l in LENSES.values()}
            until = (self.clock() + datetime.timedelta(days=COOLDOWN_DAYS)).isoformat()
            for r in rows:
                key = by_label.get(r["category"])
                if key is None:
                    continue
                if r["signal"] == "up":
                    w[key] = min(2.0, w[key] + 0.1)
                elif r["signal"] in ("down", "wrong"):
                    w[key] = max(0.3, w[key] - 0.15)
                    cool[" ".join(sorted(_toks(r["title"]))[:4])] = until
                    if r["note"]:
                        cool[r["note"][:60]] = until
            with self.st.conn:
                self.st.set_setting(SETTING_WEIGHTS, w)
                self.st.set_setting(SETTING_COOLDOWN, cool)
                self.st.set_setting("explore.feedback_upto", rows[-1]["id"])
            return w
        except Exception:  # noqa: BLE001 - learning never blocks ideas
            log.warning("explorer learning failed", exc_info=True)
            return {}

    # ---------------------------------------------------------------- the user's own past (novelty is measured against this)
    def past_topics(self, days: int = 60) -> list[str]:
        since = (self.clock() - datetime.timedelta(days=days)).isoformat()
        out: list[str] = []
        for sql in ("select query t from journey where ts >= ? and shape not in ('compose', 'routine') order by id desc limit 300",
                    "select message t from task where created_at >= ? order by id desc limit 100",
                    "select content t from chat_message where role='user' and ts >= ? order by id desc limit 300"):
            try:
                out.extend(r["t"] for r in self.st.conn.execute(sql, (since,)) if r["t"])
            except Exception:  # noqa: BLE001 - a missing table (fresh install) just means less history
                continue
        return out

    def profile_text(self) -> str:
        try:
            p = self.profile.get() if self.profile is not None else None
        except Exception:  # noqa: BLE001
            p = None
        if p is None:
            return ""
        bits = [str(getattr(p, k, "") or "") for k in ("interests", "role", "industry", "goals", "about")]
        bits = [b if isinstance(b, str) else " ".join(b) for b in bits]
        return " ".join(b for b in bits if b)

    # ---------------------------------------------------------------- 1-3 gather, filter, rank
    def _fresh(self, it: dict, now) -> bool:
        try:
            pub = datetime.datetime.fromisoformat(it["published"]) if it.get("published") else now
        except ValueError:
            return False
        return now - pub <= datetime.timedelta(days=MAX_AGE_DAYS.get(it.get("kind", ""), DEFAULT_AGE_DAYS))

    def _seen(self) -> set[str]:
        since = (self.clock() - datetime.timedelta(days=SEEN_DAYS)).isoformat()
        return {r["url"] for r in self.st.conn.execute("select url from explore_seen where ts >= ?", (since,))}

    def filter(self, items: list[dict]) -> list[dict]:
        now, seen, avoid = self.clock(), self._seen(), [a.lower() for a in self.avoid()]
        out = []
        for it in items:
            text = _text(it).lower()
            if not it.get("url") or it["url"] in seen or not self._fresh(it, now):
                continue
            if any(a and (a in text or _sim(a, text) >= 0.5) for a in avoid):
                continue
            out.append(it)
        return out

    def rank(self, items: list[dict], past: list[str], profile: str) -> dict[str, list[dict]]:
        weights = self.weights()
        top_by_kind: dict[str, float] = {}
        for it in items:
            k = it.get("kind", "")
            top_by_kind[k] = max(top_by_kind.get(k, 0.0), float(it.get("score") or 0))
        scored = []
        for it in items:
            t = _text(it)
            novelty = 1.0 - max((_overlap(t, p) for p in past), default=0.0)
            top = top_by_kind.get(it.get("kind", ""), 0.0)
            momentum = math.log1p(float(it.get("score") or 0)) / math.log1p(top) if top > 0 else 0.5
            fit = min(1.0, 4 * _sim(t, profile)) if profile else 0.5
            scored.append((W_NOVELTY * novelty + W_MOMENTUM * momentum + W_FIT * fit, novelty, it))
        out: dict[str, list[dict]] = {}
        for lens in self.lenses():
            picks = sorted((s for s in scored if s[2].get("kind") in lens.kinds), key=lambda s: -s[0])
            chosen, used = [], set()
            for score, novelty, it in picks:
                if it["url"] in used:
                    continue
                chosen.append({**it, "_score": round(score * weights[lens.key], 3), "_novelty": round(novelty, 3)})
                used.add(it["url"])
                if len(chosen) >= CANDIDATES_PER_LENS:
                    break
            if chosen:
                out[lens.key] = chosen
        return out

    # ---------------------------------------------------------------- 4 draft
    def _prompt(self, ranked: dict[str, list[dict]], profile: str) -> tuple[str, list[dict]]:
        flat: list[dict] = []          # one number per signal; a signal may serve several lenses
        index: dict[str, int] = {}
        blocks = []
        for key, cands in ranked.items():
            lens = LENSES[key]
            lines = []
            for it in cands:
                if it["url"] not in index:
                    flat.append({**it, "_lenses": set()})
                    index[it["url"]] = len(flat)
                n = index[it["url"]]
                flat[n - 1]["_lenses"].add(key)
                date = (it.get("published") or "")[:10]
                lines.append(f"[{n}] {it['title'][:140]} ({it.get('kind')}, {it.get('source')}, {date}) - {str(it.get('summary') or '')[:280]}")
            blocks.append(f"Lens {key} ({lens.label}): {lens.ask}\n" + "\n".join(lines))
        prompt = prompts.render(prompts.load("explore", caveman=False), profile=profile or "(the user has not filled in a profile yet)",
                                today=self.clock().date().isoformat(), signals="\n\n".join(blocks))
        return prompt, flat

    async def _draft(self, prompt: str) -> str:
        req = Request(text="explore ideas", origin="schedule", actor="scheduler", meta={"key": "explore"})
        for tier in ("claude", "local"):
            try:
                out = await self.brain.think(req, "explore", prompt, context=("profile", "threads", "memory"), tier=tier, feature="ideas")
                text = str(getattr(out, "text", out) or "")
                if "[" in text:
                    return text
            except AppError as e:   # budget stop / provider down on H1: the local tier still gets a go
                log.warning("explore draft on %s failed: %s", tier, e.code)
        return ""

    # ---------------------------------------------------------------- 5 guard
    def guard(self, raw: str, flat: list[dict], past: list[str], recent_titles: list[str]) -> tuple[list[dict], list[str]]:
        dropped: list[str] = []
        items = _first_json_array(raw or "")   # AG-14: the first valid array, not a greedy [.*]
        out, extended, lenses_done = [], 0, set()
        for i in items if isinstance(items, list) else []:
            if not isinstance(i, dict):
                continue
            lens, title = str(i.get("lens") or ""), " ".join(str(i.get("title") or "").split())[:120]
            cites = [c for c in (i.get("cite") or []) if isinstance(c, int) and 1 <= c <= len(flat)]
            cites = [c for c in cites if lens in flat[c - 1]["_lenses"]]
            if lens not in LENSES or not title or lens in lenses_done:
                dropped.append(f"{title or '?'}: unknown or repeated lens")
                continue
            if not cites:
                dropped.append(f"{title}: no fresh source cited")
                continue
            body_text = " ".join(str(i.get(k) or "") for k in ("whats_new", "why_you", "build", "tool", "first_step", "effort"))
            cited_text = " ".join(_text(flat[c - 1]) for c in cites)
            allowed = set(_NUM.findall(cited_text)) | _date_numbers([flat[c - 1].get("published") for c in cites] + [self.clock().date().isoformat()])
            bad = [n for n in _NUM.findall(f"{title} {i.get('whats_new', '')}") if n not in allowed and n not in cited_text and len(n.replace(",", "")) > 1]
            if bad:
                dropped.append(f"{title}: numbers not in the source ({', '.join(bad[:3])})")
                continue
            whole = f"{title} {body_text}"
            if any(_sim(whole, r) >= REPEAT_SIM or _sim(title, r) >= REPEAT_SIM for r in recent_titles):
                dropped.append(f"{title}: repeats a recent idea")
                continue
            if any(a.lower() in whole.lower() for a in self.avoid() if a):
                dropped.append(f"{title}: avoided topic")
                continue
            if max((_overlap(whole, p) for p in past), default=0.0) >= EXTEND_SIM:
                if extended >= 1:
                    dropped.append(f"{title}: another idea about past work")
                    continue
                extended += 1
            lenses_done.add(lens)
            urls = {flat[c - 1]["url"].rstrip("/") for c in cites}

            def clean(v, n, urls=urls):   # live 2026-10-09: the model put an invented repo URL in "tool"; only cited links may stay
                txt = _URL.sub(lambda m: m.group(0) if m.group(0).rstrip("/.,)") in urls else "", str(v or ""))
                return " ".join(txt.replace("()", "").replace("( )", "").split())[:n]
            out.append({"lens": lens, "title": title, "whats_new": clean(i.get("whats_new"), 400),
                        "why_you": clean(i.get("why_you"), 300), "build": clean(i.get("build"), 400),
                        "tool": clean(i.get("tool"), 80), "first_step": clean(i.get("first_step"), 240),
                        "effort": clean(i.get("effort"), 40),
                        "sources": [{"title": flat[c - 1]["title"][:120], "url": flat[c - 1]["url"]} for c in cites]})
        return out, dropped

    # ---------------------------------------------------------------- 6 present
    @staticmethod
    def body(idea: dict) -> str:
        cite = "".join(f"[{n}]" for n in range(1, len(idea["sources"]) + 1))
        parts = [f"**What's new:** {idea['whats_new']} {cite}".strip(), f"**Why you:** {idea['why_you']}",
                 f"**Learn / build:** {idea['build']}" + (f" Use **{idea['tool']}**." if idea["tool"] else ""),
                 f"**First step (30 min):** {idea['first_step']}"]
        if idea["effort"]:
            parts.append(f"_Effort: {idea['effort']}_")
        return "\n\n".join(p for p in parts if not p.endswith(":** "))

    def _recent_titles(self) -> list[str]:
        since = (self.clock() - datetime.timedelta(days=SEEN_DAYS)).date().isoformat()
        try:
            return [r["title"] for r in self.st.conn.execute("select title from card where kind='idea' and day >= ?", (since,))]
        except Exception:  # noqa: BLE001
            return []

    async def run(self, day=None) -> dict:
        """The scheduled goal. Returns a summary; never raises on a source or model failure (the board shows what happened)."""
        day = str(day or self.clock().date())
        await aio.run_blocking(self.learn)
        sources = feeds.sources_for("explore")
        items, failures = await aw(self.gather(sources, max_age_hours=24 * max([DEFAULT_AGE_DAYS, *MAX_AGE_DAYS.values()])))
        fresh = await aio.run_blocking(self.filter, items)
        past = await aio.run_blocking(self.past_topics)
        profile = await aio.run_blocking(self.profile_text)
        ranked = self.rank(fresh, past, profile)
        if not ranked:
            return {"day": day, "signals": len(items), "fresh": len(fresh), "ideas": 0, "dropped": [], "failures": failures}
        prompt, flat = self._prompt(ranked, profile)
        raw = await self._draft(prompt)
        recent = await aio.run_blocking(self._recent_titles)
        ideas, dropped = self.guard(raw, flat, past, recent)
        for idea in ideas:
            lens = LENSES[idea["lens"]]
            await aw(self.cards.upsert(uid=f"explore:{day}:{idea['lens']}", day=day, kind="idea", title=idea["title"], body=self.body(idea),
                                       category=lens.label, sources=idea["sources"]))
            await aio.run_blocking(self._mark_seen, [s["url"] for s in idea["sources"]], idea["lens"])
        return {"day": day, "signals": len(items), "fresh": len(fresh), "ideas": len(ideas), "dropped": dropped, "failures": failures}

    def _mark_seen(self, urls: list[str], lens: str) -> None:
        now = self.clock().isoformat()
        with self.st.conn:
            for u in urls:
                self.st.conn.execute("insert or replace into explore_seen(url, ts, lens) values(?,?,?)", (u, now, lens))

    def today(self, day=None) -> list[dict]:
        day = str(day or self.clock().date())
        return [dict(r) for r in self.st.conn.execute("select id, category, title, body, sources from card where uid like ? and dismissed=0",
                                                      (f"explore:{day}:%",))]


def register_explore_tool(reg, explorer: Explorer) -> list[str]:
    """`explore_ideas` (PO-61): today's ideas from fresh signals; runs the explorer when there are none yet today. It spends model
    tokens and reads the web, so it is a local write (no external side effect), like the stock review."""
    from pydantic import BaseModel  # noqa: PLC0415

    from ..tools_registry import Risk, Tool  # noqa: PLC0415

    class ExploreArgs(BaseModel):
        refresh: bool = False

    async def explore_ideas(refresh: bool = False):
        rows = await aio.run_blocking(explorer.today)
        if refresh or not rows:
            summary = await explorer.run()
            rows = await aio.run_blocking(explorer.today)
            if not rows:
                why = "; ".join(summary.get("dropped", [])[:3]) or "no fresh signal was worth an idea today"
                return f"No new ideas right now ({why})."
        return "\n\n".join(f"### {r['category']}: {r['title']}\n{r['body']}" for r in rows)

    reg.register(Tool("explore_ideas", "New ideas from what appeared this week (papers, repos, launches, news), matched to the user, "
                      "each with a cited source, the tool to use and a first step.", ExploreArgs, Risk.WRITE_LOCAL, explore_ideas,
                      tags=("network",)), replace=True)
    return ["explore_ideas"]
