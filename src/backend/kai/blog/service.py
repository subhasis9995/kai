"""Blog generation pipeline as a durable background job (BW-3 / PBW-06, PBW-12).

Same job framework as study courses: research -> visuals -> code -> draft -> editor, each stage saved (`stage_done`) before the next
begins, so a restart marks the post `interrupted` and `resume` continues at the first unfinished stage without paying again for the
finished ones. Model calls go through `StudyLLM` (tier escalation on bad JSON, per-post `Meter`, ledger `feature="blog_writer"`,
`ref=<post id>`); reaching the cap or an unusable stage ends the run as `failed` with a readable reason and a resumable state.
`on_finish(row)` (set by the web app) posts the result into the chat that asked; its failures are logged only."""
from __future__ import annotations

import asyncio
import contextlib
import datetime
import json
import logging
import re
from pathlib import Path
from typing import Any

from .. import prompts
from ..errors import AppError, BudgetStop, Conflict
from ..paths import app_home, state_dir
from ..study.llm import Meter, StudyLLM, extract_json
from ..xcall import xcall
from .scope import BlogScope, scope_blog
from .store import ACTIVE, STOPPED, BlogStore

log = logging.getLogger("kai.blog.service")

FEATURE = "blog_writer"
BUDGET_KEY, BUDGET_DEFAULT, BUDGET_HARD = "blog.budget_usd", 2.0, 20.0
STAGES = ("researching", "visuals", "coding", "writing", "editing")
STEP = {
    "researching": "Researching sources",
    "visuals": "Designing diagrams and image prompts",
    "coding": "Writing code samples",
    "writing": "Writing the draft",
    "editing": "Senior editor pass",
}
JSON_TIERS, TEXT_TIERS = ("local", "claude"), ("claude",)      # ADR-008: structure on L first, long-form writing on H1


MIN_ARTICLE_WORDS = 150
_TOOL_NOISE = re.compile(r"^(?:\*\*)?Tool:|^Input:\s*$", re.MULTILINE)
ARTICLE_NUDGE = (
    "Your last answer was not the article. Reply with the complete markdown article itself, starting with its '# ' title. "
    "You have no tools and no files; do not describe actions or ask questions."
)


_DIGEST = (("sota_facts", "Current state of the art"), ("architecture_internals", "Architecture and internals"),
           ("production_pitfalls", "Production pitfalls"), ("benchmarks_or_metrics", "Numbers and benchmarks"))


def research_digest(res: dict) -> str:
    """Everything the research stage found, as markdown for the writer and editor (PR-08). It used to keep only `summary`."""
    out = [str(res.get("summary") or "").strip()]
    for key, title in _DIGEST:
        items = [str(x).strip() for x in (res.get(key) or []) if str(x).strip()]
        if items:
            out.append(f"### {title}\n" + "\n".join(f"- {x}" for x in items))
    srcs = [s for s in (res.get("sources") or []) if isinstance(s, dict) and str(s.get("url") or "").startswith(("http://", "https://"))]
    if srcs:
        out.append("### Sources\n" + "\n".join(f"- [{s.get('title') or s['url']}]({s['url']})" for s in srcs[:12]))
    return "\n\n".join(x for x in out if x)


def research_queries(scope) -> list[str]:
    t, st = scope.topic, (scope.stack or "").strip()
    year = datetime.date.today().year
    return [f"{t} {st} architecture internals deep dive".strip(), f"{t} official documentation", f"{t} production pitfalls lessons learned",
            f"{t} benchmark performance numbers", f"{t} {st} example code {year}".strip()]


def _article(t: str) -> str | None:
    """A model reply that is really an article: from its '# ' title on, long enough, and not a tool-call transcript or a refusal."""
    t = (t or "").strip()
    m = re.search(r"^# .+$", t, re.MULTILINE)
    if m is None:
        return None
    t = t[m.start():]
    if len(t.split()) < MIN_ARTICLE_WORDS or _TOOL_NOISE.search(t):
        return None
    return t


class BlogWriterService:
    def __init__(self, store, llm=None, bus=None, workspace_root=None, web_search_fn=None, make_session=None, web_fetch_fn=None):
        """`llm` is a gateway (`ask(kind, prompt, *, tier, ref, feature)`); `make_session(title) -> session id` gives a post started
        without a chat (tool path, note promotion) a chat of its own to be delivered to."""
        self.st = store
        self.store = BlogStore(store)
        self.llm = StudyLLM(llm, feature=FEATURE) if llm is not None else None
        self.bus = bus
        self.workspace_root = Path(workspace_root) if workspace_root else (state_dir(app_home()) / "workspace")
        self.web_search = web_search_fn
        self.web_fetch = web_fetch_fn           # `fetch(url) -> text`: pages the author saved with the idea are read first
        self.make_session = make_session
        self.on_finish = None
        self.on_start = None            # set by the web app: tells the originating chat about a post started by a tool call (the card with its stages)
        self._tasks: dict[str, asyncio.Task] = {}
        self.store.mark_interrupted()

    # ---- reading ---------------------------------------------------------------------------------------------------
    def get(self, bid: str) -> dict[str, Any]:
        return self.store.get_post(bid)

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        return self.store.list_posts(limit)

    def board(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.store.list_posts(limit)

    def _budget(self) -> float:
        try:
            v = float(self.st.get_setting(BUDGET_KEY, BUDGET_DEFAULT))
        except (TypeError, ValueError):
            return BUDGET_DEFAULT
        return min(max(v, 0.0), BUDGET_HARD)

    # ---- lifecycle -------------------------------------------------------------------------------------------------
    async def start(self, topic: str, session: str = "", stack: str = "", audience: str = "", blog_type: str = "", new_chat: bool = False, sources: list[str] | None = None) -> str:
        """`new_chat` gives a post started outside any chat (the /blog page, a promoted note) a chat of its own; a post started from a chat keeps that chat."""
        scope = scope_blog(topic)
        scope.stack, scope.audience, scope.blog_type = stack or scope.stack, audience or scope.audience, blog_type or scope.blog_type
        if not session and new_chat and self.make_session is not None:
            try:
                session = await xcall(self.make_session, f"Blog: {scope.topic}"[:80])
            except Exception:  # noqa: BLE001 - a post without a chat is still a post; the board and /blog page show it
                log.warning("could not create a chat for the blog post", exc_info=True)
        bid = self.store.create_post(topic=scope.topic, slug=scope.slug, blog_type=scope.blog_type, stack=scope.stack, audience=scope.audience, session=session or "")
        self.store.update_post(bid, flags={"scope": scope.__dict__, "sources": list(sources or [])[:5]})
        self._launch(bid)
        return bid

    def _launch(self, bid: str) -> None:
        self._tasks[bid] = asyncio.get_running_loop().create_task(self._run(bid))

    async def wait_post(self, bid: str) -> dict[str, Any]:
        task = self._tasks.get(bid)
        if task:
            await asyncio.gather(task, return_exceptions=True)
        return self.store.get_post(bid)

    async def resume(self, bid: str) -> dict[str, Any]:
        post = self.store.get_post(bid)
        if post["status"] not in STOPPED:
            raise Conflict("Only a stopped blog post can be resumed.", f"This one is {post['status']}.")
        self.store.reopen(bid)
        self._publish(bid, "scoping", "Waiting to start")
        self._launch(bid)
        return self.store.get_post(bid)

    async def cancel(self, bid: str) -> dict[str, Any]:
        post = self.store.get_post(bid)
        if post["status"] not in ACTIVE:
            return post
        task = self._tasks.get(bid)
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if self.store.get_post(bid)["status"] in ACTIVE:      # no live task (e.g. started by an earlier process)
            self.store.set_step(bid, "Cancelled")
            self.store.move(bid, "cancelled")
        self._publish(bid, "cancelled", "Cancelled")
        return self.store.get_post(bid)

    async def revise(self, bid: str, instruction: str) -> dict[str, Any]:
        """Apply a change the author asks for ("make it shorter") to a finished post: one model call, same meter, ledger and delivery."""
        post = self.store.get_post(bid)
        if post["status"] != "ready":
            raise Conflict("Only a finished blog post can be revised.", f"This one is {post['status']}.")
        instruction = " ".join(str(instruction or "").split())[:500]
        if not instruction:
            raise Conflict("Say what to change.")
        self.store.begin_revision(bid)
        self._publish(bid, "editing", "Applying your change")
        self._tasks[bid] = asyncio.get_running_loop().create_task(self._revise(bid, instruction))
        return self.store.get_post(bid)

    async def _revise(self, bid: str, instruction: str) -> None:
        post = self.store.get_post(bid)
        meter = Meter(self._budget(), post["cost"], on_charge=lambda usd: self.store.update_post(bid, cost=round(self.store.get_post(bid)["cost"] + usd, 6)))
        try:
            prompt = prompts.render(prompts.load("blog.revise"), topic=post["topic"], instruction=instruction, article=post["final_markdown"])
            new = await self._text("blog_revise", prompt, bid, meter, "revision")
            title = next((ln[2:].strip() for ln in new.splitlines() if ln.startswith("# ")), post["title"])
            flags = post["flags"]
            self.store.update_post(bid, title=title, final_markdown=new, flags={**flags, "revisions": [*flags.get("revisions", []), instruction]})
            out = self.workspace_root / "blogs" / post["slug"]
            out.mkdir(parents=True, exist_ok=True)
            (out / "README.md").write_text(new, encoding="utf-8")
            self.store.restore_ready(bid)
        except asyncio.CancelledError:
            self.store.restore_ready(bid)           # the finished post is never lost to a cancelled change
            raise
        except BudgetStop:
            self.store.restore_ready(bid, "The revision was not applied: the blog post reached its spending limit.")
        except Exception as e:  # noqa: BLE001
            log.exception("blog revision failed for %s", bid)
            self.store.restore_ready(bid, f"The revision was not applied: {getattr(e, 'message', None) or e}")
        self._publish(bid, "ready", "Ready")
        await self._notify(bid)

    def _publish(self, bid: str, status: str, step: str) -> None:
        if self.bus is not None:
            with contextlib.suppress(Exception):
                self.bus.publish("blog_progress", {"id": bid, "status": status, "step": step})

    # ---- pipeline --------------------------------------------------------------------------------------------------
    async def _json(self, kind: str, prompt: str, parse, bid: str, meter: Meter, stage: str):
        value, _tier = await self.llm.ask_json(kind, prompt, parse, tiers=JSON_TIERS, ref=bid, meter=meter)
        if value is None:
            raise AppError(f"The {stage} stage returned nothing usable.", "Resume to try it again.")
        return value

    async def _text(self, kind: str, prompt: str, bid: str, meter: Meter, stage: str):
        value, _tier = await self.llm.ask_json(kind, prompt, _article, tiers=TEXT_TIERS, ref=bid, meter=meter, nudge=ARTICLE_NUDGE)
        if value is None:
            raise AppError(f"The {stage} stage returned nothing usable.", "Resume to try it again.")
        return value

    async def _saved_pages(self, bid: str) -> str:
        """Text of the links the author saved with the idea (a note), best effort, capped."""
        out = []
        for url in (self.store.get_post(bid)["flags"].get("sources") or [])[:3]:
            if self.web_fetch is None:
                break
            try:
                page = await xcall(self.web_fetch, url)
            except Exception as e:  # noqa: BLE001
                log.warning("could not read %s: %s", url, e)
                continue
            text = str(getattr(page, "text", page) if not isinstance(page, dict) else (page.get("text") or page.get("content") or page))
            out.append(f"Source the author saved: {url}{chr(10)}{text[:6000]}")
        return (chr(10) * 2).join(out)

    async def _research_data(self, scope: BlogScope, bid: str = "") -> str:
        data = await self._saved_pages(bid) if bid else ""
        if self.web_search:   # PR-08: five research tracks, not one query
            got = await asyncio.gather(*(xcall(self.web_search, q) for q in research_queries(scope)), return_exceptions=True)
            for q, r in zip(research_queries(scope), got, strict=True):
                if isinstance(r, BaseException):
                    log.warning("web search failed for %r: %s", q, type(r).__name__)
                elif r:
                    data = (data + chr(10) * 2 if data else "") + f"## Search: {q}" + chr(10) + str(r)
        return data or f"Topic: {scope.topic}\nStack: {scope.stack}\nType: {scope.blog_type}"

    async def _run(self, bid: str) -> None:
        post = self.store.get_post(bid)
        scope = BlogScope(**{k: v for k, v in (post["flags"].get("scope") or {}).items() if k in BlogScope.__dataclass_fields__}) \
            if post["flags"].get("scope") else scope_blog(post["topic"])
        meter = Meter(self._budget(), post["cost"], on_charge=lambda usd: self.store.update_post(bid, cost=round(self.store.get_post(bid)["cost"] + usd, 6)))
        try:
            for stage in STAGES:
                if stage in self.store.get_post(bid)["stage_done"]:
                    continue
                self.store.move(bid, stage)
                self.store.set_step(bid, STEP[stage])
                self._publish(bid, stage, STEP[stage])
                await getattr(self, f"_stage_{stage}")(bid, scope, meter)
                self.store.mark_stage_done(bid, stage)
            self._finish(bid, scope)
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                self.store.set_step(bid, "Cancelled")
                self.store.move(bid, "cancelled")
            raise
        except BudgetStop:
            self._fail(bid, "The blog post reached its spending limit. Raise the blog budget in Settings, then resume.")
        except Exception as e:  # noqa: BLE001 - any failure ends the run as a resumable `failed`
            log.exception("blog writing failed for %s", bid)
            self._fail(bid, getattr(e, "message", None) or str(e))
        await self._notify(bid)

    def _fail(self, bid: str, error: str) -> None:
        with contextlib.suppress(Exception):
            self.store.set_step(bid, "Stopped")
            self.store.move(bid, "failed", error=error)
        self._publish(bid, "failed", error)

    async def _notify(self, bid: str) -> None:
        post = self.store.get_post(bid)
        if post["status"] == "cancelled" or self.on_finish is None:
            return
        try:
            await xcall(self.on_finish, post)
        except Exception as e:  # noqa: BLE001
            log.warning("on_finish failed for blog %s: %s", bid, e)

    async def _stage_researching(self, bid, scope, meter):
        pages = await self._research_data(scope, bid)
        prompt = prompts.render(prompts.load("blog.research"), topic=scope.topic, blog_type=scope.blog_type, stack=scope.stack, pages=pages)
        res = await self._json("blog_research", prompt, lambda t: (d if isinstance(d := extract_json(t), dict) and d.get("summary") else None), bid, meter, "research")
        self.store.update_post(bid, research_summary=research_digest(res))

    async def _stage_visuals(self, bid, scope, meter):
        summary = self.store.get_post(bid)["research_summary"]
        prompt = prompts.render(prompts.load("blog.visuals"), topic=scope.topic, blog_type=scope.blog_type, stack=scope.stack, topic_context=summary)
        vis = await self._json("blog_visuals", prompt, lambda t: (d if isinstance(d := extract_json(t), dict) and d.get("banner_prompt") else None), bid, meter, "visuals")
        self.store.update_post(bid, visual_prompts=vis)

    async def _stage_coding(self, bid, scope, meter):
        summary = self.store.get_post(bid)["research_summary"]
        prompt = prompts.render(prompts.load("blog.code"), topic=scope.topic, blog_type=scope.blog_type, stack=scope.stack, context=summary)
        code = await self._json("blog_code", prompt, lambda t: (d if isinstance(d := extract_json(t), dict) and isinstance(d.get("snippets"), list) else None), bid, meter, "code")
        self.store.update_post(bid, code_snippets=code["snippets"])

    async def _stage_writing(self, bid, scope, meter):
        post = self.store.get_post(bid)
        vis = post["visual_prompts"]
        prompt = prompts.render(
            prompts.load("blog.writer"),
            topic=scope.topic, audience=scope.audience, blog_type=scope.blog_type, stack=scope.stack,
            banner_prompt=vis.get("banner_prompt", ""), hld_mermaid=vis.get("hld_mermaid", ""), hld_diagram_prompt=vis.get("hld_diagram_prompt", ""),
            code_snippets=json.dumps(post["code_snippets"], indent=2),
            sequence_mermaid=vis.get("sequence_mermaid", ""), sequence_flow_prompt=vis.get("sequence_flow_prompt", ""),
            research_summary=post["research_summary"],
        )
        self.store.update_post(bid, draft_markdown=await self._text("blog_writer", prompt, bid, meter, "writing"))

    async def _stage_editing(self, bid, scope, meter):
        draft = self.store.get_post(bid)["draft_markdown"]
        post = self.store.get_post(bid)
        prompt = prompts.render(prompts.load("blog.editor"), topic=scope.topic, draft=draft, research_summary=post["research_summary"] or "(none)")
        try:
            final = await self._text("blog_editor", prompt, bid, meter, "editing")
        except BudgetStop:
            raise
        except AppError:
            final = draft                         # the editor is polish: ship the draft rather than lose the post
            flags = self.store.get_post(bid)["flags"]
            self.store.update_post(bid, flags={**flags, "notes": [*flags.get("notes", []), "editor pass unavailable; draft shipped"]})
        title = next((ln[2:].strip() for ln in final.splitlines() if ln.startswith("# ")), f"Technical Blog: {scope.topic}")
        self.store.update_post(bid, title=title, final_markdown=final)

    def _finish(self, bid: str, scope: BlogScope) -> None:
        post = self.store.get_post(bid)
        out = self.workspace_root / "blogs" / scope.slug
        out.mkdir(parents=True, exist_ok=True)
        (out / "README.md").write_text(post["final_markdown"], encoding="utf-8")
        self.store.set_step(bid, "Ready")
        self.store.move(bid, "ready")
        self._publish(bid, "ready", "Ready")
        if self.bus is not None:
            with contextlib.suppress(Exception):
                self.bus.publish("blog_post_ready", {"id": bid, "slug": scope.slug, "title": post["title"]})
