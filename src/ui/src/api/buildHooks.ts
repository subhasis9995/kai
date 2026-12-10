import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError, get, post, put } from './client';

/** BMAD build jobs (kai.build, SPEC-build). Shapes mirror `BuildStore.get_job` plus the ticket board the API adds. */
export type BuildStatus = 'queued' | 'running' | 'awaiting_approval' | 'paused' | 'blocked' | 'done' | 'failed' | 'cancelled' | 'interrupted';
export type BuildPhase = 'bootstrap' | 'brief' | 'prd' | 'ux' | 'architecture' | 'stories' | 'build' | 'verify' | 'deliver';
export const ACTIVE_BUILD: BuildStatus[] = ['queued', 'running'];
export const isActiveBuild = (s: BuildStatus | undefined) => !!s && ACTIVE_BUILD.includes(s);
export const isResumableBuild = (s: BuildStatus | undefined) => s === 'paused' || s === 'blocked' || s === 'failed' || s === 'interrupted';
export const isLiveBuild = (s: BuildStatus | undefined) => isActiveBuild(s) || s === 'awaiting_approval' || s === 'paused';

export interface BuildCardInfo {
  ref: string;
  title: string;
  status: string;
  epic: string;
  blocked_reason: string;
  hitl: boolean;
  after: string[];
}
export interface BuildColumn {
  id: string;
  title: string;
  cards: BuildCardInfo[];
}
export interface BuildBoard {
  initiative: string;
  columns: BuildColumn[];
  total: number;
  done: number;
  progress: number;
  complete: boolean;
  ready: string[];
  blocked: { ref: string; reason: string }[];
  problems: string[];
  open_questions: number;
}
export interface BuildFlags {
  gates?: string[];
  gate?: string;
  ux?: boolean;
  done?: BuildPhase[];
  stories?: { done: number; total: number };
  summary?: { stories: number; done: number; progress: number; branch?: string; run?: string[]; doc?: string };
  pushed?: { remote: string; branch: string };
  stopped_story?: string;
}
export interface BuildJob {
  id: string;
  session: string;
  title: string;
  idea: string;
  workspace: string;
  status: BuildStatus;
  phase: BuildPhase;
  step: string;
  cost: number;
  error: string;
  flags: BuildFlags;
  created_at: string;
  updated_at: string;
  board?: BuildBoard | null;
  board_error?: string;
  tail?: string;
}
export interface BuildArtifact {
  path: string;
  size: number;
}
export interface BuildSettings {
  budget_usd: number;
  budget_max_usd: number;
  all_gates: string[];
  run_usd: number;
  wall_minutes: number;
  gates: string[];
}

const refresh = (qc: ReturnType<typeof useQueryClient>) => {
  void qc.invalidateQueries({ queryKey: ['build'] });
  void qc.invalidateQueries({ queryKey: ['work'] });
};

export const useBuildJobs = () =>
  useQuery({
    queryKey: ['build', 'list'],
    queryFn: ({ signal }) => get<{ jobs: BuildJob[] }>('/api/build', signal),
    refetchInterval: (q) => (q.state.data?.jobs.some((j) => isActiveBuild(j.status)) ? 3000 : false),
  });

export const useBuildJob = (id: string) =>
  useQuery({
    queryKey: ['build', id],
    queryFn: ({ signal }) => get<BuildJob>(`/api/build/${id}`, signal),
    refetchInterval: (q) => (isActiveBuild(q.state.data?.status) ? 2500 : false),
  });

export const useBuildArtifacts = (id: string, version: string) =>
  useQuery({
    queryKey: ['build', id, 'artifacts', version],
    queryFn: ({ signal }) => get<{ artifacts: BuildArtifact[] }>(`/api/build/${id}/artifacts`, signal),
  });

/** The artifact endpoint answers markdown text, not JSON, so it does not go through `api`. */
export const useBuildArtifact = (id: string, path: string | null, status: BuildStatus | undefined) =>
  useQuery({
    queryKey: ['build', id, 'artifact', path, status],
    enabled: !!path,
    queryFn: async ({ signal }) => {
      const res = await fetch(`/api/build/${id}/artifact?path=${encodeURIComponent(path ?? '')}`, { signal, credentials: 'same-origin' });
      if (!res.ok) throw new ApiError('Could not read this document.', res.status);
      return res.text();
    },
  });

export function useStartBuild() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (v: { idea: string; title?: string }) => post<BuildJob>('/api/build', v), onSuccess: () => refresh(qc) });
}

export type BuildAction = 'approve' | 'pause' | 'resume' | 'cancel';
export function useBuildAction() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: ({ id, action }: { id: string; action: BuildAction }) => post<BuildJob>(`/api/build/${id}/${action}`), onSuccess: () => refresh(qc) });
}

export function useRequestChanges() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: ({ id, comment }: { id: string; comment: string }) => post<BuildJob>(`/api/build/${id}/changes`, { comment }), onSuccess: () => refresh(qc) });
}

export const useBuildSettings = () => useQuery({ queryKey: ['build', 'settings'], queryFn: ({ signal }) => get<BuildSettings>('/api/build/settings', signal) });

export function useSaveBuildSettings() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (v: Partial<Pick<BuildSettings, 'budget_usd' | 'run_usd' | 'wall_minutes' | 'gates'>>) => put<BuildSettings>('/api/build/settings', v), onSuccess: () => void qc.invalidateQueries({ queryKey: ['build', 'settings'] }) });
}

export function usePushBuild() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: ({ id, remote }: { id: string; remote: string }) => post<BuildJob>(`/api/build/${id}/push`, { remote, confirm: true }), onSuccess: () => refresh(qc) });
}

/** The text a document had before the last "request changes" rewrote it; the query is disabled-quiet (null) when there is none. */
export const useBuildArtifactPrevious = (id: string, path: string | null, version: string) =>
  useQuery({
    queryKey: ['build', id, 'artifact-previous', path, version],
    enabled: !!path,
    retry: false,
    queryFn: async ({ signal }) => {
      const res = await fetch(`/api/build/${id}/artifact/previous?path=${encodeURIComponent(path ?? '')}`, { signal, credentials: 'same-origin' });
      if (res.status === 404) return null;
      if (!res.ok) throw new ApiError('Could not read the earlier version.', res.status);
      return res.text();
    },
  });
