A research report on "{topic}" exists. The reader asks for more: "{instruction}"

Reply with ONE JSON object and nothing else:
{"questions": [{"section": number | null, "section_title": str, "question": str}]}

- 1 to {max_new} specific, searchable questions that would deliver what was asked.
- section: the 1-based number of an existing section the question extends, or null with a new section_title when the ask is a new angle.

Existing sections:
{outline}
