import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { del, get, post } from './client';

/** A real to-do item (C-U4, PC-39): distinct from orchestrator Tasks ("jobs the agent is running", see
 * `useTasks` in `hooks.ts`) - this is the user's own personal list. `goal_id` is an optional link to a Goal. */
export interface TodoItem {
  id: number;
  title: string;
  due: string;
  done: boolean;
  source: string;
  goal_id: number | null;
  created_at: string;
  done_at: string | null;
}

function useRefreshTodos() {
  const qc = useQueryClient();
  return () => void qc.invalidateQueries({ queryKey: ['todo'] });
}

export const useTodos = (done?: boolean) =>
  useQuery({
    queryKey: ['todo', done ?? 'all'],
    queryFn: ({ signal }) => get<{ todo: TodoItem[] }>(`/api/todo${done === undefined ? '' : `?done=${done}`}`, signal),
  });

export function useAddTodo() {
  const r = useRefreshTodos();
  return useMutation({
    mutationFn: (b: { title: string; due?: string; source?: string; goal_id?: number | null }) => post<TodoItem>('/api/todo', b),
    onSuccess: r,
  });
}

export function useDoneTodo() {
  const r = useRefreshTodos();
  return useMutation({ mutationFn: (id: number) => post<TodoItem>(`/api/todo/${id}/done`), onSuccess: r });
}

export function useRemoveTodo() {
  const r = useRefreshTodos();
  return useMutation({ mutationFn: (id: number) => del(`/api/todo/${id}`), onSuccess: r });
}
