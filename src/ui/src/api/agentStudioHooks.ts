import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { get, post } from './client';

/** The Agents page (PTM-80..83): the pipeline map, one agent's file, its review, a trial, and a real one-member run. */
export interface RoleCell { role_id: string; min: number; max: number; title: string; exists: boolean; status: string }
export interface TeamPipeline {
  name: string;
  description: string;
  when_to_use: string;
  examples: string[];
  shape: 'pipeline' | 'fanout_join' | 'debate';
  caps: Record<string, number>;
  rounds?: number | null;
  note: string;
  columns: RoleCell[][];
}
export interface BuildPhase { phase: string; role_id: string; exists: boolean }
export interface Pipelines { teams: TeamPipeline[]; build: BuildPhase[] }

export interface AgentFile { name: string; text: string; status: string; version?: number; uses?: number; success_rate?: number; source?: string; description?: string }
export interface ReviewFinding { level: 'error' | 'warning'; code: string; message: string }
export interface AgentReview {
  name: string;
  ok: boolean;
  max_risk: string;
  verified: boolean | null;
  findings: ReviewFinding[];
  status: string;
  version?: number;
  uses?: number;
  success_rate?: number | null;
  staged: boolean;
}
export interface TeamRunRow {
  id: string;
  status: string;
  task: string;
  step: string;
  answer: string;
  error: string;
  cost_usd: number;
  shape: string;
  source: string;
  members: { id: string; title: string; status: string; step: string }[];
}
export const RUN_ACTIVE = ['planning', 'running'];

export const usePipelines = () => useQuery({ queryKey: ['agent-pipelines'], queryFn: ({ signal }) => get<Pipelines>('/api/agent-pipelines', signal) });
export const useAgentFile = (name: string | null) =>
  useQuery({ queryKey: ['agent', name], queryFn: ({ signal }) => get<AgentFile>(`/api/agents/${name}`, signal), enabled: !!name });

export function useAgentTools() {
  const qc = useQueryClient();
  const inv = () => {
    void qc.invalidateQueries({ queryKey: ['agents'] });
    void qc.invalidateQueries({ queryKey: ['agent'] });
    void qc.invalidateQueries({ queryKey: ['agent-pipelines'] });
  };
  return {
    review: useMutation({ mutationFn: (name: string) => post<AgentReview>(`/api/agents/${name}/review`) }),
    trial: useMutation({ mutationFn: (v: { name: string; request: string }) => post<{ name: string; passed: boolean; text: string }>(`/api/agents/${v.name}/trial`, { request: v.request }) }),
    run: useMutation({ mutationFn: (v: { name: string; task: string }) => post<{ kind: string; message: string; run_id: string }>(`/api/agents/${v.name}/run`, { task: v.task }) }),
    revise: useMutation({ mutationFn: (v: { name: string; request: string }) => post<{ kind: string; name: string; passed?: boolean; text?: string }>(`/api/agents/${v.name}/revise`, { request: v.request }), onSuccess: inv }),
  };
}

export const useTeamRun = (id: string | null) =>
  useQuery({
    queryKey: ['team-run', id],
    queryFn: ({ signal }) => get<TeamRunRow>(`/api/teams/runs/${id}`, signal),
    enabled: !!id,
    refetchInterval: (q) => (q.state.data && !RUN_ACTIVE.includes(q.state.data.status) && q.state.data.status !== 'awaiting_plan' ? false : 2000),
  });

export function useTeamRunActions() {
  const qc = useQueryClient();
  const inv = () => void qc.invalidateQueries({ queryKey: ['team-run'] });
  return {
    approve: useMutation({ mutationFn: (id: string) => post(`/api/teams/runs/${id}/approve-plan`), onSuccess: inv }),
    cancel: useMutation({ mutationFn: (id: string) => post(`/api/teams/runs/${id}/cancel`), onSuccess: inv }),
  };
}
