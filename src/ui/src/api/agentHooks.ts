import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { del, get, post, put } from './client';

export type Risk = 'READ' | 'WRITE_LOCAL' | 'WRITE_EXTERNAL' | 'DESTRUCTIVE' | 'FINANCIAL' | 'CREDENTIAL';
export type Provenance = Record<string, 'user' | 'untrusted' | 'model'>;

export interface Review {
  id: string;
  created: string;
  expires: string;
  status: 'pending' | 'approved' | 'rejected' | 'expired' | 'superseded' | 'executed' | 'uncertain' | 'failed';
  tool: string;
  risk: string;
  task_id: number | null;
  account: string;
  account_label?: string;
  account_color?: string;
  args: Record<string, unknown>;
  version: number;
  summary: string;
  provenance: Provenance;
  reason: string;
  /** the site the action was proposed for; set for browser actions */
  domain?: string;
  /** true when approving could also remember the site (a plain "first interaction with this site" review) */
  allow_domain_offer?: boolean;
}
export interface Receipt {
  id: string;
  ts: string;
  tool: string;
  risk: string;
  outcome: 'ok' | 'fail' | 'uncertain';
  summary: string;
  undo: { tool: string } | null;
  undone: number;
  task_id: number | null;
}
export interface Grant {
  domain: string;
  kind: 'read' | 'interact' | 'login' | 'script' | 'cookies';
  ts: string;
}
export interface DesktopApp {
  app: string;
  ts: string;
  source: string;
}
export interface Permissions {
  grants: Grant[];
  autonomy: string;
  levels: string[];
  paused: boolean;
  vault: string[];
  desktop_apps: DesktopApp[];
}
export interface AgentState {
  paused: boolean;
  reason: string;
  pending_reviews: number;
  tools: number;
}
export interface DesktopOverlay {
  controlling: boolean;
  target: string | null;
  granted_apps: string[];
  paused: boolean;
}
export interface DecideResult {
  status: string;
  reason: string;
  error_code: string | null;
  receipt_id: string | null;
  /** set when the approval also allowed the site for interaction */
  granted_domain?: string | null;
}

const inv = (qc: ReturnType<typeof useQueryClient>) => () => {
  for (const k of ['reviews', 'review', 'needs-you', 'agent-activity', 'receipts', 'permissions', 'agent-state', 'desktop-overlay']) void qc.invalidateQueries({ queryKey: [k] });
};

export interface NeedsYouItem {
  kind: string;
  id: string | number;
  title: string;
  link: string;
  account?: string;
  account_label?: string;
  account_color?: string;
  thread_key?: string;
  question?: string;
  options?: string[];
}

export interface NeedsYouResponse {
  count: number;
  paused: boolean;
  reason: string;
  items: NeedsYouItem[];
  reviews: Review[];
}

export const useNeedsYouQueue = () =>
  useQuery({ queryKey: ['needs-you'], queryFn: ({ signal }) => get<NeedsYouResponse>('/api/needs-you', signal), refetchInterval: 5_000 });

export const useReviews = () =>
  useQuery({ queryKey: ['reviews'], queryFn: ({ signal }) => get<{ reviews: Review[] }>('/api/reviews', signal), refetchInterval: 5_000 });
export const useReview = (id: string | null | undefined) =>
  useQuery({
    queryKey: ['review', id],
    queryFn: ({ signal }) => get<Review>(`/api/reviews/${id}`, signal),
    enabled: !!id,
    refetchInterval: 5_000,
  });
export const useReceipts = () => useQuery({ queryKey: ['receipts'], queryFn: ({ signal }) => get<{ receipts: Receipt[] }>('/api/receipts?limit=50', signal) });
export const usePermissions = () => useQuery({ queryKey: ['permissions'], queryFn: ({ signal }) => get<Permissions>('/api/permissions', signal) });
export const useAgentState = () =>
  useQuery({ queryKey: ['agent-state'], queryFn: ({ signal }) => get<AgentState>('/api/agent/state', signal), refetchInterval: 5_000 });

export function useDecide() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, approve, version, allowDomain }: { id: string; approve: boolean; version: number; allowDomain?: boolean }) =>
      post<DecideResult>(`/api/reviews/${id}/decide`, { approve, version, ...(allowDomain ? { allow_domain: true } : {}) }),
    onSettled: inv(qc),
  });
}
export function useEditReview() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, args }: { id: string; args: Record<string, unknown> }) => put<Review>(`/api/reviews/${id}`, { args }),
    onSettled: inv(qc),
  });
}
export function useUndo() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (id: string) => post(`/api/receipts/${id}/undo`), onSettled: inv(qc) });
}
export function usePause() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (pause: boolean) => post<AgentState>(pause ? '/api/agent/pause' : '/api/agent/resume', {}), onSettled: inv(qc) });
}
export function useAddGrant() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (g: { domain: string; kind: string }) => post('/api/permissions/grants', g), onSettled: inv(qc) });
}
export function useRevokeGrant() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (g: { domain: string; kind: string }) => del(`/api/permissions/grants?domain=${encodeURIComponent(g.domain)}&kind=${g.kind}`),
    onSettled: inv(qc),
  });
}
export function useSetAutonomy() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (level: string) => put('/api/permissions/autonomy', { level }), onSettled: inv(qc) });
}
export function useAddDesktopApp() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (app: string) => post('/api/permissions/desktop-apps', { app }), onSettled: inv(qc) });
}
export function useRevokeDesktopApp() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (app: string) => del(`/api/permissions/desktop-apps?app=${encodeURIComponent(app)}`), onSettled: inv(qc) });
}
// Polled by the "Kai is controlling <app>" overlay banner (C-D4) - short interval since it must
// disappear promptly once a run releases control or the user hits Stop.
export const useDesktopOverlay = () =>
  useQuery({ queryKey: ['desktop-overlay'], queryFn: ({ signal }) => get<DesktopOverlay>('/api/desktop/overlay', signal), refetchInterval: 3_000 });
