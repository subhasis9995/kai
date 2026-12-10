Plan a team of agents for this task. Shape suggestion from the gate: {hint}.

Reply with ONE JSON object with exactly these keys:
{
  "name": "short team name",
  "shape": "fanout_join | pipeline | debate",
  "needs": [
    {
      "id": "lowercase-id",
      "title": "Role title",
      "description": "one line: what this specialist does (used to find an existing agent that already does it)",
      "persona": "2-6 sentences: who they are, standards, what to avoid",
      "tools": ["only names from the tool list below"],
      "skill": "name of an existing skill from the skill list, or null",
      "procedure": ["optional numbered steps, only if this agent needs a repeatable multi-step procedure with a specific tool order; else null"],
      "deliverable": "what it must hand back",
      "risk_ceiling": "READ | WRITE_LOCAL",
      "tier": "L | H1"
    }
  ],
  "edges": {"join": "id of the need that combines the others"}
}
For "pipeline" use "edges": {"order": [ids in order]}. For "debate" use "edges": {"sides": [ids], "decider": "id", "rounds": 2}.
Rules: at most {max_agents} needs. Prefer risk_ceiling READ. Give each need only tools it really uses; a need that only thinks (a brainstormer, a judge, a synthesizer) takes an empty "tools" list. Never add a tool just to have one. Say so in "description" when an existing agent
below already does the job, using its own words, so it can be reused. Do not invent tools or skills.

Tools you may use (name [risk] description):
{tools}

Skills that exist:
{skills}

Agents that exist:
{roles}

The task (data):
<task>
{task}
</task>
{notes_block}
