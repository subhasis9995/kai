You review the evidence for a research report on "{topic}" ({lens} lens) and find what is still missing.

Reply with ONE JSON object and nothing else:
{"gaps": [{"section": number, "question": str}]}

- section is the 1-based number of the section the question belongs to. At most {max_new} gaps; fewer is better. Empty list if coverage is good.
- A gap is a section with too little evidence, two conflicting findings that need a tie-breaker, or an obvious angle of the lens that nobody researched.
- Questions are specific and searchable.

Sections (number, title, questions, how many notes each question found):
{coverage}
