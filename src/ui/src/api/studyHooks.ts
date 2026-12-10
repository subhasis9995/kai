import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, del, get, patch, post, put } from './client';
import type { AnswerBlock } from '@/features/chat/answer/types';

/** Study courses (kai.study, SPEC-study). Shapes mirror `StudyCourses.get` / `.lesson` / the practice endpoints. */
export type CourseStatus = 'scoping' | 'waiting' | 'researching' | 'outlining' | 'writing' | 'practice' | 'done' | 'failed' | 'cancelled' | 'interrupted';
export type LessonStatus = 'todo' | 'writing' | 'ready' | 'failed' | 'skipped';
export type StudyMode = 'technical' | 'general' | 'exam';
export type StudyLevel = 'beginner' | 'intermediate' | 'advanced';
export type StudyEngine = 'auto' | 'claude' | 'local';

export const ACTIVE_COURSE: CourseStatus[] = ['scoping', 'researching', 'outlining', 'writing', 'practice'];
export const isActiveCourse = (s: CourseStatus | undefined) => !!s && ACTIVE_COURSE.includes(s);

export interface StudyLessonRow {
  id: string;
  module: string;
  idx: number;
  title: string;
  goal: string;
  status: LessonStatus;
  words: number;
  time_min: number;
  general: number;
  version: number;
  error: string | null;
  done: boolean;
}
export interface StudyModuleRow { id: string; idx: number; title: string; summary: string; status: string; lessons: StudyLessonRow[] }
export interface StudySourceRow { id: string; url: string; title: string; trust: 'official' | 'paper' | 'web'; fetched: string }
export interface StudyCourse {
  id: string;
  session: string | null;
  topic: string;
  subject: string;
  title: string;
  mode: StudyMode;
  level: StudyLevel;
  lang: string;
  status: CourseStatus;
  step: string;
  summary: string;
  objectives: string[];
  est_cost: number;
  cost: number;
  budget: number;
  partial: number;
  error: string | null;
  flags: { ask?: string; estimate?: number; coverage?: { sources: number; notes: number; thin: boolean }; glossary?: Record<string, string>; [k: string]: unknown };
  created: string;
  updated: string;
  finished: string | null;
  lesson_count: number;
  ready_count: number;
  done_count?: number;
  progress: number;
  modules: StudyModuleRow[];
  sources: StudySourceRow[];
}
export interface StudySection { id: string; title: string; blocks: AnswerBlock[] }
export interface StudyLesson extends Omit<StudyLessonRow, 'done'> {
  course: string;
  sections: StudySection[];
  variants: Record<string, Partial<Record<'simple' | 'example', AnswerBlock[]>>>;
}
export interface ProgressRow { lesson: string; section_idx: number; done: boolean; quiz_score: number | null }
export interface QuizQuestion { id: string; lesson: string | null; module: string | null; question: string; options: string[] }
export interface QuizResult { score: number; correct: number; total: number; results: { id: string; lesson: string | null; correct: boolean; answer: number; why: string }[] }
export interface StudyCard { id: string; course: string; lesson: string | null; front: string; back: string; ease: number; interval_days: number; due: string; reps: number; lapses: number; course_title?: string }
export interface StartOutcome extends Partial<StudyCourse> {
  outcome: 'started' | 'existing' | 'asking' | 'confirm' | 'declined' | 'cancelled';
  message?: string;
  estimate?: number;
  questions?: { id: string; prompt?: string; question?: string; options?: ({ label: string; value: string } | string)[]; items?: string[] }[];
}

const K = ['study'] as const;

export const useStudyCourses = () =>
  useQuery({
    queryKey: [...K, 'courses'],
    queryFn: ({ signal }) => get<{ courses: StudyCourse[] }>('/api/study/courses', signal),
    refetchInterval: (q) => (q.state.data?.courses.some((c) => isActiveCourse(c.status)) ? 4000 : 30000),
  });

/** One course; polled every 2.5 s while it is being written so new lessons appear in the rail without a reload. */
export const useStudyCourse = (id: string | undefined) =>
  useQuery({
    queryKey: [...K, 'course', id],
    enabled: !!id,
    queryFn: ({ signal }) => get<StudyCourse>(`/api/study/courses/${id}`, signal),
    refetchInterval: (q) => (isActiveCourse(q.state.data?.status) || q.state.data?.status === 'waiting' ? 2500 : false),
  });

export const useStudyLesson = (cid: string | undefined, lid: string | undefined, status?: LessonStatus, version?: number) =>
  useQuery({
    queryKey: [...K, 'lesson', cid, lid, status, version],
    enabled: !!cid && !!lid && status !== 'todo',
    queryFn: ({ signal }) => get<StudyLesson>(`/api/study/courses/${cid}/lessons/${lid}`, signal),
    refetchInterval: (q) => (q.state.data?.status === 'writing' ? 2500 : false),
  });

export const useProgress = (cid: string | undefined) =>
  useQuery({
    queryKey: [...K, 'progress', cid],
    enabled: !!cid,
    queryFn: ({ signal }) => get<{ progress: Record<string, ProgressRow> }>(`/api/study/courses/${cid}/progress`, signal),
  });

function useInvalidate() {
  const qc = useQueryClient();
  return () => void qc.invalidateQueries({ queryKey: K });
}

export function useStartCourse() {
  const inv = useInvalidate();
  return useMutation({
    mutationFn: (b: { text: string; session?: string; confirm?: boolean; mode?: StudyMode | ''; level?: StudyLevel | ''; engine?: StudyEngine }) => post<StartOutcome>('/api/study/courses', b),
    onSuccess: inv,
  });
}

export function useAnswerCourse(id: string) {
  const inv = useInvalidate();
  return useMutation({ mutationFn: (text: string) => post<StartOutcome>(`/api/study/courses/${id}/answer`, { text }), onSuccess: inv });
}

export function useCourseAction(id: string) {
  const inv = useInvalidate();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (action: 'cancel' | 'resume') => post<StudyCourse>(`/api/study/courses/${id}/${action}`),
    onSuccess: () => {
      inv();
      void qc.invalidateQueries({ queryKey: ['work'] });
    },
  });
}

export function useRetryLesson(cid: string) {
  const inv = useInvalidate();
  return useMutation({ mutationFn: (lid: string) => post<StudyLesson>(`/api/study/courses/${cid}/lessons/${lid}/retry`), onSuccess: inv });
}

export const prioritizeLesson = (cid: string, lesson: string) => post<{ ok: boolean }>(`/api/study/courses/${cid}/priority`, { lesson });

export function useSaveProgress(cid: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: { lesson: string; section_idx?: number; done?: boolean }) => post<{ progress: Record<string, ProgressRow> }>(`/api/study/courses/${cid}/progress`, b),
    onSuccess: (d) => {
      qc.setQueryData([...K, 'progress', cid], d);
      void qc.invalidateQueries({ queryKey: [...K, 'course', cid] });
    },
  });
}

export function useRenameCourse(id: string) {
  const inv = useInvalidate();
  return useMutation({ mutationFn: (title: string) => patch<StudyCourse>(`/api/study/courses/${id}`, { title }), onSuccess: inv });
}

export function useArchiveCourse() {
  const inv = useInvalidate();
  return useMutation({ mutationFn: (b: { id: string; archived: boolean }) => post<StudyCourse>(`/api/study/courses/${b.id}/archive`, { archived: b.archived }), onSuccess: inv });
}

export function useDeleteCourse() {
  const inv = useInvalidate();
  return useMutation({ mutationFn: (id: string) => del<void>(`/api/study/courses/${id}`), onSuccess: inv });
}

export const useQuiz = (cid: string | undefined, lesson?: string) =>
  useQuery({
    queryKey: [...K, 'quiz', cid, lesson ?? ''],
    enabled: !!cid,
    queryFn: ({ signal }) => get<{ questions: QuizQuestion[] }>(`/api/study/courses/${cid}/quiz${lesson ? `?lesson=${encodeURIComponent(lesson)}` : ''}`, signal),
  });

export function useSubmitQuiz(cid: string) {
  const inv = useInvalidate();
  return useMutation({ mutationFn: (answers: Record<string, number>) => post<QuizResult>(`/api/study/courses/${cid}/quiz/submit`, { answers }), onSuccess: inv });
}

export const useWeakLessons = (cid: string | undefined) =>
  useQuery({
    queryKey: [...K, 'weak', cid],
    enabled: !!cid,
    queryFn: ({ signal }) => get<{ lessons: { lesson: string; title: string; mastery: number }[] }>(`/api/study/courses/${cid}/weak`, signal),
  });

export const useCards = (cid: string | undefined, due: boolean) =>
  useQuery({
    queryKey: [...K, 'cards', cid, due],
    enabled: !!cid,
    queryFn: ({ signal }) => get<{ cards: StudyCard[] }>(`/api/study/courses/${cid}/cards?due=${due}`, signal),
  });

export const useDueCards = () =>
  useQuery({
    queryKey: [...K, 'due'],
    queryFn: ({ signal }) => get<{ count: number; cards: StudyCard[] }>('/api/study/cards/due', signal),
    refetchInterval: 60000,
  });

export function useGradeCard() {
  const inv = useInvalidate();
  return useMutation({ mutationFn: (b: { id: string; grade: 'again' | 'hard' | 'good' | 'easy' }) => post<StudyCard>(`/api/study/cards/${b.id}/grade`, { grade: b.grade }), onSuccess: inv });
}

/** The chat session a course's reader talks in (the one that started it, else a new one). */
export function useCourseSession() {
  return useMutation({ mutationFn: (cid: string) => post<{ session: string }>(`/api/study/courses/${cid}/session`) });
}

export const setFocus = (session: string, b: { course: string; lesson?: string | null; section?: string | null; selection?: string }) =>
  put<unknown>(`/api/study/focus/${session}`, b);
export const clearFocus = (session: string) => api<void>(`/api/study/focus/${session}`, { method: 'DELETE' });

export const exportUrl = (cid: string, fmt: 'md' | 'html') => `/api/study/courses/${cid}/export?fmt=${fmt}`;

export interface StudySettings {
  enabled: boolean;
  budget_usd: number;
  confirm_usd: number;
  max_lessons: number;
  concurrency: number;
  images: boolean;
  default_mode: '' | StudyMode;
  default_level: '' | StudyLevel;
  image_backend: boolean;
  caps: { budget_usd: number; max_lessons: number; concurrency: number };
}

export const useStudySettings = () => useQuery({ queryKey: [...K, 'settings'], queryFn: ({ signal }) => get<StudySettings>('/api/study/settings', signal) });

export function useSaveStudySettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: Partial<Omit<StudySettings, 'image_backend' | 'caps'>>) => put<StudySettings>('/api/study/settings', b),
    onSuccess: (d) => qc.setQueryData([...K, 'settings'], d),
  });
}

export interface StudyUsage { courses: { course: string; title: string; calls: number; tokens: number; cost_usd: number }[]; total_usd: number }
export const useStudyUsage = () => useQuery({ queryKey: [...K, 'usage'], queryFn: ({ signal }) => get<StudyUsage>('/api/study/usage', signal) });

/** Read-aloud instructor: what is said for each section of a lesson, and whether the natural Indian voice is installed. */
export interface NarrationSection { id: string; title: string; chunks: string[]; text: string }
export const fetchNarration = (cid: string, lid: string, variant: 'original' | 'simple' | 'example' = 'original') =>
  get<{ lesson: string; sections: NarrationSection[] }>(`/api/study/courses/${cid}/lessons/${lid}/narration?variant=${variant}`);
export const useNarrationStatus = () =>
  useQuery({ queryKey: [...K, 'narration-status'], staleTime: 60_000, queryFn: ({ signal }) => get<{ natural: boolean; voices: Record<string, string> }>('/api/study/narration/status', signal) });
