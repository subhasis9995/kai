# ADR-026 — Skill Studio: skills authored from chat, verified before they go live

Status: accepted 2026-12-03. Spec: `docs/specs/SPEC-skillstudio.md`.

## Decisions
1. **Claude (H1) authors and reviews every chat-made skill.** New kinds `skill_author` and `skill_review`; `strict_tier` means no fallback to local or Gemini. Claude unavailable -> honest refusal, nothing written.
2. **A skill goes live only after** static lint, independent review, routing test (incl. golden regression), dry-run trial and the user's approval. Verification is bound to the SKILL.md hash.
3. **Playbooks and sandboxed Python** are both allowed. Python runs only in the sandbox; sandbox offline means unverified, so not activatable.
4. **Live without restart**: library changes invalidate the brain catalog immediately (no 60 s TTL wait).
5. **Delete is a move to `skills/.trash/`**, restorable for 30 days.
6. **"100% correct" is not promised.** Code proves format, safety, routing and trace checks; behaviour on unseen input is covered by the trial run, success tracking, pitfalls, improve-offers and rollback.
