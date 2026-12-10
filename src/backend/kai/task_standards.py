"""Engineering standards for plain `/task` work (the same rules as the BMAD build, `kai.build.standards`).

The rules reach the coder CLI through the task folder's CLAUDE.md (`workspace.prepare_task_branch`). When a task is finished,
`enforce` checks the folder with plain file inspection and sends at most `ROUNDS` fix runs for what is still wrong; whatever is left
is noted in the trace. It never fails a task on its own: a reviewer reads the note."""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from . import aio
from .build import standards

log = logging.getLogger("kai.task_standards")
ROUNDS = 2
FIX = (
    "The finished code does not meet the engineering standards in CLAUDE.md. Fix every one of these findings (split large files by "
    "responsibility without changing behaviour, add the missing documentation, README sections, build file, .gitignore, .env.example), "
    "run the tests, and keep the result working:\n<findings>\n{findings}\n</findings>\n"
)


async def enforce(run: Callable[[str], Awaitable], note: Callable[[str, str], object], ws: str, rounds: int = ROUNDS) -> list[dict]:
    """Check `ws`; fix up to `rounds` times through `run(prompt)`; record each step with `note(action, observation)`. Returns what is still open."""
    found = await aio.run_blocking(standards.check, ws)
    done = 0
    while found and done < rounds:
        done += 1
        await aio.run_blocking(note, f"standards fix round {done}", standards.findings_text(found))
        try:
            await run(FIX.format(findings=standards.findings_text(found)[:4000]))
        except Exception as e:  # noqa: BLE001 - a failed fix run never hides the task's own result
            log.warning("standards fix run failed: %s", e)
            await aio.run_blocking(note, "standards fix failed", str(e)[:300])
            break
        found = await aio.run_blocking(standards.check, ws)
    await aio.run_blocking(note, "standards check", standards.render_report(found))
    return found
