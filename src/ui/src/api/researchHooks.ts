import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { del, get, post, put } from './client';
import type { JobTokens } from '@/components/TokenBadge';
import type { AnswerBlock, AnswerSource } from '@/features/chat/answer/types';

/** Deep research reports (kai.research, SPEC-research). Shapes mirror `ResearchStore.get_report`; the list leaves out the report text. */
export type ResearchStatus =
  | 'scoping' | 'planning' | 'awaiting_plan' | 'researching' | 'synthesizing' | 'reviewing' | 'ready' | 'paused' | 'failed' | 'cancelled' | 'interrupted';
export type Lens = 'market' | 'academic' | 'explainer';
export type Depth = 'quick' | 'standard' | 'deep';
export const ACTIVE_RESEARCH: ResearchStatus[] = ['scoping', 'planning', 'researching', 'synthesizing', 'reviewing'];
export const isActiveResearch = (s: ResearchStatus | undefined) => !!s && ACTIVE_RESEARCH.includes(s);
export const isLiveResearch = (s: ResearchStatus | undefined) => isActiveResearch(s) || s === 'awaiting_plan' || s === 'paused';
export const isResumableResearch = (s: ResearchStatus | undefined) => s === 'paused' || s === 'failed' || s === 'interrupted';

export interface ResearchUnit {
  id: string;
  question: string;
  section: string;
  status: 'todo' | 'running' | 'done' | 'empty' | 'failed';
  sources: number;
  notes: number;
}
export interface ResearchOutlineSection {
  id: string;
  title: string;
  goal: string;
  units: string[];
}
export interface ReportSection {
  id: string;
  title: string;
  goal: string;
  confidence: 'high' | 'medium' | 'low';
  blocks: AnswerBlock[];
  sources: number[];
}
export interface ResearchSource {
  n: number;
  url: string;
  title: string;
  trust: 'official' | 'paper' | 'web';
}
export interface ReportBody {
  title: string;
  topic: string;
  lens: Lens;
  depth: Depth;
  version: number;
  summary: AnswerBlock[];
  sections: ReportSection[];
  limitations: string[];
  sources: ResearchSource[];
}
export interface ResearchQa {
  q: string;
  a: string;
  covered: boolean;
}
export interface ResearchReport {
  id: string;
  session: string;
  topic: string;
  lens: Lens;
  depth: Depth;
  status: ResearchStatus;
  step: string;
  title: string;
  outline: ResearchOutlineSection[];
  units: ResearchUnit[];
  sections_done: string[];
  version: number;
  cost: number;
  error: string;
  flags: { approved?: boolean; deepen?: string[]; notes?: string[]; qa?: ResearchQa[] };
  created_at: string;
  updated_at: string;
  tokens?: JobTokens | null;
  report?: ReportBody | Record<string, never>;
  markdown?: string;
  sources?: ResearchSource[];
}

const refresh = (qc: ReturnType<typeof useQueryClient>) => {
  void qc.invalidateQueries({ queryKey: ['research'] });
  void qc.invalidateQueries({ queryKey: ['work'] });
};

export const useResearchReports = () =>
  useQuery({
    queryKey: ['research', 'list'],
    queryFn: ({ signal }) => get<{ reports: ResearchReport[] }>('/api/research', signal),
    refetchInterval: (q) => (q.state.data?.reports.some((r) => isActiveResearch(r.status)) ? 3000 : false),
  });

export const useResearchReport = (id: string) =>
  useQuery({
    queryKey: ['research', id],
    queryFn: ({ signal }) => get<ResearchReport>(`/api/research/${id}`, signal),
    refetchInterval: (q) => (isActiveResearch(q.state.data?.status) ? 2000 : false),
  });

export function useStartResearch() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (v: { topic: string; lens?: Lens | ''; depth?: Depth | '' }) => post<ResearchReport>('/api/research', v), onSuccess: () => refresh(qc) });
}

export type ResearchAction = 'pause' | 'resume' | 'approve' | 'cancel';
export function useResearchAction() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: ({ id, action }: { id: string; action: ResearchAction }) => post<ResearchReport>(`/api/research/${id}/${action}`), onSuccess: () => refresh(qc) });
}

export function useAddQuestion() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: ({ id, question, section }: { id: string; question: string; section?: string }) => post<ResearchReport>(`/api/research/${id}/questions`, { question, section: section ?? '' }), onSuccess: () => refresh(qc) });
}

export function useRemoveQuestion() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: ({ id, uid }: { id: string; uid: string }) => del<ResearchReport>(`/api/research/${id}/questions/${uid}`), onSuccess: () => refresh(qc) });
}

export function useAskResearch() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, text }: { id: string; text: string }) => post<{ answer: string; covered: boolean; cites: number[] }>(`/api/research/${id}/ask`, { text }),
    onSuccess: () => refresh(qc),
  });
}

export function useDeepenResearch() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: ({ id, text }: { id: string; text: string }) => post<ResearchReport>(`/api/research/${id}/deepen`, { text }), onSuccess: () => refresh(qc) });
}

export interface ResearchSettings {
  budget_usd: number;
  approve_plan: 'deep' | 'always' | 'never';
  budget_max_usd: number;
}

export const useResearchSettings = () =>
  useQuery({ queryKey: ['research', 'settings'], queryFn: ({ signal }) => get<ResearchSettings>('/api/research/settings', signal) });

export function useSaveResearchSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: Partial<Pick<ResearchSettings, 'budget_usd' | 'approve_plan'>>) => put<ResearchSettings>('/api/research/settings', v),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['research', 'settings'] }),
  });
}

export const toAnswerSources = (s: ResearchSource[] | undefined): AnswerSource[] =>
  (s ?? []).map((x) => ({ n: x.n, title: x.title || x.url, url: x.url, host: safeHost(x.url) }));

function safeHost(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return '';
  }
}
