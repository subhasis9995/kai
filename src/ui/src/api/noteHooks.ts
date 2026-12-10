import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { del, get, patch, post } from './client';

export type NoteStatus = 'open' | 'in_progress' | 'done' | 'archived';
export type NoteKind = 'blog' | 'study' | 'stock' | 'research' | 'app' | 'other';
export interface NoteCounts { open: number; in_progress: number; done: number; archived: number; due: number }

export interface NoteItem {
  id: string;
  title: string;
  body: string;
  urls: string[];
  tags: string[];
  source: string;
  pinned: number;
  google_task_id: string;
  linked_job_id: string;
  linked_job_kind: string;
  /** Lifecycle (NT-5): open = pending, in_progress = a chat/job exists, done, archived. */
  status: NoteStatus;
  kind: NoteKind;
  do_on: string;
  done_at: string;
  session: string;
  pending: string;
  sync: 'synced' | 'local';
  goal?: { id: number; title: string };
  /** Live state of the linked job from the work board (absent when the job left the board). */
  job?: { status: string; step?: string; link?: string; source: string; id: string | number };
  created_at: string;
  updated_at: string;
}

export interface CreateNotePayload {
  do_on?: string;
  title: string;
  body?: string;
  urls?: string[];
  tags?: string[];
  pinned?: number;
}

export interface UpdateNotePayload {
  do_on?: string;
  title?: string;
  body?: string;
  urls?: string[];
  tags?: string[];
  pinned?: number;
}

export function useNotes(filter?: { tag?: string; query?: string; status?: NoteStatus | ''; kind?: NoteKind | ''; due?: 'today' | '' }) {
  const params = new URLSearchParams();
  if (filter?.tag) params.set('tag', filter.tag);
  if (filter?.query) params.set('query', filter.query);
  if (filter?.status) params.set('status', filter.status);
  if (filter?.kind) params.set('kind', filter.kind);
  if (filter?.due) params.set('due', filter.due);
  const qs = params.toString() ? `?${params.toString()}` : '';

  return useQuery({
    queryKey: ['notes', filter?.tag ?? '', filter?.query ?? '', filter?.status ?? '', filter?.kind ?? '', filter?.due ?? ''],
    queryFn: ({ signal }) => get<{ notes: NoteItem[] }>(`/api/notes${qs}`, signal),
    refetchInterval: (q) => (q.state.data?.notes.some((n) => n.status === 'in_progress') ? 5000 : false),   // a running job moves its note to Done by itself
  });
}

export const useNoteCounts = () =>
  useQuery({ queryKey: ['notes', 'counts'], queryFn: ({ signal }) => get<NoteCounts>('/api/notes/counts', signal) });

const refreshNotes = (qc: ReturnType<typeof useQueryClient>) => {
  void qc.invalidateQueries({ queryKey: ['notes'] });
  void qc.invalidateQueries({ queryKey: ['work'] });
  void qc.invalidateQueries({ queryKey: ['goal-links'] });
};

/** Start a pending note: opens (or creates) its chat and starts the work there. Resolves with the chat to open. */
export function useStartNote() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => post<{ session: string; started: boolean; message: string; note: NoteItem }>(`/api/notes/${id}/start`),
    onSuccess: () => refreshNotes(qc),
  });
}

export function useSetNoteStatus() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: ({ id, status }: { id: string; status: NoteStatus }) => post<NoteItem>(`/api/notes/${id}/status`, { status }), onSuccess: () => refreshNotes(qc) });
}

export function useSetNoteGoal() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: ({ id, goalId }: { id: string; goalId: number | null }) => post<NoteItem>(`/api/notes/${id}/goal`, { goal_id: goalId }), onSuccess: () => refreshNotes(qc) });
}

export function useAddNote() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: CreateNotePayload) => post<NoteItem>('/api/notes', payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['notes'] });
    },
  });
}

export function useUpdateNote() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...payload }: { id: string } & UpdateNotePayload) =>
      patch<NoteItem>(`/api/notes/${id}`, payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['notes'] });
    },
  });
}

export function useDeleteNote() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => del<{ ok: boolean }>(`/api/notes/${id}`),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['notes'] });
    },
  });
}

export function usePromoteNote() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, due }: { id: string; due?: string }) =>
      post<{ ok: boolean; message: string; task: unknown }>(`/api/notes/${id}/promote`, { due: due || '' }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['notes'] });
      void qc.invalidateQueries({ queryKey: ['todo'] });
    },
  });
}

export function useNoteAction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, action }: { id: string; action: 'blog' | 'study' }) =>
      post<{ ok: boolean; message: string; note: NoteItem }>(`/api/notes/${id}/action`, { action }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['notes'] });
      void qc.invalidateQueries({ queryKey: ['work'] });
    },
  });
}

export function useSyncNotes() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => post<{ ok: boolean; summary: unknown }>('/api/notes/sync'),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['notes'] });
      void qc.invalidateQueries({ queryKey: ['todo'] });
    },
  });
}
