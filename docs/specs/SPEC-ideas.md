# SPEC — Ideas for you (IX-*)

Status: proposed 2026-10-08. Tasks: `docs/tasks/TASKS-ideas.md`.

## Why

Today's "Ideas" tile was meaningless to the user:

- **Idle brain** (`idle.py`) wrote ideas from an empty profile plus the last 5 chat questions. One old question
  ("Darjeeling trip") produced 10 of 18 ideas. It also invented a live price ("USD to INR ₹83.50"), which the
  freshness rule forbids.
- **Dream counterfactuals** (`dream.py`) turned the knowledge graph of old test tasks (a snake game, node permission
  errors) into "💭 what if" engineering ideas and put them on Today.
- **The profile is empty.** `name`, `city`, `interests` are all blank, and onboarding (`Welcome.tsx`) never asks who
  the user is, so no install can personalise ideas.

## What the user wants (first user, 2026-10-08)

35, works in generative AI at Accenture. Ideas worth seeing:

1. **App gap** - a new Android app that fills a real market gap.
2. **Solo venture** - a business one person can start with AI.
3. **Learn now** - a hot AI topic or skill worth learning this week.
4. **Open source** - a new open-source AI tool, GitHub repo or project spotted recently.
5. **Act on events** - a global or India event, plus a concrete action they can take because of it.

Never: repeats of a stale topic, ideas about old internal tasks, made-up numbers, unreadable dumps.

## Specs

### IX-P Profile ("About you")
- **IX-P1:** `Profile` gains `role`, `industry`, `employer` (optional), `experience_years`, `goals` (free text, "what I
  am trying to do this year"), `lenses` (list from the IX-L catalogue, ordered), `avoid` (free-text topics to skip).
  Existing fields stay. Stored locally only.
- **IX-P2:** **Role presets** fill in default lenses: Developer/AI engineer, Student, Founder/solo, Manager,
  Creator, Home/family, Other. The user can change any of them.
- **IX-P3:** Editable at any time in Settings → Profile. Changing lenses takes effect at the next idea run.
- **IX-P4:** The profile is sent to a model only as a short role + lens summary. Mail, chat text and memory are never
  sent to the cloud tier for ideas.

### IX-O Onboarding
- **IX-O1:** `Welcome.tsx` gets a first step, **"About you"**: role preset chips, a role/industry line, "what are you
  working towards?", and lens chips (multi-select, with a preview of one example idea per lens). The step is
  skippable, as all steps are.
- **IX-O2:** An existing user with an empty profile sees one Today card, **"Tell Kai about you (2 min)"**, linking to
  the same form. No generic ideas are generated until a role or at least one lens is set.
- **IX-O3:** After the first week, the preference model (PD-72) proposes lens changes from feedback ("You skip most
  Learn-now ideas - show fewer?"). It only proposes; the user decides.

### IX-S Signals (fresh, fetched, dated)
Each lens reads real sources fetched that day. Sources go through `feeds.py` / `articles.py`, with the egress guard
and dedupe.

| Lens | Signals |
|---|---|
| App gap | Reddit RSS search "is there an app" / r/androidapps / r/SideProject; Product Hunt feed; Play Store category charts (titles only) |
| Solo venture | Product Hunt, Indie Hackers, HN "Show HN", today's India business cards |
| Learn now | today's AI news cards (already summarised from articles), HF trending papers |
| Open source | GitHub trending (daily, Python/TS/AI topics), Hugging Face trending models/spaces |
| Act on events | today's news cards (politics, business, tech, good news) |

- **IX-S1:** Every signal keeps `url`, `source`, `published`, and a summary from `stories.summarise` (L tier).
- **IX-S2:** A source that fails is skipped and logged. A lens with no fresh signals produces no idea that day
  (no filler).

### IX-G Generation
- **IX-G1:** One run per day, after `morning_brief` and `ai_research`. Signals for each enabled lens are ranked by
  freshness and relevance to the profile (embedding similarity to role + goals).
- **IX-G2:** The writer is **H1 (Claude, via the gateway, metered in the usage ledger)**: creative synthesis across
  sources is planning-class work (ADR-008 D1). One call writes all lenses. If the call fails or the budget stops it,
  the run falls back to L (local) with the same prompt and labels the ideas "local model".
- **IX-G3:** Each idea is JSON with `lens`, `title` (≤70 chars), `why_now` (what changed, citing signal numbers),
  `why_you` (tie to the profile), `first_step` (a concrete action of 1 hour or less), `effort` (S/M/L) and
  `sources` (≥1 signal from the last 7 days).
- **IX-G4:** **Guards:** reject any idea with no cited signal; any number or price not present in the cited signal
  text; a title similar (cosine >0.85) to any idea of the last 30 days; or a topic the user dismissed in the last 30
  days or listed under `avoid`. Rejected lenses stay empty rather than retried with filler.
- **IX-G5:** At most one idea per lens per day (5/day).

### IX-T Today UI
- **IX-T1:** The Ideas tile becomes a deck in the same style as the News card. Lens tabs on top (App gap · Venture ·
  Learn · Open source · Act). Each page shows the title, a "Why now" line with source chips, "Why you", a first-step
  checklist line, and an effort badge.
- **IX-T2:** Actions: 👍 More like this, 👎 Not for me (asks for an optional reason: topic / lens / quality),
  "Save to goals" (creates a goal or to-do from `first_step`), and "Discuss".
- **IX-T3:** "For you" keeps Top 3 and the routine cards only.

### IX-R Retire
- **IX-R1:** Idle-brain ideas are off by default (setting kept for anyone who wants nudges). They never write
  live facts.
- **IX-R2:** Dream counterfactuals move to Settings → Brain ("Brain notes"); they never post to Today.
- **IX-R3:** The starter routine "Mail triage" is removed (done 2026-10-08). Mail gets its own section later.

### IX-F Feedback loop
- **IX-F1:** Thumbs and dismiss reasons adjust lens weights (0.3..2.0) and add topic cooldowns. A lens with weight
  < 0.5 for 14 days is proposed for removal (IX-O3).
- **IX-F2:** A weekly "Your ideas this week" line in the Sunday review: kept, saved to goals, dismissed.
