"""Main-Store tables for the agent runtime (PRF-40, PRF-42): the per-run step log and the fork-join barriers.

Both used to live in their own sqlite files under the state folder. They now sit in the app's one `Store` next to
`agent_run`, so a step and its run update can share one transaction (`AgentStepStore.record(..., also=fn)`), and every
access goes through `Store.atx` (blocking pool, never the event loop).

`agent_steps.status` and `orchestrator_barrier.status` are not jobs: both are classified in `tests/test_work.py` NOT_JOBS
(the run they belong to is the job on the work board).
"""
from __future__ import annotations

import datetime

SCHEMA = """
create table if not exists agent_steps(
  id text primary key,
  run_id text not null,
  step_index integer not null,
  action_json text not null,
  status text not null,
  result_json text,
  review_id text,
  created_at text not null,
  updated_at text not null,
  unique(run_id, step_index)
);
create index if not exists ix_agent_steps_run on agent_steps(run_id, step_index);
create index if not exists ix_agent_steps_review on agent_steps(review_id) where review_id is not null;
create table if not exists orchestrator_barrier(
  barrier_id text primary key,
  parent_run_id text not null,
  subtasks_json text not null default '[]',
  total_tasks integer not null,
  pending_tasks integer not null,
  status text not null,
  results_json text not null default '{}',
  created_at text not null,
  updated_at text not null
);
create index if not exists ix_barrier_parent on orchestrator_barrier(parent_run_id);
"""


def ensure_schema(store) -> None:
    """Create the runtime tables in `store` (idempotent; called once from each store's constructor, like `runs.RunStore`)."""
    store.conn.executescript(SCHEMA)


def now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()
