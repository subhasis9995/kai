import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { del, get, patch, post } from './client';

export type ThreadStage = 'captured' | 'shaped' | 'pursued';
export type ThreadState = 'open' | 'parked' | 'resolved';
export type ThreadAction = 'shape' | 'pursue' | 'stop' | 'park' | 'unpark' | 'resolve' | 'reopen';

export interface ThreadAsk { id: number; question: string; options: string[] }
export interface ThreadItem {
  type: 'thread';
  id: string;
  ref: string;
  title: string;
  stage: ThreadStage;
  state: ThreadState;
  resolution: string;
  health: string;
  reason: string;
  next: string;
  progress: number;
  ask: ThreadAsk | null;
  created_at: string;
  last_activity_at: string;
  rev: number;
  private: boolean;
}
export interface ThreadCounts { state: Record<ThreadState, number>; stage: Record<ThreadStage, number> }
export interface ThreadEntry { id: number; ts: string; kind: string; author: string; actor: string; origin: string; session: string; text: string; refs: Record<string, unknown> }
export interface ThreadStep { id: number; title: string; state: string; by_date: string }
export interface ThreadMandate {
  autonomy: number;
  cadence: string;
  due: string;
  criteria_progress: string;
  health: { health: string | null; reason: string };
  steps: ThreadStep[];
  criteria: { id: number; text: string; kind: string; met: number }[];
  asks: { id: number; question: string; options: string[]; state: string }[];
}
export interface ThreadDetail {
  thread: ThreadItem;
  note: { body: string; urls: string[]; tags: string[]; kind: string };
  mandate: ThreadMandate | null;
  entries: ThreadEntry[];
  conversations: { session: string; role: string; since: string; until: string; is_primary: boolean }[];
  chain: { ok: boolean; count?: number };
  cost: { cost_usd: number; calls: number };
}

export interface ThreadFilter { query?: string; state?: ThreadState | ''; stage?: ThreadStage | ''; includeResolved?: boolean }

export function useThreads(f: ThreadFilter = {}) {
  const p = new URLSearchParams();
  if (f.query) p.set('query', f.query);
  if (f.state) p.set('state', f.state);
  if (f.stage) p.set('stage', f.stage);
  if (f.includeResolved) p.set('include_resolved', 'true');
  const qs = p.toString() ? `?${p.toString()}` : '';
  return useQuery({ queryKey: ['threads', f.query ?? '', f.state ?? '', f.stage ?? '', !!f.includeResolved], queryFn: ({ signal }) => get<{ threads: ThreadItem[]; counts: ThreadCounts }>(`/api/threads${qs}`, signal), refetchInterval: 15000 });
}

export const useThread = (ref: string) => useQuery({ queryKey: ['threads', 'one', ref], queryFn: ({ signal }) => get<ThreadDetail>(`/api/threads/${encodeURIComponent(ref)}`, signal), enabled: !!ref });

const refresh = (qc: ReturnType<typeof useQueryClient>) => void qc.invalidateQueries({ queryKey: ['threads'] });

export function useCaptureThread() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (p: { text: string; pursue?: boolean }) => post<ThreadItem>('/api/threads', p), onSuccess: () => refresh(qc) });
}

export function useThreadState() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ ref, action, resolution }: { ref: string; action: ThreadAction; resolution?: string }) => post<ThreadItem>(`/api/threads/${encodeURIComponent(ref)}/state`, { action, resolution: resolution ?? '' }),
    onSuccess: () => refresh(qc),
  });
}

export function useRenameThread() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: ({ ref, title }: { ref: string; title: string }) => patch<ThreadItem>(`/api/threads/${encodeURIComponent(ref)}`, { title }), onSuccess: () => refresh(qc) });
}

export function useAnswerAsk() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ ref, askId, answer }: { ref: string; askId: number; answer: string }) => post<ThreadItem>(`/api/threads/${encodeURIComponent(ref)}/answer`, { ask_id: askId, answer }),
    onSuccess: () => refresh(qc),
  });
}

/** "Discuss in chat": the thread's owner chat, or a new one that becomes it. */
export const useDiscussThread = () => useMutation({ mutationFn: (ref: string) => post<{ session_id: string; created: boolean }>(`/api/threads/${encodeURIComponent(ref)}/chat`) });

export interface PursueDraft {
  ref: string;
  outcome: string;
  why: string;
  autonomy: number;
  cadence: string;
  due: string;
  done_when: { text: string; kind: 'evidence' | 'user' }[];
  first_moves: string[];
}
export interface ThreadProposal { id: number; title: string; refs: string[]; state: string }

export const usePursueDraft = (ref: string, enabled: boolean) =>
  useQuery({ queryKey: ['threads', 'draft', ref], queryFn: ({ signal }) => get<PursueDraft>(`/api/threads/${encodeURIComponent(ref)}/pursue-draft`, signal), enabled: enabled && !!ref });

export function usePursue() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: ({ ref, draft }: { ref: string; draft: Omit<PursueDraft, 'ref'> }) => post<ThreadItem>(`/api/threads/${encodeURIComponent(ref)}/pursue`, draft), onSuccess: () => refresh(qc) });
}

export function useProposeDone() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (ref: string) => post<ThreadItem>(`/api/threads/${encodeURIComponent(ref)}/propose-done`), onSuccess: () => refresh(qc) });
}

export function useUndoThread() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (ref: string) => post<{ message: string }>(`/api/threads/${encodeURIComponent(ref)}/undo`), onSuccess: () => refresh(qc) });
}

export function useEraseEntry() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: ({ ref, id }: { ref: string; id: number }) => del<{ ok: boolean }>(`/api/threads/${encodeURIComponent(ref)}/entries/${id}`), onSuccess: () => refresh(qc) });
}

export const useProposals = () => useQuery({ queryKey: ['threads', 'proposals'], queryFn: ({ signal }) => get<{ proposals: ThreadProposal[] }>('/api/threads/proposals/open', signal), refetchInterval: 60000 });

export function useDecideProposal() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: ({ id, accept }: { id: number; accept: boolean }) => post<ThreadProposal>(`/api/threads/proposals/${id}/${accept ? 'accept' : 'decline'}`), onSuccess: () => refresh(qc) });
}

/** How many threads wait on the user (sidebar badge, Today). */
export const useNeedsYou = () => {
  const q = useThreads({});
  return { count: (q.data?.counts as (ThreadCounts & { needs_you?: number }) | undefined)?.needs_you ?? 0, threads: (q.data?.threads ?? []).filter((t) => ['needs_you', 'blocked', 'locked'].includes(t.health)) };
};
