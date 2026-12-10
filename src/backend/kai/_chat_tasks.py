"""ChatEngine mixin: task-question answering - /tasks list, #id status/result/qa, latest-task lookup (part of the
chat.py split, see chat.py)."""

from __future__ import annotations

import re

from . import aio
from .states import TERMINAL

_PREFIXED_ID = re.compile(r"\b([a-z]{2,10}_[a-f0-9]{6,})\b", re.IGNORECASE)
_JOB_WORD_ID = re.compile(r"\bjob\s*(?:id)?\s*[:=-]?\s*([a-zA-Z0-9_\-]{6,})\b", re.IGNORECASE)


def job_id_in(text: str, sources) -> str | None:
    """The work-board job id a message names: `blog_ab12cd...`, `source:id` for a registered source, or `job [id] <token>`.
    Times ("10:30"), URLs and bare task numbers are not job ids."""
    m = _PREFIXED_ID.search(text)
    if m:
        return m.group(1)
    for src in sources:
        k = re.search(rf"\b({re.escape(src)}:[A-Za-z0-9_\-]+)\b", text, re.IGNORECASE)
        if k:
            return k.group(1)
    w = _JOB_WORD_ID.search(text)
    if w and not w.group(1).isdigit():
        return w.group(1)
    return None


class _ChatTasksMixin:
    async def _task(self, body, sid, history=""):
        if not body:
            yield await self._final(sid, "text", "Please describe the task after /task.")
            return
        brief = self._brief(history)  # PI-10: earlier constraints reach the planner; the task text itself stays as typed
        yield await self._final(sid, "ask_location", body, meta={"context": brief} if brief else None)

    async def _task_query(self, q, text, sid, history):
        kind = q["kind"]
        if kind == "list":
            yield await self._list(sid)
            return

        # 1. Check if query specifically targets a named job ID (e.g. blog_..., study_..., or job id: ...)
        work = getattr(self, "work", None)
        job_id = job_id_in(text, work.sources() if work is not None and hasattr(work, "sources") else ())

        if job_id and getattr(self, "work", None) is not None:
            w = (
                self.work.find_job(job_id)
                if hasattr(self.work, "find_job")
                else next(
                    (r for r in self.work._rows() if str(r["id"]).lower() == job_id.lower() or str(r.get("key", "")).lower() == job_id.lower()),
                    None,
                )
            )
            if w:
                st = w["status"]
                step = f", stage: `{w['step']}`" if w.get("step") else ""
                err = f"\nError: {w.get('error')}" if w.get("error") else ""
                yield await self._final(
                    sid,
                    "text",
                    f"Job **{w['title']}** (`{w['id']}`): status is **{st}**{step}.{err}",
                    meta={"work": {"source": w["source"], "id": w["id"]}, "status": st},
                )
                return
            yield await self._final(sid, "text", f"Job `{job_id}` was not found on the work board.")
            return

        ids = q.get("ids") or []
        if not ids and q.get("latest"):
            # 2. Check for active work board jobs first
            if getattr(self, "work", None) is not None:
                sess_active = [r for r in self.work._rows() if r.get("session") == sid and r.get("status") in ("queued", "running", "waiting")]
                if sess_active:
                    w = sess_active[0]
                    step = f" (stage: `{w['step']}`)" if w.get("step") else ""
                    yield await self._final(
                        sid,
                        "text",
                        f"Currently running: **{w['title']}** (job id: `{w['id']}`, status: **{w['status']}**{step}).",
                        meta={"work": {"source": w["source"], "id": w["id"]}, "status": w["status"]},
                    )
                    return
                # PCH-07: this chat's own finished job answers "is it done?" before any job of another chat
                sess_done = [r for r in self.work._rows() if r.get("session") == sid]
                if sess_done:
                    w = sess_done[0]
                    yield await self._final(
                        sid,
                        "text",
                        f"**{w['title']}** (job id: `{w['id']}`) is **{w['status']}**.",
                        meta={"work": {"source": w["source"], "id": w["id"]}, "status": w["status"]},
                    )
                    return
                all_active = [r for r in self.work._rows() if r.get("status") in ("queued", "running", "waiting")]
                if all_active:
                    w = all_active[0]
                    step = f" (stage: `{w['step']}`)" if w.get("step") else ""
                    yield await self._final(
                        sid,
                        "text",
                        f"Nothing is running in this chat. In another chat: **{w['title']}** (job id: `{w['id']}`, status: **{w['status']}**{step}).",
                        meta={"work": {"source": w["source"], "id": w["id"]}, "status": w["status"]},
                    )
                    return

            if re.search(r"\b(is it running|is anything running|what is running|any jobs running)\b", text, re.IGNORECASE):
                yield await self._final(sid, "text", "No background jobs or tasks are currently running.")
                return

            brun = await self._latest_browser_run(sid)
            if brun:
                st = brun.get("status")
                final = (brun.get("final") or "").strip()
                goal = brun.get("goal") or ""
                if st in ("running", "awaiting_review", "needs_user"):
                    yield await self._final(sid, "text", f'The browser is currently working on: "{goal}" (status: {st}).')
                    return
                elif st == "done":
                    yield await self._final(sid, "text", f'The browser task "{goal}" has finished.\n\nResult:\n{final or "(completed)"}')
                    return
                elif st in ("error", "stalled", "max_steps", "cancelled", "paused"):
                    yield await self._final(sid, "text", f'The browser task "{goal}" stopped ({st}):\n{final or "no details"}')
                    return

            crun = await self._latest_chat_run(sid)
            if crun:
                st = crun.get("status")
                final = (crun.get("final") or "").strip()
                goal = crun.get("goal") or ""
                if st in ("running", "awaiting_review", "needs_user"):
                    yield await self._final(sid, "text", f'I am currently working on: "{goal}" (status: {st}).')
                    return
                elif st == "done":
                    yield await self._final(sid, "text", f'The task "{goal}" is done.\n\nResult:\n{final or "(completed)"}')
                    return
                elif st in ("error", "failed", "cancelled"):
                    yield await self._final(sid, "text", f'The task "{goal}" stopped ({st}):\n{final or "no details"}')
                    return

            tid = await self._latest_task(sid)
            if tid is None:
                yield await self._final(sid, "text", "You have no tasks running or recorded yet. Use /task <what to build> to start one.")
                return
            ids = [tid]
        if kind == "qa":
            async for ev in self._task_qa(ids[0], text, sid, history):
                yield ev
            return
        for tid in ids[:5]:
            t = await self.st.a.get_task(tid)
            if not t:
                yield await self._final(sid, "text", f"Task #{tid} not found.")
            elif kind == "result":
                if t["status"] in TERMINAL:
                    yield await self._final(sid, "text", f"Result of task #{tid} ({t['status']}):\n{t['result'] or '(none)'}")
                else:
                    yield await self._final(sid, "text", f"Task #{tid} is not finished yet ({t['status']}).")
            else:
                yield await self._final(sid, "task", await self._summary(t), task_id=tid)

    async def _latest_browser_run(self, sid):
        if self.browser_runs is None:
            return None
        try:
            rows = await aio.run_blocking(
                lambda: [r for r in self.browser_runs._store.list(kind=self.browser_runs.KIND, limit=20) if r.get("origin") == f"chat:{sid}"]
            )
            return rows[0] if rows else None
        except Exception:
            return None

    async def _latest_chat_run(self, sid):
        if self.runs is None:
            return None
        try:
            rows = await aio.run_blocking(lambda: [r for r in self.runs.list(kind="chat", limit=20) if r.get("session_id") == sid])
            return rows[0] if rows else None
        except Exception:
            return None

    async def _latest_task(self, sid):
        for m in reversed(await self.st.a.get_chat(sid)):
            if m["kind"] == "task" and m["task_id"]:
                return m["task_id"]
        return await self.st.atx(lambda cn: cn.execute("select max(id) from task").fetchone()[0])

    async def _summary(self, t) -> str:
        rp = await self.st.a.resume_point(t["id"])
        step = f" · step {rp['next_step']}/{len(rp['plan'])}" if rp["plan"] else ""
        out = f"Task #{t['id']} · {t['status']}{step} · {t['cloud_tokens']:,} tokens\n{t['message'][:100]}"
        if t["status"] == "Done" and t["result"]:
            out += f"\nResult:\n{t['result']}"
        elif t["status"] == "Failed":
            out += f"\nFailed: {t['result'] or 'no reason recorded'}"
        return out

    async def _list(self, sid):
        rows = await self.st.atx(lambda cn: cn.execute("select id,status,message from task order by id desc limit 10").fetchall())
        if not rows:
            return await self._final(sid, "text", "You have no tasks yet. Use /task <what to build> to start one.")
        lines = "\n".join(f"#{r['id']} · {r['status']} · {r['message'][:60]}" for r in rows)
        return await self._final(sid, "tasklist", lines)

    async def _task_qa(self, tid, question, sid, history):
        t = await self.st.a.get_task(tid)
        if not t:
            yield await self._final(sid, "text", f"Task #{tid} not found.")
            return
        rp = await self.st.a.resume_point(tid)
        plan = "; ".join(f"[{p.get('weight', 'heavy')}] {p.get('step')}" if isinstance(p, dict) else str(p) for p in rp["plan"]) or "(none yet)"
        trace = (
            "\n".join(f"- {r['agent']}: {(r['thought'] or r['action'] or r['observation'] or '')[:200]}" for r in (await self.st.a.get_trace(tid))[-15:])
            or "(no trace yet)"
        )
        ctx = (
            f"TASK #{tid}\nStatus: {t['status']}\nRequest: {t['message']}\nPlan: {plan}\n"
            f"Tokens: {t['cloud_tokens']}\nResult: {t['result'] or '(none)'}\nRecent trace:\n{trace}"
        )
        async for ev in self._stream_reply("task_qa", f"{ctx}\n\nConversation so far:\n{history}\n\nQuestion: {question}", sid):
            yield ev
