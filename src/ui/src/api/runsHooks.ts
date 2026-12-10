import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { get, post } from './client';

/** Generic across every `RunStore`-backed run kind (PC-23/C-R5): browser today, desktop (PC-35),
 * routine/chat as they land. Not the browser-only `/api/browser/runs/{id}` shape in `browserHooks.ts`
 * (which stays as-is for the existing Browser page) - this is the new generic `GET /api/runs` surface. */
export type RunStatus = 'awaiting_plan' | 'running' | 'awaiting_review' | 'needs_user' | 'paused' | 'done' | 'error' | 'max_steps' | 'stalled' | 'cancelled';

/** One step of a run's trace. Adapters don't agree on shape (C-R5 is generic across `kind`, not
 * byte-identical): browser's `BrowserAgent.run` (src/kai/browser/agent.py `on_step`) appends a flat
 * `{step, tool, status, code, args, target}` row per step with no `type` field at all; desktop's
 * `_drive` (src/kai/desktop/runs.py) appends `type`-tagged rows instead (`tool_call`/`tool_result`/
 * `review`/`needs_user`/`error`). No adapter currently emits an `escalated`-typed trace entry (checked
 * both: browser's `on_escalate` only fires a live `browser_step` bus event, never appended to the
 * persisted `trace`; desktop's `_drive` doesn't forward `Cognition`'s `escalated` event at all) - the
 * shape is declared here so the UI can render one if a future adapter starts emitting it. Every field
 * is optional so an unrecognized shape (or a genuine future `kind="code"`, which does not exist as a
 * backend concept yet) still renders instead of crashing. */
export interface RunTraceEntry {
  type?: string;
  step?: number;
  tool?: string;
  args?: Record<string, unknown>;
  response?: unknown;
  status?: string;
  code?: string | null;
  target?: { role: string; name: string } | null;
  review_id?: string | null;
  reason?: string;
  error?: string;
  to?: string;
  [extra: string]: unknown;
}

export interface RunSummary {
  id: string;
  kind: string;
  goal: string;
  status: RunStatus;
  final: string;
  session_id: string | null;
  review_id: string | null;
  reason: string;
  steps: number;
  escalated: number;
  tainted: number;
  taint_sources: string[];
  created: string;
  updated: string;
}
export interface RunPlan {
  steps: { title: string }[];
  revised: boolean;
  issues: string[];
  status: 'proposed' | 'approved' | 'rejected';
}
export interface Run extends RunSummary {
  history: string[];
  trace: RunTraceEntry[];
  plan?: RunPlan | null;
}

export const usePlanDecision = (id: string) => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (verb: 'approve' | 'reject') => post<{ status: string }>(`/api/plans/${id}/${verb}`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['run', id] }),
  });
};

const TERMINAL: RunStatus[] = ['done', 'error', 'cancelled'];
export const isTerminal = (s?: RunStatus) => !!s && TERMINAL.includes(s);

/** `GET /api/runs/{id}` (full row: history + trace). Polls while the run isn't terminal - this is a
 * deliberate "polling is enough for v1" choice (see RunTheatre.tsx's header comment for why): the DB
 * row itself is only re-persisted at pause/terminal boundaries by every current adapter (`_execute`/
 * `_drive` build `history`/`trace` in memory and save once per resume cycle), so even wiring the
 * ephemeral `browser_step`/`desktop_step` bus events would need new `EventMap` entries generated from
 * a backend schema change - out of scope for this frontend-only task. */
export const useRun = (id: string | null | undefined) =>
  useQuery({
    queryKey: ['run', id],
    queryFn: ({ signal }) => get<Run>(`/api/runs/${id}`, signal),
    enabled: !!id,
    refetchInterval: (q) => (isTerminal(q.state.data?.status) ? false : 2_000),
  });

export const useRuns = (kind?: string, status?: string) =>
  useQuery({
    queryKey: ['runs', kind, status],
    queryFn: ({ signal }) => {
      const qs = new URLSearchParams();
      if (kind) qs.set('kind', kind);
      if (status) qs.set('status', status);
      const s = qs.toString();
      return get<{ runs: RunSummary[] }>(`/api/runs${s ? `?${s}` : ''}`, signal);
    },
    refetchInterval: 5_000,
  });
