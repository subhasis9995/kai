import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { get, post } from './client';

/** Technical blog posts (kai.blog, SPEC-blogwriter). Shapes mirror `BlogStore.get_post`; the list leaves out the heavy text fields. */
export type BlogStatus = 'scoping' | 'researching' | 'visuals' | 'coding' | 'writing' | 'editing' | 'ready' | 'failed' | 'cancelled' | 'interrupted';
export const BLOG_STAGES: { id: BlogStatus; label: string }[] = [
  { id: 'researching', label: 'Research' },
  { id: 'visuals', label: 'Diagrams & image prompts' },
  { id: 'coding', label: 'Code samples' },
  { id: 'writing', label: 'Draft' },
  { id: 'editing', label: 'Editor pass' },
];
export const isActiveBlog = (s: BlogStatus | undefined) => !!s && ['scoping', 'researching', 'visuals', 'coding', 'writing', 'editing'].includes(s);
export const isResumableBlog = (s: BlogStatus | undefined) => s === 'failed' || s === 'interrupted';

export interface BlogPost {
  id: string;
  session: string;
  slug: string;
  title: string;
  topic: string;
  blog_type: string;
  stack: string;
  audience: string;
  status: BlogStatus;
  step: string;
  stage_done: BlogStatus[];
  cost: number;
  error: string;
  created_at: string;
  updated_at: string;
  final_markdown?: string;
  draft_markdown?: string;
}

const refresh = (qc: ReturnType<typeof useQueryClient>) => {
  void qc.invalidateQueries({ queryKey: ['blog'] });
  void qc.invalidateQueries({ queryKey: ['work'] });
};

export const useBlogPosts = () =>
  useQuery({
    queryKey: ['blog', 'list'],
    queryFn: ({ signal }) => get<{ posts: BlogPost[] }>('/api/blog', signal),
    refetchInterval: (q) => (q.state.data?.posts.some((p) => isActiveBlog(p.status)) ? 3000 : false),
  });

export const useBlogPost = (id: string) =>
  useQuery({
    queryKey: ['blog', id],
    queryFn: ({ signal }) => get<BlogPost>(`/api/blog/${id}`, signal),
    refetchInterval: (q) => (isActiveBlog(q.state.data?.status) ? 2000 : false),
  });

export function useStartBlog() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (topic: string) => post<BlogPost>('/api/blog', { topic }), onSuccess: () => refresh(qc) });
}

export function useResumeBlog() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (id: string) => post<BlogPost>(`/api/blog/${id}/resume`), onSuccess: () => refresh(qc) });
}

export function useCancelBlog() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (id: string) => post<BlogPost>(`/api/blog/${id}/cancel`), onSuccess: () => refresh(qc) });
}

export function useReviseBlog() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: ({ id, instruction }: { id: string; instruction: string }) => post<BlogPost>(`/api/blog/${id}/revise`, { instruction }), onSuccess: () => refresh(qc) });
}
