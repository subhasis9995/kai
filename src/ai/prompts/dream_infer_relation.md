Determine the semantic relationship between two entities from the provided episode excerpts.

Entity A: {a} ({a_type})
Entity B: {b} ({b_type})

Episode excerpts:
{excerpts}

Instructions:
- State a concise snake_case predicate expressing the relationship from Entity A to Entity B (or null if no relationship is stated).
- Rule: Output null unless the excerpts directly state the relation between {a} and {b}.
- Output ONLY valid JSON matching this schema:
{"predicate": "snake_case or null", "confidence": 0.0-1.0}
