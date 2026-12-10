import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { get, post } from './client';
import type { FeedbackRecord } from './schema';

export type FeedbackSignal = 'up' | 'down' | 'edit' | 'wrong';
export type FeedbackTarget = 'answer' | 'run' | 'card';

export interface FeedbackContext {
  run_id?: string;
  tier?: string;
  tools?: string[];
}

/** Latest signal the user gave this target ({} until they give one). */
export function useFeedback(target: FeedbackTarget, id: string) {
  return useQuery({
    queryKey: ['feedback', target, id],
    queryFn: () => get<FeedbackRecord | Record<string, never>>(`/api/feedback?target=${target}&id=${encodeURIComponent(id)}`),
  });
}

export function useSendFeedback(target: FeedbackTarget, id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { signal: FeedbackSignal; note?: string } & FeedbackContext) => post<FeedbackRecord>('/api/feedback', { target, id, ...v }),
    onSuccess: (rec) => qc.setQueryData(['feedback', target, id], rec),
  });
}
