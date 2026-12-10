---
description: Brainstorm and evaluate options with several researchers, one evaluator and one synthesizer
when_to_use: brainstorming ideas, comparing several options or approaches, researching alternatives and judging them against each other
examples: brainstorm ideas for | compare these options and recommend one | research several approaches and evaluate them | give me different angles on
shape: fanout_join
roles: researcher*3-5, evaluator, synthesizer
join: synthesizer
caps: max_agents=7, parallel=3
---
Each researcher explores the question from a different angle in parallel and hands back findings with sources. The evaluator scores the angles against each other. The synthesizer joins everything into one cited answer, names what is missing, and gives a recommendation.
