import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { del, get, patch, post, put } from './client';
import type { Receipt, Review } from './agentHooks';

export interface Identity {
  name: string;
  tone: string;
  avatar: string;
  color: string;
  terse: boolean;
  answer_view?: 'smart' | 'rules' | 'off';   // ADR-013: how replies are laid out
  colors: string[];
}
export interface ActivityItem {
  kind: string;                 // browser | task | pdf | review | handoff | stock | delegate | desktop | ...
  id: string | number;
  title: string;
  link: string;
  source?: string;              // which job source owns it (runs, tasks, stocks, delegate): used for Cancel
  status?: string;
  step?: string;
  progress?: number | null;
  started?: string | null;
  session?: string | null;
  cancel?: boolean;
}
export interface Activity {
  status: 'idle' | 'working' | 'needs_you' | 'paused';
  headline: string;
  paused: boolean;
  reason: string;
  running: ActivityItem[];
  needs_you: ActivityItem[];
  recent?: ActivityItem[];      // finished in the last minute or two
  reviews: Review[];
  receipts: Receipt[];
}
export interface Thread {
  id: string;
  title: string;
  archived: number;
  updated_at: string;
  is_main?: boolean;
}
export interface AppInfo {
  id: string;
  name: string;
  group: string;
  description: string;
  status: 'connected' | 'ready' | 'needs_setup' | 'error' | 'off';
  detail: string;
  capabilities: { tool: string; risk: string }[];
  manage_link: string;
  testable: boolean;
}

export const useIdentity = () => useQuery({ queryKey: ['identity'], queryFn: ({ signal }) => get<Identity>('/api/identity', signal), staleTime: 60_000 });
export function useSetIdentity() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (b: Partial<Omit<Identity, 'colors'>>) => put<Identity>('/api/identity', b), onSuccess: (d) => qc.setQueryData(['identity'], d) });
}
export const useActivity = () => useQuery({ queryKey: ['activity'], queryFn: ({ signal }) => get<Activity>('/api/agent/activity', signal), refetchInterval: 4000 });

export const useThreads = () => useQuery({ queryKey: ['threads'], queryFn: ({ signal }) => get<{ threads: Thread[]; main: string | null }>('/api/chat/threads', signal) });
export const useArchived = (enabled: boolean = true) => useQuery({ queryKey: ['threads-archived'], queryFn: ({ signal }) => get<{ threads: Thread[] }>('/api/chat/archived', signal), enabled });
export function useThreadActions() {
  const qc = useQueryClient();
  const inv = () => {
    for (const k of ['threads', 'threads-archived', 'sessions']) void qc.invalidateQueries({ queryKey: [k] });
  };
  return {
    rename: useMutation({ mutationFn: (b: { id: string; title: string }) => patch(`/api/chat/sessions/${b.id}`, { title: b.title }), onSuccess: inv }),
    archive: useMutation({ mutationFn: (id: string) => del(`/api/chat/sessions/${id}`), onSuccess: inv }),
    restore: useMutation({ mutationFn: (id: string) => post(`/api/chat/sessions/${id}/restore`), onSuccess: inv }),
    forever: useMutation({ mutationFn: (id: string) => del(`/api/chat/sessions/${id}/permanent?confirm=true`), onSuccess: inv }),
    setMain: useMutation({ mutationFn: (id: string) => put(`/api/chat/sessions/${id}/main`), onSuccess: inv }),
    ensureMain: useMutation({ mutationFn: () => post<{ id: string }>('/api/chat/main'), onSuccess: inv }),
    clearAll: useMutation({
      mutationFn: async () => {
        try {
          await post('/api/chat/clear');
        } catch {
          const { sessions } = await get<{ sessions: { id: string }[] }>('/api/chat/sessions');
          await Promise.all(sessions.map((s) => del(`/api/chat/sessions/${s.id}`)));
        }
      },
      onSuccess: inv,
    }),
    clearArchived: useMutation({
      mutationFn: async () => {
        try {
          await del('/api/chat/archived?confirm=true');
        } catch {
          const { threads } = await get<{ threads: { id: string }[] }>('/api/chat/archived');
          await Promise.all(threads.map((t) => del(`/api/chat/sessions/${t.id}/permanent?confirm=true`)));
        }
      },
      onSuccess: inv,
    }),
  };
}
export const exportUrl = (id: string) => `/api/chat/sessions/${id}/export.md`;

export const useApps = () => useQuery({ queryKey: ['apps'], queryFn: ({ signal }) => get<{ apps: AppInfo[] }>('/api/apps', signal), refetchInterval: 15_000 });
export function useTestApp() {
  return useMutation({ mutationFn: (id: string) => post<{ ok: boolean; detail: string; ms: number }>(`/api/apps/${id}/test`) });
}
export function useTaskControl() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, action }: { id: number; action: 'cancel' | 'retry' }) => post(`/api/tasks/${id}/${action}`),
    onSuccess: () => {
      for (const k of ['task-list', 'task', 'activity']) void qc.invalidateQueries({ queryKey: [k] });
    },
  });
}
export const AVATAR_COLORS: Record<string, string> = { sky: '#7dd3fc', sand: '#e7d3a8', lilac: '#c4b5fd', mint: '#86efac', rose: '#fda4af' };
