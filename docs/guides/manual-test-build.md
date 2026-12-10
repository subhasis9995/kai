# Build (BMAD) - live acceptance and manual checks (PBD-30)

Everything below spends real money on your Claude subscription or API. Do it once, on a scratch idea.

## 0. Before you start
- `claude`, `node` (for `npx`), `uv` and `git` are on PATH (`/build` says which one is missing instead of starting).
- Settings > delegate: the folder where projects may be created is listed in `delegate.roots` (the default workspace is created under the first one).
- Caps (Build page, "Limits and approvals"): keep the spending cap at **6 USD** for the first run. Per run is 2 USD. A small app costs about 3 to 6 USD.

## 1. Automatic live test (about 3-6 USD)
```powershell
$env:KAI_LIVE_BUILD = "1"
.venv\Scripts\python -m pytest -m live tests/test_live_build.py -s
```
Two tests: a whole small Python todo tool from idea to a delivered branch (it requests one change at the PRD gate, then approves every
gate), and a 0.50 USD cap that must stop the job with a reason. The printed `PBD-30 ...` lines go into `docs/eval/ACCEPTANCE.md`.

## 2. By hand in the app (what the test cannot see)
1. In chat type `/build a command line todo tool in Python with tests`. A card with the title and an Open link appears.
2. Open `/build/<id>`: the stepper moves Set up, Brief, PRD; the Log tab shows output; the work board (Activity) shows the same job.
3. At the PRD gate read the PRD in Documents. Type a change, press Request changes; the PRD is rewritten (revision 1 of 3).
4. Approve each gate. At "story breakdown" check the Stories tab lists 2-5 small stories.
5. While a story builds press Pause; it stops after the current step. Resume continues without redoing finished phases.
6. Restart Kai mid-build: the job shows Interrupted; Resume continues.
7. After verify, read `verification/code-review.md`, `e2e-tests.md` and `retrospective.md`; request one change at the last gate and check a fix run happens.
8. When done, open `DELIVERY.md`: branch and run commands are right. Run the commands in the project folder.
9. Do NOT press Push unless you want it; it asks for a remote and a confirmation. Nothing is pushed on its own.

## 3. What to look at and report back
- Real cost per phase (Usage page, feature "build") against the ledger total on the job.
- Did every BMAD skill run headless without asking a question? Note any phase that stalled or asked.
- Did the stall rule or the 3-attempt cap trigger? The stop message should name the story and the reason.
- Anything in the log about denied permissions (add the missing rule to `build/runner.py`).
- Windows: path or `uv run` problems in the ticket scripts (see `docs/analysis/ANALYSIS-bmad-spike-2026-12-02.md`).

## 4. Cleaning up
The project stays in its folder under `delegate.roots`; delete it by hand. The job stays in the list until you stop and remove it from the work board.
