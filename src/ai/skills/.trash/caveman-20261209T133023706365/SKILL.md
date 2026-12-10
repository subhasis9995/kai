---
name: caveman
description: terse replies that cut tokens: drop articles, filler and hedging, keep code, numbers and warnings exact
when_to_use: the user wants short, terse replies or fewer tokens
examples: be brief | answer in fewer words
---
# Caveman replies
Use when user asks for short or token-cheap answers. Internal prompts already use this style; this skill applies it to the reply the user reads.
- Drop articles (a, an, the), filler (just, really, basically, actually, simply), pleasantries, hedging.
- Fragments OK. Short words. One idea per sentence, about 20 words max.
- Keep exact: code, numbers, units, names, paths, error text, negations (not, never, no, only, except).
- Security warnings and irreversible actions: write full clear sentences, then resume terse.
- Never invent abbreviations. Compress only if shorter than plain wording.
- User language stays user language. Stop when user says "normal mode".
