import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { del, get, post, put } from './client';

export interface Milestone {
  id: number;
  title: string;
  due: string;
  status: 'open' | 'done';
  overdue: boolean;
}
export interface Goal {
  id: number;
  title: string;
  outcome: string;
  target_date: string;
  status: 'active' | 'paused' | 'completed' | 'archived';
  progress: number;
  milestones: Milestone[];
  links: { kind: string; ref: string }[];
  overdue: number;
  days_left: number | null;
  next_milestone: Milestone | null;
}
export interface GoalLinks {
  tasks: Array<{ id: string; title: string; status: string; progress?: number }>;
  watches: Array<{ id: number; name: string; kind: string; status: string; last_value?: string }>;
  routines: Array<{ id: number; name: string; status: string; summary?: string; last_status?: string }>;
  notes?: Array<{ id: string; title: string; status: string; kind: string; session: string }>;
  todos?: Array<{ id: number; title: string; done: boolean; due?: string }>;
}
export interface Watch {
  id: number;
  name: string;
  kind: string;
  params: Record<string, unknown>;
  interval_min: number;
  status: 'active' | 'paused';
  paused_reason: string;
  fail_count: number;
  last_check: string | null;
  next_check: string;
  last_value: string;
  alerts: number;
}
export interface Idea {
  id: number;
  title: string;
  body: string;
  kind: string;
  status: 'new' | 'accepted' | 'dismissed' | 'done';
  evidence: { kind: string; ref: string; quote: string; from?: string }[];
  action: { type: string; prompt?: string };
  result: string;
}
export interface RoutineRisk {
  tool: string;
  risk: string;
  asks_first: boolean;
}
export interface Routine {
  id: number;
  name: string;
  status: 'draft' | 'active' | 'paused';
  trigger: { type: 'daily'; at: string; weekdays?: number[] } | { type: 'event'; event: string; match?: { contains?: string } };
  steps: { tool: string; args: Record<string, unknown>; save_as?: string }[];
  summary: string;
  risks: RoutineRisk[];
  last_run: string | null;
  last_status: string;
  run_count: number;
}
export interface RoutineRun {
  id: number;
  ts: string;
  status: string;
  log: { step: number; tool: string; status: string; detail: string; review_id: string | null }[];
}
export interface InboxItem {
  id: number;
  ts: string;
  category: string;
  title: string;
  body: string;
  link: string;
  read: number;
  urgent: number;
}
export interface InboxPrefs {
  categories: Record<string, { badge: boolean; toast: boolean; voice: boolean; digest: boolean; sinks: string[] }>;
  quiet_start: string;
  quiet_end: string;
  quiet_enabled: boolean;
  labels: Record<string, string>;
}

const keys = ['goals', 'watches', 'ideas', 'routines', 'inbox', 'inbox-counts', 'routine-runs', 'goal-links'];
function useRefresh() {
  const qc = useQueryClient();
  return () => {
    for (const k of keys) void qc.invalidateQueries({ queryKey: [k] });
  };
}

/* goals */
export const useGoals = () => useQuery({ queryKey: ['goals'], queryFn: ({ signal }) => get<{ goals: Goal[] }>('/api/goals', signal) });
export const useGoalLinks = (goalId: number, enabled: boolean = true) =>
  useQuery({
    queryKey: ['goal-links', goalId],
    queryFn: ({ signal }) => get<GoalLinks>(`/api/goals/${goalId}/links`, signal),
    enabled,
  });
export function useCreateGoal() {
  const r = useRefresh();
  return useMutation({ mutationFn: (b: { title: string; outcome?: string; target_date?: string; milestones?: string[] }) => post<Goal>('/api/goals', b), onSuccess: r });
}
export function useSetMilestone() {
  const r = useRefresh();
  return useMutation({ mutationFn: ({ id, done }: { id: number; done: boolean }) => put<Goal>(`/api/milestones/${id}`, { done }), onSuccess: r });
}
export function useAddMilestone() {
  const r = useRefresh();
  return useMutation({ mutationFn: ({ goal, title, due }: { goal: number; title: string; due?: string }) => post<Goal>(`/api/goals/${goal}/milestones`, { title, due: due ?? '' }), onSuccess: r });
}
/** Open (or reuse) the chat `goal-<id>`, seeded with the goal, its milestones and linked items. */
export const useDiscussGoal = () => useMutation({ mutationFn: (id: number) => post<{ session_id: string }>(`/api/goals/${id}/discuss`) });
export function useGoalStatus() {
  const r = useRefresh();
  return useMutation({ mutationFn: ({ id, status }: { id: number; status: string }) => put<Goal>(`/api/goals/${id}/status`, { status }), onSuccess: r });
}

/* watches */
export const useWatches = () => useQuery({ queryKey: ['watches'], queryFn: ({ signal }) => get<{ watches: Watch[] }>('/api/watches', signal), refetchInterval: 10_000 });
export function useCreateWatch() {
  const r = useRefresh();
  return useMutation({ mutationFn: (b: { kind: string; params: Record<string, unknown>; name?: string; interval_min?: number }) => post<Watch>('/api/watches', b), onSuccess: r });
}
export function useWatchAction() {
  const r = useRefresh();
  return useMutation({ mutationFn: ({ id, action }: { id: number; action: 'check' | 'pause' | 'resume' | 'delete' }) => (action === 'delete' ? del(`/api/watches/${id}`) : post(`/api/watches/${id}/${action}`)), onSuccess: r });
}

/* ideas */
export const useIdeas = () => useQuery({ queryKey: ['ideas'], queryFn: ({ signal }) => get<{ ideas: Idea[] }>('/api/ideas', signal) });
export function useIdeaAction() {
  const r = useRefresh();
  return useMutation({
    mutationFn: ({ id, action, prompt }: { id: number; action: 'accept' | 'dismiss'; prompt?: string }) => post<Idea>(`/api/ideas/${id}/${action}`, action === 'accept' && prompt !== undefined ? { prompt } : {}),
    onSuccess: r,
  });
}
export function useRefreshIdeas() {
  const r = useRefresh();
  return useMutation({ mutationFn: () => post<{ new: Idea[] }>('/api/ideas/refresh'), onSuccess: r });
}

/* routines */
export const useRoutines = () => useQuery({ queryKey: ['routines'], queryFn: ({ signal }) => get<{ routines: Routine[] }>('/api/routines', signal) });
export const useRoutineRuns = (id: number | null) =>
  useQuery({ queryKey: ['routine-runs', id], queryFn: ({ signal }) => get<{ runs: RoutineRun[] }>(`/api/routines/${id}/runs`, signal), enabled: id !== null });
export function useParseRoutine() {
  const r = useRefresh();
  return useMutation({ mutationFn: (text: string) => post<Routine>('/api/routines/parse', { text }), onSuccess: r });
}
/** Create a routine straight from an already-valid spec (no LLM parse step) - used by the onboarding
 * wizard's one-click "starter routines" (PC-38), which build the spec client-side. */
export function useCreateRoutineFromSpec() {
  const r = useRefresh();
  return useMutation({ mutationFn: (spec: Record<string, unknown>) => post<Routine>('/api/routines', { spec }), onSuccess: r });
}
export function useRoutineAction() {
  const r = useRefresh();
  return useMutation({
    mutationFn: ({ id, action }: { id: number; action: 'active' | 'paused' | 'draft' | 'run' | 'delete' }) =>
      action === 'run' ? post(`/api/routines/${id}/run`) : action === 'delete' ? del(`/api/routines/${id}`) : put(`/api/routines/${id}/status`, { status: action }),
    onSuccess: r,
  });
}

/* inbox */
export const useInbox = (category: string, unread: boolean) =>
  useQuery({
    queryKey: ['inbox', category, unread],
    queryFn: ({ signal }) => get<{ items: InboxItem[]; counts: { unread: number; badge: number; by_category: Record<string, number> } }>(`/api/inbox?category=${encodeURIComponent(category)}&unread=${unread}`, signal),
    refetchInterval: 15_000,
  });
export const useInboxCounts = () => useQuery({ queryKey: ['inbox-counts'], queryFn: ({ signal }) => get<{ unread: number; badge: number }>('/api/inbox/counts', signal), refetchInterval: 20_000 });
export const useInboxPrefs = () => useQuery({ queryKey: ['inbox-prefs'], queryFn: ({ signal }) => get<InboxPrefs>('/api/inbox/prefs', signal) });
export function useInboxAction() {
  const r = useRefresh();
  return useMutation({
    mutationFn: ({ id, action }: { id?: number; action: 'read' | 'dismiss' | 'read-all' }) => post(action === 'read-all' ? '/api/inbox/read-all' : `/api/inbox/${id}/${action}`),
    onSuccess: r,
  });
}
export function useSetInboxPrefs() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (b: Partial<Pick<InboxPrefs, 'quiet_start' | 'quiet_end' | 'quiet_enabled'>> & { categories?: Record<string, Partial<InboxPrefs['categories'][string]>> }) => put<InboxPrefs>('/api/inbox/prefs', b), onSuccess: () => void qc.invalidateQueries({ queryKey: ['inbox-prefs'] }) });
}

export const WATCH_KINDS: Record<string, { label: string; needs: ('url' | 'text' | 'threshold' | 'percent' | 'query' | 'currency' | 'near')[] }> = {
  change: { label: 'Page changes', needs: ['url'] },
  contains: { label: 'Text appears on a page', needs: ['url', 'text'] },
  absent: { label: 'Text disappears from a page', needs: ['url', 'text'] },
  price_below: { label: 'Price falls below', needs: ['url', 'threshold', 'currency', 'near'] },
  price_drop_percent: { label: 'Price drops by a percentage', needs: ['url', 'percent', 'currency', 'near'] },
  mail_arrival: { label: 'Mail arrives (search)', needs: ['query'] },
};
export const describeTrigger = (t: Routine['trigger']) => {
  if (t.type === 'daily') {
    const days = t.weekdays && t.weekdays.length < 7 ? ` on ${t.weekdays.map((d) => ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'][d]).join(', ')}` : ' every day';
    return `at ${t.at}${days}`;
  }
  return `when ${t.event}${t.match?.contains ? ` mentions “${t.match.contains}”` : ''}`;
};
