import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { get, post, put } from './client';

/** Claude Code delegate (PX-11 `/api/delegate/*`). */
export type DelegateStatus = 'queued' | 'running' | 'done' | 'failed' | 'cancelled' | 'budget_exceeded' | 'interrupted';
export type DelegateMode = 'plan' | 'edit' | 'shell' | 'research';

export interface DelegateJob {
  id: string;
  status: DelegateStatus;
  mode: DelegateMode;
  prompt: string;
  cwd: string;
  cost_usd: number;
  tokens: number;
  transcript?: string;
  result: string | null;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface DelegateSettings {
  roots: string[];
  default_mode: DelegateMode;
  budget_usd: number;
  max_budget_usd: number;
  monthly_usd: number;
  max_concurrent: number;
  available: boolean;
  router: boolean;
  auto_code: boolean;
  auto_analysis: boolean;
  auto_research: boolean;
}

export const isActive = (s: string) => s === 'queued' || s === 'running';

/** Polls while the job is active; the live `delegate_output` bus events feed the same transcript server-side. */
export const useDelegateJob = (id: string) =>
  useQuery({
    queryKey: ['delegate-job', id],
    queryFn: ({ signal }) => get<DelegateJob>(`/api/delegate/jobs/${id}`, signal),
    refetchInterval: (q) => (q.state.data && !isActive(q.state.data.status) ? false : 1500),
  });

export function useCancelDelegate(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => post<DelegateJob>(`/api/delegate/jobs/${id}/cancel`),
    onSuccess: (j) => qc.setQueryData(['delegate-job', id], j),
  });
}

export const useDelegateSettings = () =>
  useQuery({ queryKey: ['delegate-settings'], queryFn: ({ signal }) => get<DelegateSettings>('/api/delegate/settings', signal) });

export function useSaveDelegateSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: Partial<DelegateSettings>) => put<DelegateSettings>('/api/delegate/settings', body),
    onSuccess: (s) => qc.setQueryData(['delegate-settings'], s),
  });
}

export function useStartDelegate() {
  return useMutation({ mutationFn: (body: { prompt: string; cwd: string; session: string }) => post<DelegateJob>('/api/delegate/jobs', body) });
}
