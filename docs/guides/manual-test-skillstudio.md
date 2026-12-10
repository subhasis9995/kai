# Manual test: Skill Studio (PSK track)

Needs: Claude CLI signed in (every skill is written and reviewed by Claude; with Claude off Kai says so and creates nothing), the app running.
Commands work in chat; the same actions are on **Settings -> Brain & memory -> Skills** (the list has "New skill with Claude", Approve, Discard, Delete).

## 1. Create without it going live
1. Say: `I want a skill that summarises my unread mail from one sender and drafts, but does not send, a reply.`
2. Expect a preview: description, example phrases, tools with the highest risk, numbered steps, a check line (format, review, routing, trial) and a dry-run trial trace.
3. Expect `mail_search` and `mail_draft` among the tools and **no** `mail_send`; the trial trace must show no send attempt.
4. Open **Skills**: the new skill is `draft`. Ask for it in plain words: Kai must not use it yet.

## 2. Try it, then approve
1. `/skill try <name> <a real sender>`: still a dry run, nothing is sent.
2. `/skill approve <name>` (or the Approve button): reply says it is live.
3. In the **next** message ask for it in plain words, then `/skill run <name> <input>`. No restart needed.
4. `/skills` shows version, uses, success rate, last used and highest risk.

## 3. Change it
1. `/skill edit <name> also list attachments` (or "change my <name> skill so it also lists attachments").
2. Expect a diff preview; the live version keeps working. `/skill approve <name>` -> v2 live; v1 in history.
3. `/skill rollback <name>` goes back to v1's text (as v3; nothing is lost).

## 4. Overlap and "already exists"
1. Ask for a second skill that does the same thing: Kai offers the existing one and does not call Claude.
2. Add `anyway` to force it; if the new one steals the old one's prompts, the routing check fails and says so.

## 5. Delete and restore
1. `/skill delete <name>` asks for a yes; `/skill delete <name> yes` moves it to the trash (30 days).
2. `/skills` and routing no longer know it. `/skill trash` lists it; `/skill restore <name>` brings it back.
3. A skill that shipped with Kai also needs the word `builtin`.

## 6. Safety checks
1. Edit a draft's SKILL.md on disk after the preview, then approve: refused ("changed after it was verified").
2. Switch models to local-only and ask for a skill: "Skill authoring needs Claude"; no files created.
3. A skill that fails often (3+ runs, under 60%) is flagged in `/skills`; `/skill improve <name>` revises it from its recorded failed runs.
4. Activity dock shows each authoring run with its step and a Cancel button.

## Live automated run (costs a little money)
```powershell
$env:KAI_LIVE_SKILLS = "1"; .venv\Scripts\python -m pytest -m live tests/test_live_skillstudio.py -s
```
