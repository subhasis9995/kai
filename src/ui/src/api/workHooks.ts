import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { del, get, post } from './client';
import type { WorkItem } from './schema';

/** One list for every long-running job (kai.work): runs, tasks, delegate jobs, stock reviews, model downloads. */
export const isActiveWork = (s: WorkItem['status']) => s === 'queued' || s === 'running' || s === 'waiting';

/** Everything running now plus what finished in the last minute or two. The `work` SSE event keeps it fresh; polling is the fallback. */
export const useWork = () =>
  useQuery({
    queryKey: ['work'],
    queryFn: ({ signal }) => get<{ work: WorkItem[] }>('/api/work', signal),
    refetchInterval: (q) => (q.state.data?.work.some((w) => isActiveWork(w.status)) ? 3000 : 15000),
  });

/** One job, polled every 2 s while it is active. A 404 means it left the recent window (finished a while ago). */
export const useWorkItem = (source: string, id: string | number) =>
  useQuery({
    queryKey: ['work', source, String(id)],
    queryFn: ({ signal }) => get<WorkItem>(`/api/work/${source}/${id}`, signal),
    refetchInterval: (q) => (q.state.data && !isActiveWork(q.state.data.status) ? false : 2000),
    retry: false,
  });

export function useCancelWork() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ source, id }: { source: string; id: string | number }) => post<WorkItem>(`/api/work/${source}/${id}/cancel`),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['work'] });
      void qc.invalidateQueries({ queryKey: ['activity'] });
      void qc.invalidateQueries({ queryKey: ['stock-review'] });
    },
  });
}

/** Seconds since an ISO time, ticking once a second while `live`. Used for "1m 12s" on running jobs. */
export function elapsedSeconds(startIso: string | null | undefined, endIso?: string | null, now = Date.now()): number | null {
  if (!startIso) return null;
  const s = Date.parse(startIso);
  const e = endIso ? Date.parse(endIso) : now;
  if (Number.isNaN(s) || Number.isNaN(e)) return null;
  return Math.max(0, Math.round((e - s) / 1000));
}

export function formatSeconds(total: number | null): string {
  if (total === null) return '';
  const m = Math.floor(total / 60);
  const s = total % 60;
  return m ? `${m}m ${String(s).padStart(2, '0')}s` : `${s}s`;
}

/** Every job of every source, with no recent-window (the Activity "Tasks" tab). Refreshed by the `work` event and by polling while anything runs. */
export const useWorkHistory = (status = '', source = '') =>
  useQuery({
    queryKey: ['work', 'history', status, source],
    queryFn: ({ signal }) => get<{ work: WorkItem[] }>(`/api/work/history?status=${encodeURIComponent(status)}&source=${encodeURIComponent(source)}`, signal),
    refetchInterval: (q) => (q.state.data?.work.some((w) => isActiveWork(w.status)) ? 3000 : 20000),
  });

function useWorkMutation<V>(fn: (v: V) => Promise<unknown>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['work'] });
      void qc.invalidateQueries({ queryKey: ['activity'] });
    },
  });
}

export const usePauseWork = () => useWorkMutation(({ source, id }: { source: string; id: string | number }) => post<WorkItem>(`/api/work/${source}/${id}/pause`));
export const useResumeWork = () => useWorkMutation(({ source, id }: { source: string; id: string | number }) => post<WorkItem>(`/api/work/${source}/${id}/resume`));
/** Removes a finished job from the history only; its output (post, course, report) stays where it is. */
export const useRemoveWork = () => useWorkMutation(({ source, id }: { source: string; id: string | number }) => del(`/api/work/${source}/${id}`));
export const useClearWork = () => useWorkMutation((source: string = '') => post<{ cleared: number }>(`/api/work/clear?source=${encodeURIComponent(source)}`));
