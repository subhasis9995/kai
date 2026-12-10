import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { del, get, post } from './client';

export interface BrainHealth {
  memories: number;
  pinned: number;
  stale: number;
  cortex_active: number;
  superseded: number;
  token_estimate: number;
  degraded: boolean;
}
export interface RankedItem {
  kind: string;
  ref: string;
  title: string;
  score: number;
  reason: string;
}
export interface Lesson {
  id: number;
  subject: string;
  predicate: string;
  object: string;
  confidence: number;
}
export interface FeedbackStats {
  up: number;
  down: number;
  edit: number;
  wrong: number;
  total: number;
}
export interface EntityGraph {
  entities: { id: number; name: string; type: string; aliases: number; episodes: number }[];
  edges: { subject: string; predicate: string; object: string }[];
}

export const useBrainHealth = () => useQuery({ queryKey: ['brain', 'health'], queryFn: ({ signal }) => get<BrainHealth>('/api/brain/health', signal) });
export const useBrainRank = () => useQuery({ queryKey: ['brain', 'rank'], queryFn: ({ signal }) => get<{ items: RankedItem[] }>('/api/brain/rank?limit=8', signal) });
export const useBrainLessons = () => useQuery({ queryKey: ['brain', 'lessons'], queryFn: ({ signal }) => get<{ lessons: Lesson[] }>('/api/brain/lessons', signal) });
export const useFeedbackStats = () => useQuery({ queryKey: ['brain', 'feedback'], queryFn: ({ signal }) => get<FeedbackStats>('/api/feedback/stats', signal) });
export const useEntityGraph = () => useQuery({ queryKey: ['brain', 'entities'], queryFn: ({ signal }) => get<EntityGraph>('/api/brain/entities', signal) });

export const useRejectLesson = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => del<{ ok: boolean }>(`/api/brain/lessons/${id}`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['brain', 'lessons'] }),
  });
};

export interface PrefSuggestion {
  id: number;
  field: string;
  change: Record<string, string>;
  reason: string;
}
export const usePrefSuggestions = () => useQuery({ queryKey: ['brain', 'prefs'], queryFn: ({ signal }) => get<{ suggestions: PrefSuggestion[] }>('/api/brain/preferences', signal) });
export const useDecidePref = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { id: number; verb: 'accept' | 'decline' }) => post<PrefSuggestion>(`/api/brain/preferences/${v.id}/${v.verb}`),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['brain', 'prefs'] });
      void qc.invalidateQueries({ queryKey: ['profile'] });
    },
  });
};
