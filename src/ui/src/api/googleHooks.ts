import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { del, get, patch, post, put } from './client';

export interface GoogleStatus {
  client_configured: boolean;
  connected: boolean;
  email: string | null;
  status: string;
  scopes: string[];
  redirect_uri: string;
  available_scopes?: string[];
  accounts?: { email: string; is_active: boolean }[];
}
export interface MailStatus {
  provider: 'gmail' | 'imap';
  account: string;
  imap: { imap_host?: string; imap_port?: number; smtp_host?: string; smtp_port?: number; user?: string; from_name?: string };
  gmail: GoogleStatus;
}
export interface Attachment {
  id: string;
  filename: string;
  mime: string;
  size: number;
}
export interface MailMessage {
  id: string;
  thread_id: string;
  account?: string;
  account_label?: string;
  account_color?: string;
  from: string;
  to: string;
  cc: string;
  subject: string;
  date: string;
  snippet: string;
  body?: string;
  attachments: Attachment[];
}
export interface CalEvent {
  id: string;
  summary: string;
  location: string;
  start: { dateTime?: string; date?: string };
  end: { dateTime?: string; date?: string };
  attendees: string[];
  link: string;
}

export interface MailAccount {
  id: string;
  type: 'gmail' | 'imap';
  email: string;
  name: string;
  provider: 'gmail' | 'imap';
  status: string;
  is_active: boolean;
  imap_host?: string;
  smtp_host?: string;
  label?: string;
  color?: string;
  agent_access?: 'off' | 'read' | 'draft' | 'send';
  triage_enabled?: boolean;
  is_default_sender?: boolean;
}

export interface CategorizedMailItem {
  id: string;
  thread_id: string;
  account?: string;
  account_label?: string;
  account_color?: string;
  from: string;
  to: string;
  subject: string;
  date: string;
  snippet: string;
  body?: string;
  category: 'needs_reply' | 'promotional' | 'no_reply' | 'ignore';
  category_label: string;
  is_manager: boolean;
  urgency: 'high' | 'medium' | 'low';
  attention_reason: string;
  summary: string;
  allowed_actions: ('reply' | 'archive' | 'delete' | 'dismiss')[];
}

export interface UnifiedMailResponse {
  scope: string;
  accounts: MailAccount[];
  unread_counts: Record<string, number>;
  messages: MailMessage[];
}

export interface CategorizedMailResponse {
  account: MailAccount | null;
  counts: {
    total: number;
    needs_reply: number;
    promotional: number;
    no_reply: number;
    ignore: number;
  };
  items: CategorizedMailItem[];
}

export interface ReplySuggestionResponse {
  draft_subject: string;
  draft_body: string;
  suggested_tones: { id: string; label: string }[];
}

export const useGoogleStatus = () => useQuery({ queryKey: ['google-status'], queryFn: ({ signal }) => get<GoogleStatus>('/api/google/status', signal), refetchInterval: 4000 });
export const useMailStatus = () => useQuery({ queryKey: ['mail-status'], queryFn: ({ signal }) => get<MailStatus>('/api/mail/status', signal), refetchInterval: 4000 });
export const useMailAccounts = () =>
  useQuery({ queryKey: ['mail-accounts'], queryFn: ({ signal }) => get<{ accounts: MailAccount[]; active_account_id: string }>('/api/mail/accounts', signal), refetchInterval: 4000 });

export const useCategorizedMail = (accountId: string, period: string, q = '', enabled = true) =>
  useQuery({
    queryKey: ['mail-categorized', accountId, period, q],
    queryFn: ({ signal }) =>
      get<CategorizedMailResponse>(
        `/api/mail/categorized?account_id=${encodeURIComponent(accountId)}&period=${encodeURIComponent(period)}&q=${encodeURIComponent(q)}`,
        signal,
      ),
    enabled,
    refetchInterval: 15000,
  });

export interface MailSyncAccount {
  account: string;
  label: string;
  syncable: boolean;
  phase: string;
  last_sync_ts: string;
  floor_ts: number;
  error: string;
  stored: number;
  complete: boolean;
}
export interface MailSyncState {
  accounts: MailSyncAccount[];
  queued_triage: number;
}
export const useMailSyncState = () =>
  useQuery({ queryKey: ['mail-sync-state'], queryFn: ({ signal }) => get<MailSyncState>('/api/mail/sync-state', signal), refetchInterval: 5000 });

function invalidateMail(qc: ReturnType<typeof useQueryClient>) {
  for (const k of ['mail-categorized', 'mail-unified', 'mail-sync-state']) void qc.invalidateQueries({ queryKey: [k] });
}
export function useMailSync() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (accountId: string) => post<{ results: Record<string, unknown> }>('/api/mail/sync', accountId ? { account_id: accountId } : {}),
    onSettled: () => invalidateMail(qc),
  });
}
export function useLoadOlderMail() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { accountId: string; days?: number }) =>
      post<{ results: Record<string, { added: number; complete: boolean; limit?: string }> }>('/api/mail/load-older', { account_id: v.accountId, days: v.days }),
    onSettled: () => invalidateMail(qc),
  });
}

export const useMailSearch = (q: string, enabled: boolean, accountId = '') =>
  useQuery({
    queryKey: ['mail-search', q, accountId],
    queryFn: ({ signal }) =>
      get<{ messages: MailMessage[] }>(
        `/api/google/mail?q=${encodeURIComponent(q)}${accountId ? `&account_id=${encodeURIComponent(accountId)}` : ''}`,
        signal,
      ),
    enabled,
    retry: false,
  });
export const useThread = (id: string | null, accountId = '') =>
  useQuery({
    queryKey: ['mail-thread', id, accountId],
    queryFn: ({ signal }) =>
      get<{ messages: MailMessage[] }>(
        `/api/google/mail/threads/${encodeURIComponent(id!)}${accountId ? `?account_id=${encodeURIComponent(accountId)}` : ''}`,
        signal,
      ),
    enabled: !!id,
    retry: false,
  });
export const useUnifiedMail = (scope: string, q = '', period = 'today', enabled = true) =>
  useQuery({
    queryKey: ['mail-unified', scope, period, q],
    queryFn: ({ signal }) =>
      get<UnifiedMailResponse>(
        `/api/mail/unified?scope=${encodeURIComponent(scope)}&period=${encodeURIComponent(period)}&q=${encodeURIComponent(q)}`,
        signal,
      ),
    enabled,
    retry: false,
  });
export const useEvents = (start: string, end: string, enabled: boolean) =>
  useQuery({ queryKey: ['cal-events', start, end], queryFn: ({ signal }) => get<{ events: CalEvent[] }>(`/api/google/calendar?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`, signal), enabled, retry: false });

function useRefresh() {
  const qc = useQueryClient();
  return () => {
    for (const k of ['google-status', 'mail-status', 'mail-accounts', 'mail-categorized', 'mail-search', 'mail-thread', 'cal-events']) void qc.invalidateQueries({ queryKey: [k] });
  };
}

export function useSetActiveMailAccount() {
  const r = useRefresh();
  return useMutation({
    mutationFn: (accountId: string) => post<{ accounts: MailAccount[]; active_account_id: string }>('/api/mail/accounts/active', { account_id: accountId }),
    onSuccess: r,
  });
}

export function useConnectAnotherGoogle() {
  return useMutation({ mutationFn: (scopes: string[]) => post<{ url: string }>('/api/mail/accounts/connect-google', { scopes }) });
}

export function useAddImapAccount() {
  const r = useRefresh();
  return useMutation({
    mutationFn: (body: Record<string, unknown>) => post<{ accounts: MailAccount[]; active_account_id: string }>('/api/mail/accounts/imap', body),
    onSuccess: r,
  });
}

export function useDeleteMailAccount() {
  const r = useRefresh();
  return useMutation({
    mutationFn: (accountId: string) => del<{ accounts: MailAccount[]; active_account_id: string }>(`/api/mail/accounts/${encodeURIComponent(accountId)}`),
    onSuccess: r,
  });
}

export function useUpdateMailAccountPrefs() {
  const r = useRefresh();
  return useMutation({
    mutationFn: ({ accountId, patch: body }: { accountId: string; patch: Partial<MailAccount> }) =>
      patch<{ account_id: string; prefs: MailAccount; accounts: MailAccount[] }>(
        `/api/mail/accounts/${encodeURIComponent(accountId)}/prefs`,
        body,
      ),
    onSuccess: r,
  });
}

export function useMailAction() {
  const r = useRefresh();
  return useMutation({
    mutationFn: (b: { account_id?: string; message_id: string; action: 'archive' | 'delete' | 'dismiss' }) =>
      post<{ ok: boolean; action: string; id: string }>('/api/mail/action', b),
    onSuccess: r,
  });
}

export function useMailBatchAction() {
  const r = useRefresh();
  return useMutation({
    mutationFn: (b: { account_id?: string; message_ids: string[]; action: 'archive' | 'delete' | 'dismiss' }) =>
      post<{ ok: boolean; action: string; count: number; ids: string[] }>('/api/mail/batch-action', b),
    onSuccess: r,
  });
}

export function useSuggestReply() {
  return useMutation({
    mutationFn: (b: { account_id?: string; message_id?: string; subject: string; from_addr: string; body?: string; instruction?: string; tone?: string }) =>
      post<ReplySuggestionResponse>('/api/mail/suggest-reply', b),
  });
}

export function useSendReply() {
  const r = useRefresh();
  return useMutation({
    mutationFn: (b: { account_id?: string; to: string[]; subject: string; body: string; thread_id?: string; in_reply_to?: string; save_draft_only?: boolean }) =>
      post<{ ok: boolean; sent?: boolean; draft?: boolean }>('/api/mail/send-reply', b),
    onSuccess: r,
  });
}
export function useSetClient() {
  const r = useRefresh();
  return useMutation({ mutationFn: (b: { client_id: string; client_secret: string }) => put<GoogleStatus>('/api/google/client', b), onSuccess: r });
}
export function useConnectGoogle() {
  return useMutation({ mutationFn: (scopes: string[]) => post<{ url: string }>('/api/google/connect', { scopes }) });
}
export function useDisconnectGoogle() {
  const r = useRefresh();
  return useMutation({ mutationFn: (email?: string) => post<GoogleStatus>('/api/google/disconnect', email ? { email } : {}), onSuccess: r });
}
export function useDisconnectAllGoogle() {
  const r = useRefresh();
  return useMutation({ mutationFn: () => post<GoogleStatus>('/api/google/disconnect-all'), onSuccess: r });
}
export function useSetActiveGoogleAccount() {
  const r = useRefresh();
  return useMutation({ mutationFn: (email: string) => post<GoogleStatus>('/api/google/accounts/active', { account_id: email }), onSuccess: r });
}
export function useSetImap() {

  const r = useRefresh();
  return useMutation({ mutationFn: (b: Record<string, unknown>) => put<MailStatus>('/api/mail/imap', b), onSuccess: r });
}
export function useClearImap() {
  const r = useRefresh();
  return useMutation({ mutationFn: () => del<MailStatus>('/api/mail/imap'), onSuccess: r });
}
export function useSetProvider() {
  const r = useRefresh();
  return useMutation({ mutationFn: (provider: string) => put<MailStatus>('/api/mail/provider', { provider }), onSuccess: r });
}

export interface TasksSyncStatus {
  connected: boolean;
  sync_enabled: boolean;
}
export const useTasksSyncStatus = () => useQuery({ queryKey: ['tasks-sync-status'], queryFn: ({ signal }) => get<TasksSyncStatus>('/api/google/tasks/status', signal), refetchInterval: 4000 });
export function useSetTasksSyncEnabled() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (enabled: boolean) => put<TasksSyncStatus>('/api/google/tasks/sync-enabled', { enabled }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['tasks-sync-status'] }),
  });
}
export interface TasksSyncSummary {
  created_local: number;
  created_remote: number;
  updated_local: number;
  updated_remote: number;
  conflicts: number;
}
export const useSyncTasksNow = () => useMutation({ mutationFn: () => post<TasksSyncSummary>('/api/todo/google-sync') });

export const SCOPE_LABEL: Record<string, string> = {
  'mail.read': 'Read mail',
  'mail.compose': 'Save drafts',
  'mail.send': 'Send mail (each send asks you first)',
  'mail.modify': 'Archive / label mail',
  'calendar.read': 'Read calendar',
  'calendar.write': 'Create and change events (each change asks you first)',
  tasks: 'Sync to-dos with Google Tasks',
};
export const IMAP_PRESETS: Record<string, { imap_host: string; smtp_host: string; smtp_port: number }> = {
  'Outlook / Hotmail': { imap_host: 'outlook.office365.com', smtp_host: 'smtp-mail.outlook.com', smtp_port: 587 },
  Yahoo: { imap_host: 'imap.mail.yahoo.com', smtp_host: 'smtp.mail.yahoo.com', smtp_port: 465 },
  iCloud: { imap_host: 'imap.mail.me.com', smtp_host: 'smtp.mail.me.com', smtp_port: 587 },
  Fastmail: { imap_host: 'imap.fastmail.com', smtp_host: 'smtp.fastmail.com', smtp_port: 465 },
  'Gmail (app password)': { imap_host: 'imap.gmail.com', smtp_host: 'smtp.gmail.com', smtp_port: 465 },
};
