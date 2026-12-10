import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { get, post } from './client';

/** The agent builder and the agent review: what can be picked, what an agent is made of, and saving it as a draft a person approves. */
export type Pattern = 'single' | 'sequential' | 'parallel' | 'critique' | 'debate' | 'coordinator';

export interface PatternInfo { id: Pattern; label: string; hint: string; lead: string; member: string; min: number }
export interface ToolOption { name: string; kind: string; risk: string; description: string; healthy: boolean; reason: string }
export interface SkillOption { name: string; description: string; tools: string[]; healthy: boolean; risk: string }
export interface AgentOption { name: string; title: string; description: string; status: string; pattern: Pattern; members: string[]; risk_ceiling: string }
export interface BuilderOptions { tools: ToolOption[]; skills: SkillOption[]; agents: AgentOption[]; risks: string[]; tiers: string[]; patterns: PatternInfo[] }

export interface AgentForm {
  name: string;
  title: string;
  description: string;
  persona: string;
  deliverable: string;
  tools: string[];
  skills: string[];
  risk_ceiling: string;
  tier: string;
  pattern: Pattern;
  members: string[];
  rounds: number;
  examples: string[];
}
export const EMPTY_FORM: AgentForm = {
  name: '', title: '', description: '', persona: 'You are … The team\'s task: {task}\nSay how you work and what you must never do.', deliverable: '',
  tools: [], skills: [], risk_ceiling: 'READ', tier: 'H1', pattern: 'single', members: [], rounds: 1, examples: [],
};

export interface LayoutCell { id: string; role: string }
export interface MemberView { id: string; exists: boolean; title: string; description: string; status: string; pattern: Pattern; risk_ceiling: string; tools: string[]; skills: string[]; has_members: boolean }
export interface SkillView { name: string; exists: boolean; healthy: boolean; description: string; body: string; tools: string[] }
export interface ToolView { name: string; kind?: 'tool' | 'mcp'; server?: string; exists: boolean; risk: string; description: string; healthy: boolean; reason: string; available: boolean; via: string[] }
export interface Finding { level: 'error' | 'warning'; code: string; message: string }
export interface CheckRow { name: string; ok: boolean; detail: string }
export interface AgentView {
  name: string;
  title: string;
  description: string;
  status: string;
  version?: number | null;
  persona: string;
  deliverable: string;
  tier: string;
  risk_ceiling: string;
  max_steps: number;
  max_cost_usd: number;
  examples: string[];
  negative_phrases: string[];
  pattern: Pattern;
  rounds: number;
  pattern_info: PatternInfo;
  layout: LayoutCell[][];
  members: MemberView[];
  skills: SkillView[];
  tools: ToolView[];
  files?: { kind: 'agent' | 'skill'; name: string; path: string; text: string; exists?: boolean }[];
  mcp?: { server: string; tools: string[] }[];
  max_risk: string;
  estimated_cost_usd: number;
  agents_in_run: number;
  findings: Finding[];
  ok: boolean;
  text: string;
  error?: string;
  // saved agents only
  staged?: boolean;
  uses?: number;
  success_rate?: number | null;
  source?: string;
  verified?: boolean | null;
  report?: { passed: boolean; manual: boolean; created_at?: string; checks: CheckRow[] } | null;
  changes?: { tools_added: string[]; tools_removed: string[]; skills_added: string[]; skills_removed: string[]; members_added: string[]; members_removed: string[]; pattern: string[] };
  live?: { tools: string[]; skills: string[]; members: string[]; pattern: string };
}

export const useBuilderOptions = () => useQuery({ queryKey: ['agent-builder-options'], queryFn: ({ signal }) => get<BuilderOptions>('/api/agent-builder/options', signal), staleTime: 30_000 });
export const useAgentView = (name: string | null, refetchKey?: unknown) =>
  useQuery({ queryKey: ['agent-inspect', name, refetchKey ?? null], queryFn: ({ signal }) => get<AgentView>(`/api/agents/${name}/inspect`, signal), enabled: !!name });

/** The form as the server sees it, re-read a moment after you stop typing. Nothing is saved. */
export const useAgentPreview = (form: AgentForm, enabled: boolean) =>
  useQuery({
    queryKey: ['agent-preview', form],
    queryFn: () => post<AgentView>('/api/agent-builder/preview', { form }),
    enabled: enabled && form.name.trim().length > 0,
    placeholderData: (prev) => prev,
    staleTime: 0,
  });

export function useCompose() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (form: AgentForm) => post<{ kind: 'drafted' | 'staged'; name: string; findings: Finding[] }>('/api/agents/compose', { form }),
    onSuccess: () => {
      for (const k of ['garden', 'agents', 'agent', 'agent-inspect', 'garden-review', 'garden-pending', 'agent-builder-options']) void qc.invalidateQueries({ queryKey: [k] });
    },
  });
}

export function formOf(v: AgentView): AgentForm {
  return {
    name: v.name, title: v.title, description: v.description, persona: v.persona, deliverable: v.deliverable,
    tools: v.tools.filter((t) => t.via.includes('agent')).map((t) => t.name), skills: v.skills.map((s) => s.name), risk_ceiling: v.risk_ceiling, tier: v.tier,
    pattern: v.pattern, members: v.members.map((m) => m.id), rounds: v.rounds, examples: v.examples,
  };
}

export interface TryResult { passed: boolean; status: string; final: string; notes: string; steps: { tool: string; status: string; dry: boolean }[] }
/** Describe tab: one sentence (or a change) in, a filled form out. Nothing is saved. */
export const useSuggest = () => useMutation({ mutationFn: (v: { request: string; form?: AgentForm }) => post<{ form: AgentForm; view: AgentView }>('/api/agent-builder/suggest', v) });
/** Test pane: a dry run of the agent as it is in the form. Nothing is sent or changed. */
export const useTryForm = () => useMutation({ mutationFn: (v: { form: AgentForm; sample: string }) => post<TryResult>('/api/agent-builder/try', v) });
