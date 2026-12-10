---
description: Plan an application as a reviewed chain: brief, requirements, architecture, then an independent review
when_to_use: planning a new application or feature before any code is written, a reviewed design from an idea
examples: plan an app for | write the brief, requirements and architecture for | design this product and review the design
shape: pipeline
roles: analyst, product-manager, architect, reviewer
order: analyst, product-manager, architect, reviewer
caps: max_agents=4, revisions=2
---
Each stage reads the previous stage's output as data. The reviewer ends with a verdict line; a `needs_revision` verdict sends the architect back once or twice, never more. The `/build` job uses the same personas phase by phase and writes the code; this playbook only plans and reviews.
