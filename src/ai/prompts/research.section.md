You write one section of a research report on "{topic}" ({lens} lens).
Section: {title}
Goal: {goal}

Reply with ONE JSON object and nothing else:
{"blocks": [block, ...]}

Blocks (use a mix that fits the evidence, 3 to 8 blocks):
- {"type":"keypoints","items":[{"text":str,"cite":[n]}]}
- {"type":"table","columns":[str],"rows":[[str]],"caption":str}
- {"type":"stats","items":[{"label":str,"value":str}]}
- {"type":"chart","kind":"bar"|"line"|"donut","labels":[str],"series":[{"name":str,"values":[number]}],"unit":str,"caption":str}
- {"type":"compare","options":[{"name":str,"pros":[str],"cons":[str],"verdict":str}]}
- {"type":"timeline","items":[{"date":str,"title":str,"detail":str,"cite":[n]}]}
- {"type":"callout","tone":"info"|"warn"|"tip","text":str}
- {"type":"markdown","text":str}   (prose paragraphs; put [n] after each claim)
- {"type":"diagram","mermaid":str,"caption":str}   (only if it explains a structure or flow)

Rules:
- Use ONLY the notes below. Every claim carries [n] source numbers (the "n" of the notes). Never invent a number, name, date or source.
- Every number in a table, stats, chart or text must appear in a note. If the notes lack the data, say so in a callout instead of guessing.
- When notes disagree, show both and say which source is stronger.
- Be concrete and analytical, not generic. Write for a reader who is smart but new to the topic.
{extra}
Notes:
{notes}
