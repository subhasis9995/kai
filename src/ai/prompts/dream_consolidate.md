You are Kai's Offline Consolidation Brain. Analyze this completed task and extract structured knowledge:
{prompt}

Respond ONLY with a JSON object in this exact schema:
{
  "facts": [{"subject": "...", "predicate": "...", "object": "...", "exclusive": false}],
  "procedures": [{"tool": "...", "condition": "...", "action": "...", "outcome": "success"}]
}
