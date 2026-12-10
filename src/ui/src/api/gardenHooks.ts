import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { AgentReview } from './agentStudioHooks';
import { del, get, post } from './client';

/** The Garden (docs/analysis/ANALYSIS-garden-2026-12-04.md): skills and agents with how they connect. One read, no model call. */
export type GardenOrigin = 'chat' | 'built-in' | 'learned';
export interface GardenItem {
  kind: 'agent' | 'skill';
  name: string;
  title: string;
  description: string;
  status: string;
  version?: number | null;
  uses: number;
  success_rate?: number | null;
  last_used?: string;
  risk: string;
  origin: GardenOrigin;
  created_at: string;
  staged: boolean;
  weak: boolean;
  carries: string[];
  carried_by: string[];
  works_in: string[];
  tools: string[];
  pattern?: string;
  members?: string[];
  called_by?: string[];
}
export interface Garden { agents: GardenItem[]; skills: GardenItem[] }

export const useGarden = (enabled = true) => useQuery({ queryKey: ['garden'], queryFn: ({ signal }) => get<Garden>('/api/garden', signal), enabled });

export interface GardenRun {
  id: string;
  kind: 'agent' | 'skill';
  name: string;
  task: string;
  output: string;
  status: string;
  cost_usd: number;
  at: string;
  session: string;
  message_id: number | null;
}
const RUNNING = ['planning', 'running', 'awaiting_plan', 'waiting'];
/** What each agent or skill was last asked and what it answered. Polls while one of the runs is still going. */
export const useGardenRuns = (kind?: 'agent' | 'skill', name?: string) =>
  useQuery({
    queryKey: ['garden-runs', kind ?? '', name ?? ''],
    queryFn: ({ signal }) => get<{ runs: GardenRun[] }>(`/api/garden/runs?kind=${kind ?? ''}&name=${encodeURIComponent(name ?? '')}`, signal),
    refetchInterval: (q) => (q.state.data?.runs.some((r) => RUNNING.includes(r.status)) ? 3000 : false),
  });

/* ---------- PG-04: make and mend. One set of calls for agents and skills; approval is only ever a person's click. ---------- */
export type GardenKind = 'agent' | 'skill';
const base = (kind: GardenKind) => (kind === 'agent' ? '/api/agents' : '/api/skills');
export interface MakeResult { kind: string; name?: string; passed?: boolean; text?: string; message?: string }
export interface TrashRow { name: string; description?: string }

/** The text of a change waiting for approval, so it can be read before it goes live. */
export const useStagedText = (kind: GardenKind, name: string, enabled: boolean) =>
  useQuery({ queryKey: ['garden-pending', kind, name], queryFn: ({ signal }) => get<{ text: string }>(`/api/garden/pending?kind=${kind}&name=${encodeURIComponent(name)}`, signal), enabled });

/** What was deleted and can still come back (30 days). Only read when the Trash is opened. */
export const useGardenTrash = (enabled: boolean) =>
  useQuery({
    queryKey: ['garden-trash'],
    enabled,
    queryFn: async ({ signal }) => {
      const [a, s] = await Promise.all([get<{ trash: TrashRow[] }>('/api/agent-trash', signal), get<{ trash: TrashRow[] }>('/api/skill-trash', signal)]);
      return [...a.trash.map((t) => ({ ...t, kind: 'agent' as const })), ...s.trash.map((t) => ({ ...t, kind: 'skill' as const }))];
    },
  });

export function useGardenMake() {
  const qc = useQueryClient();
  const inv = () => {
    for (const k of ['garden', 'garden-review', 'skill-versions', 'garden-pending', 'garden-trash', 'agents', 'agent', 'skills', 'skill', 'agent-trash', 'agent-pipelines', 'agent-inspect']) void qc.invalidateQueries({ queryKey: [k] });
  };
  return {
    author: useMutation({ mutationFn: (v: { kind: GardenKind; request: string }) => post<MakeResult>(`${base(v.kind)}/author`, { request: v.request }), onSuccess: inv }),
    revise: useMutation({ mutationFn: (v: { kind: GardenKind; name: string; request: string }) => post<MakeResult>(`${base(v.kind)}/${v.name}/revise`, { request: v.request }), onSuccess: inv }),
    approve: useMutation({ mutationFn: (v: { kind: GardenKind; name: string }) => post<{ message: string }>(`${base(v.kind)}/${v.name}/approve`), onSuccess: inv }),
    discard: useMutation({ mutationFn: (v: { kind: GardenKind; name: string }) => post<{ message: string }>(`${base(v.kind)}/${v.name}/discard`), onSuccess: inv }),
    remove: useMutation({ mutationFn: (v: { kind: GardenKind; name: string }) => del<{ message: string }>(`${base(v.kind)}/${v.name}`), onSuccess: inv }),
    restore: useMutation({ mutationFn: (v: { kind: GardenKind; name: string }) => post<{ message: string }>(`${base(v.kind)}/${v.name}/restore`), onSuccess: inv }),
    review: useMutation({ mutationFn: (v: { kind: GardenKind; name: string }) => post<AgentReview>(`${base(v.kind)}/${v.name}/review`) }),
    trial: useMutation({ mutationFn: (v: { kind: GardenKind; name: string; request: string }) => post<{ name: string; passed: boolean; text: string }>(`${base(v.kind)}/${v.name}/trial`, { request: v.request }) }),
    rollback: useMutation({ mutationFn: (v: { name: string; target_version: number }) => post(`/api/skills/${v.name}/rollback`, { target_version: v.target_version }), onSuccess: inv }),
    pause: useMutation({ mutationFn: (v: { name: string; on: boolean }) => post(`/api/skills/${v.name}/${v.on ? 'disable' : 'enable'}`), onSuccess: inv }),
  };
}

/** The checks of a draft or a staged change, read as soon as it is selected, so approval is never blind. */
export const useWaitingReview = (kind: GardenKind, name: string, enabled: boolean) =>
  useQuery({ queryKey: ['garden-review', kind, name], queryFn: () => post<AgentReview>(`${base(kind)}/${name}/review`), enabled, staleTime: 0 });
