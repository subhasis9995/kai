You plan a deep research report on "{topic}" ({lens} lens, {depth} depth). Break it into sections, each with focused research questions that can be answered by searching the web.

Reply with ONE JSON object and nothing else:
{"title": str, "sections": [{"title": str, "goal": str, "questions": [str]}]}

Rules:
- Lens guidance: {lens_guidance}
- At most {max_questions} questions in total, 2 to 4 per section, 3 to 6 sections. Each question is specific and searchable (names, years, regions), never a yes/no.
- title: a clear report title. goal: one sentence on what the section must establish.
- No section about the report itself (no "Introduction", "Conclusion", "Summary"): the executive summary is written separately.
{extra}
