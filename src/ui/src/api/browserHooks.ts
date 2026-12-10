import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { del, get, post } from './client';

export type RunStatus = 'running' | 'awaiting_review' | 'needs_user' | 'paused' | 'done' | 'error' | 'max_steps' | 'stalled' | 'cancelled';

export interface TraceRow {
  step: number;
  tool: string;
  status: string;
  code: string | null;
  args: Record<string, unknown>;
  target: { role: string; name: string } | null;
}
export interface BrowserRun {
  id: string;
  goal: string;
  status: RunStatus;
  final: string;
  session_id: string | null;
  review_id: string | null;
  reason: string;
  /** actions taken in the whole run (across resumes) */
  steps: number;
  /** reviews decided for this run, and how many times the run was driven (resumes + 1) */
  approvals?: number;
  cycles?: number;
  /** sites a person already approved a first interaction with in this run (PB-06) */
  allowed_domains?: string[];
  escalated: number;
  tainted: number;
  history: string[];
  trace: TraceRow[];
  created: string;
  updated: string;
}

/** Best-effort last page the run actually looked at: browser_open/browser_click results read "... (https://...)",
 * browser_read reads "title — https://...". Used to show a source link next to the answer. */
export function lastUrl(history?: string[] | null): string | null {
  let found: string | null = null;
  for (const line of history ?? []) {   // the runs LIST carries no history, only a single run does
    const m = line.match(/\((https?:\/\/[^\s)]+)\)/) || line.match(/—\s*(https?:\/\/\S+)/);
    if (m) found = m[1] ?? null;
  }
  return found;
}
export interface BrowserSession {
  id: string;
  url: string;
  title: string;
  status: string;
  attached?: boolean;
}
export interface SessionsResponse {
  sessions: BrowserSession[];
  saved: string[];
  takeover: string[];
}

const ACTIVE: RunStatus[] = ['running'];
export const isActive = (s?: RunStatus) => !!s && ACTIVE.includes(s);
export const isWaiting = (s?: RunStatus) => s === 'needs_user' || s === 'awaiting_review' || s === 'paused' || s === 'stalled' || s === 'max_steps';

export const useBrowserRun = (id: string) =>
  useQuery({
    queryKey: ['browser-run', id],
    queryFn: ({ signal }) => get<BrowserRun>(`/api/browser/runs/${id}`, signal),
    refetchInterval: (q) => (isActive(q.state.data?.status) ? 1500 : 6000),
  });
export const useBrowserRuns = () =>
  useQuery({ queryKey: ['browser-runs'], queryFn: ({ signal }) => get<{ runs: BrowserRun[] }>('/api/browser/runs', signal), refetchInterval: 4000 });
export const useBrowserSessions = () =>
  useQuery({ queryKey: ['browser-sessions'], queryFn: ({ signal }) => get<SessionsResponse>('/api/browser/sessions', signal), refetchInterval: 4000 });

function useInvalidate() {
  const qc = useQueryClient();
  return () => {
    for (const k of ['browser-run', 'browser-runs', 'browser-sessions', 'reviews', 'agent-state']) void qc.invalidateQueries({ queryKey: [k] });
  };
}
export function useStartRun() {
  const inv = useInvalidate();
  return useMutation({
    mutationFn: ({ goal, session_id }: { goal: string; session_id?: string }) => post<BrowserRun>('/api/browser/runs', { goal, session_id }),
    onSettled: inv,
  });
}
export function useResumeRun() {
  const inv = useInvalidate();
  return useMutation({ mutationFn: ({ id, note }: { id: string; note?: string }) => post<BrowserRun>(`/api/browser/runs/${id}/resume`, { note: note ?? '' }), onSettled: inv });
}
export function usePauseRun() {
  const inv = useInvalidate();
  return useMutation({ mutationFn: (id: string) => post<BrowserRun>(`/api/browser/runs/${id}/pause`), onSettled: inv });
}
export function useCancelRun() {
  const inv = useInvalidate();
  return useMutation({ mutationFn: (id: string) => post<BrowserRun>(`/api/browser/runs/${id}/cancel`), onSettled: inv });
}
export function useOpenSession() {
  const inv = useInvalidate();
  return useMutation({ mutationFn: (url: string) => post<BrowserSession>('/api/browser/sessions', { url }), onSettled: inv });
}
export function useCloseSession() {
  const inv = useInvalidate();
  return useMutation({ mutationFn: (id: string) => del(`/api/browser/sessions/${id}`), onSettled: inv });
}
export function useTakeover() {
  const inv = useInvalidate();
  return useMutation({ mutationFn: ({ id, active }: { id: string; active: boolean }) => post(`/api/browser/sessions/${id}/takeover`, { active }), onSettled: inv });
}
export const sendInput = (id: string, body: Record<string, unknown>) => post(`/api/browser/sessions/${id}/input`, body);
export const navigateSession = (id: string, url: string) => post(`/api/browser/sessions/${id}/navigate`, { url });
export const screenshotUrl = (id: string, tick: number) => `/api/browser/sessions/${id}/screenshot?fmt=jpeg&t=${tick}`;

export const STATUS_LABEL: Record<RunStatus, string> = {
  running: 'working',
  awaiting_review: 'needs your approval',
  needs_user: 'needs you',
  paused: 'paused',
  done: 'done',
  error: 'failed',
  max_steps: 'out of steps',
  stalled: 'stuck',
  cancelled: 'cancelled',
};

/** One plain sentence saying what state a run is in and what (if anything) the person can do (PB-22). */
export interface RunSentence {
  /** short badge text */
  label: string;
  /** what is happening / what is needed, in plain words */
  text: string;
  /** what the Continue button does, when there is one */
  continueHint?: string;
}

export function describeRun(run: Pick<BrowserRun, 'status' | 'reason' | 'steps' | 'allowed_domains'>): RunSentence {
  const label = STATUS_LABEL[run.status];
  switch (run.status) {
    case 'running':
      return { label, text: run.steps ? `Working on it - ${run.steps} ${run.steps === 1 ? 'action' : 'actions'} so far.` : 'Starting the browser.' };
    case 'awaiting_review':
      return { label, text: 'I need your approval for the step below before I go on.' };
    case 'needs_user':
      return { label, text: `${run.reason || 'I need you to do something in the browser.'} Finish it there, then press Done.` };
    case 'paused':
      return { label, text: 'Paused. Press Continue to carry on.', continueHint: 'Carries on where it stopped.' };
    case 'stalled':
      return { label, text: 'I got stuck and stopped instead of going in circles. What I tried is listed below.', continueHint: 'Lets me try again with a fresh batch of steps.' };
    case 'max_steps':
      return { label, text: 'I used up my step budget before finishing.', continueHint: 'Allows one more batch of steps.' };
    case 'done':
      return { label, text: 'Finished.' };
    case 'error':
      return { label, text: 'Something went wrong and the run stopped.' };
    case 'cancelled':
      return { label, text: 'You cancelled this run.' };
  }
}

export interface Recipe {
  name: string;
  version: number;
  description: string;
  params: string[];
}
export const useRecipes = () => useQuery({ queryKey: ['browser-recipes'], queryFn: ({ signal }) => get<{ recipes: Recipe[] }>('/api/browser/recipes', signal) });
export function useSaveRecipe() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ runId, name, params }: { runId: string; name: string; params: Record<string, string> }) => post<Recipe>(`/api/browser/runs/${runId}/recipe`, { name, params }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['browser-recipes'] }),
  });
}
export function useRunRecipe() {
  const inv = useInvalidate();
  return useMutation({ mutationFn: ({ name, params }: { name: string; params: Record<string, string> }) => post<{ status: string; detail: string; review_id: string | null }>(`/api/browser/recipes/${name}/run`, { params }), onSettled: inv });
}
export function useAttach() {
  const inv = useInvalidate();
  return useMutation({ mutationFn: (cdp_url: string) => post<BrowserSession>('/api/browser/attach', { cdp_url }), onSettled: inv });
}
export const parseParams = (s: string): Record<string, string> =>
  Object.fromEntries(
    s
      .split(',')
      .map((p) => p.split('='))
      .filter((p) => p.length === 2 && p[0]!.trim() && p[1]!.trim())
      .map((p) => [p[0]!.trim(), p[1]!.trim()]),
  );

/** Session replay (X-B6, PX-25): screencast frames + action timeline of one run. */
export interface ReplayFrame {
  i: number;
  t: number;
  file: string;
  url: string;
}
export interface ReplayStep {
  t: number;
  step: number | null;
  tool: string;
  status: string;
  code: string | null;
  url: string;
  frame: number;
  target: { role: string; name: string } | null;
  args: Record<string, unknown>;
}
export interface ReplayData {
  run_id: string;
  recording: boolean;
  frames: ReplayFrame[];
  timeline: ReplayStep[];
}
export const useReplay = (id: string) =>
  useQuery({
    queryKey: ['browser-replay', id],
    queryFn: ({ signal }) => get<ReplayData>(`/api/browser/runs/${id}/replay`, signal),
    retry: false,
    refetchInterval: (q) => (q.state.data?.recording ? 2000 : false),
  });
export const replayFrameUrl = (id: string, file: string) => `/api/browser/runs/${id}/replay/frames/${file}`;
export function useDeleteReplay() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => del(`/api/browser/runs/${id}/replay`),
    onSuccess: (_d, id) => void qc.removeQueries({ queryKey: ['browser-replay', id] }),
  });
}
