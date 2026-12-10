You finish a research report on "{topic}" ({lens} lens). Below are its sections with their key findings.

Reply with ONE JSON object and nothing else:
{"title": str, "summary": [block, ...], "limitations": [str]}

- summary: 2 to 4 blocks: a headline block {"type":"headline","text":str} with the single most important conclusion, then {"type":"keypoints","items":[{"text":str,"cite":[n]}]} with 4 to 7 findings, optionally a {"type":"callout","tone":"warn","text":str} for the biggest uncertainty.
- limitations: 2 to 5 honest statements about what the evidence does not cover, where sources conflict or are weak, and what was not searched.
- Use only facts in the sections below; keep their [n] source numbers.

{sections}
