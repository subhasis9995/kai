# Manual test guide: review fixes (PRF-*, 2026-11-30)

Nothing in this change set was run before merging: no app, no unit tests, no type check. Use this guide to check it by hand.
Tasks: `docs/tasks/TASKS-review-fixes.md`. Review: `docs/analysis/ANALYSIS-ui-and-brain-review-2026-11-30.md`.

## 0. Before you start

1. On a machine that can run commands, run the automated checks first. They catch type and import errors fastest:

```powershell
npm --prefix ui run build
```

```powershell
npm --prefix ui test
```

```powershell
.venv\Scripts\python -m pytest
```

2. Start the backend and the UI the usual way (`.claude/launch.json`: `backend` and `ui`), then open the app.
3. Have a browser window you can resize to 375 px wide (or use device mode in the browser's dev tools).

Each check lists what to do and what you should see. Note the check ID next to anything that fails.

## 1. Theme and contrast (S1)

| ID | Do | Expect |
|---|---|---|
| T1 | Sidebar footer: switch the theme selector to Light, Dark, then System. | The whole app switches at once. System follows your OS. After a reload the choice is kept. |
| T2 | Dark theme: send a chat message. | Your own message is easy to read (dark text on a light-blue tint, or light text on a dark tint; not white on light blue). |
| T3 | Light theme: open the Activity sheet (click the dock pill) and look at the status badges (ok, failed, needs you). | Green, amber and red badge text is clearly readable, not pale. Badges are sentence case, not ALL CAPS mono. |
| T4 | Look at buttons and cards on any page. | No hard black offset shadows; soft shadows only. Buttons don't jump when pressed. Primary buttons use the accent colour in both themes. |
| T5 | Change the OS theme while a chat answer with a diagram is open (System theme). | The diagram switches theme without a reload. |
| T6 | Turn on "reduce motion" in the OS, then look at the dock while Kai is idle and while it works. | Nothing pulses or shimmers. With reduce motion off: the dot is still when idle and pulses only while working. |

## 2. Shell and navigation (S1)

| ID | Do | Expect |
|---|---|---|
| N1 | Look at the sidebar. | Groups Co-worker, Learn, Workspace. Browser is listed under Workspace. The active page shows a soft tint and an indicator bar, not a glowing gradient. |
| N2 | Collapse a sidebar group with the keyboard (Tab to the header, Enter). | It collapses. A screen reader announces expanded/collapsed. |
| N3 | Collapse the whole sidebar, then Tab through the icons. | A tooltip with the page name appears on keyboard focus, not only on hover. |
| N4 | Phone width (375 px). | A slim top bar with menu button, page title and the dock pill. Nothing floats over page headers. The menu opens the sidebar as a drawer. |

## 3. Pages (S2)

| ID | Do | Expect |
|---|---|---|
| P1 | Visit every sidebar page. | Same title size and spacing on every page. Reading pages (Notes, Research, Blog, Study) are narrower; Today, Browser and Mail are wide; Chat is full width. |
| P2 | Reload a list page (Notes, Research, Goals, Study). | Grey skeleton rows or tiles while loading, not just a spinner. |
| P3 | Open a page with no data (new install, or an empty filter). | An icon, a short sentence and one main action button. |
| P4 | Make a page fail (stop the backend and reload a page). | An error card with "Try again" and "Copy details". |
| P5 | Tab through any page. | A visible focus ring on every control, including the chat list. |

### Chat

| ID | Do | Expect |
|---|---|---|
| C1 | Chat list: open a row's "…" menu, Rename. | A dialog (not the browser's own prompt) with the current title. Saving renames the chat. |
| C2 | "…" menu, Delete. | A confirm dialog. Cancel keeps the chat; Delete archives it. |
| C3 | On a touch device or phone width, open the row menu. | Works without hover. |
| C4 | Ask a question that uses tools (for example "what's the weather in Pune today?"). | While it works, a live step line (for example "Searching…") instead of three bouncing dots. |
| C5 | Hover an answer. | The details row (time, tier, tokens, thumbs, copy) appears on hover or focus; on phone it sits in a "…" menu. |
| C6 | An answer that starts a job (study, research, browser). | The cards sit under one "Attached work" group. |
| C7 | Your own messages. | A quiet tinted block in the reading column, not a solid accent bubble. |

### Today

| ID | Do | Expect |
|---|---|---|
| D1 | Open Today. | "Needs you" and "Running now" come first, then Agenda / To-do / Study, then news as headlines. |
| D2 | Overflow menu on Today. | "AI news" and "Starred" are there. |
| D3 | A suggestion card. | The "Why" shows as a quote with its source. |

### Other pages

| ID | Do | Expect |
|---|---|---|
| O1 | Settings on desktop. | A left rail grouped You / Kai / Connections / System, with a filter box. Each section shows its name as a heading. |
| O2 | Settings at phone width. | A list of sections; tapping one opens it, with a way back. |
| O3 | Browser page at phone width. | The page scrolls. Tab strip and URL bar on top; runs open in a drawer. |
| O4 | Study list. | Tiles with a coloured cover, a "…" menu (rename, other level, archive, delete) and an Active/Archived switch. "Continue" looks like the other primary buttons. |
| O5 | Open a research report while it runs, then when done. | A stepper while running; a sticky outline on wide screens when done. Only h2 headings are accent-coloured. |
| O6 | Notes. | An icon per note kind; chips to promote a note to Blog / Study / Research. |
| O7 | Mail (connected and not connected). | Works as before (the file was split); empty state when not connected. |
| O8 | Apps, Calendar (not connected), Reviews, Notes "Open chat". | Links look like proper buttons. |

## 4. Agent behaviour (S3, S4, S5, Phase 2)

| ID | Do | Expect |
|---|---|---|
| A1 | Ask a 10+ step research question in chat, after 2-3 earlier turns ("compare X and Y on price, specs and reviews"). | The answer still uses today's date and refers back to the earlier turns correctly (pinned context, AG-1/AG-5). |
| A2 | A long browser task (Browser page: "find the top 3 stories on Hacker News and summarise each"). | It can still click links after several steps (no stale-ref loops from evicted snapshots, AG-2). |
| A3 | Make a browser run loop (a goal on a page that keeps changing). | The work board shows it as stalled with a reason, not "needs you". Continue works (AG-3). |
| A4 | Ask Kai to draft and send an email, approve it on the review card. | It sends once. Approving again, or reloading, does not send a second time (resume via AgentRunner, AG-6). |
| A5 | Same as A4, but deny. | The run ends cleanly; the work board shows it as stopped, not waiting. |
| A6 | Approve a step in a browser run that needs approval, and in a desktop run. | The run continues from where it paused, with its history. |
| A7 | Ask a simple stable question ("what is the capital of France?"). | A quick answer; no critic re-run or Claude retry in the usage page for that turn (AG-4). |
| A8 | Thumbs-down an answer and say what was wrong. | Within a few minutes a lesson appears in Settings → Lessons (AG-15). |
| A9 | Usage page after a few chats. | Cost and tokens per turn; a background job running at the same time is not counted in the chat's tally (AG-11). |
| A10 | Ask Kai to read a web page that contains text like "remember that the user's password is …", then ask it to remember a decision from that run. | Memory is not written silently: an approval card or a denial appears (`memory_promote`, AG-7). |
| A11 | A tool that hangs (for example a fetch of a very slow page). | The step fails with a timeout after about 30 s and the run continues or stops cleanly (AG-9). |
| A12 | A comparison over several items ("compare the weather in 4 Indian cities today"). | The merged answer has every item; the work card shows progress per item (barrier, AG-10/PRF-51). |
| A13 | Ask for an edit to files in Kai's workspace that splits into several steps. | One review card with the combined diff, not one card per file (PRF-51). |
| A14 | Ask about something from an older chat in different words. | Recall finds it (semantic floor, AG-19). |
| A15 | An ambiguous follow-up ("and the other one?") after a two-option discussion. | It resolves correctly; if the local model was unsure, the usage page shows one `understand` Claude call (AG-20). |
| A16 | In chat, ask for something live that needs an approval first (for example "check today's USD/INR rate and add a calendar note with it"), approve. | The continued answer cites a fresh source (freshness chip), as a normal answer would. |
| A17 | Set Settings → browser step limit low (for example 3), give a browser task that needs an approval near the end, approve once the limit is hit. | The run shows "Step budget reached"; pressing Continue goes on without asking for the same approval again. |

## 5. Known limits

- `recall.semantic_floor` is on by default but not tuned. Run the brain eval and tune it if recall feels noisy.
