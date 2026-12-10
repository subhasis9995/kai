import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { del, get, post, put } from './client';

/** Settings > Backups (src/kai/backup_api.py). Backups live in `<state>/backups`; a restore is staged and applied on the next start. */
export interface BackupRow {
  name: string;
  size_bytes: number;
  created_at: string;
  kind: 'auto' | 'manual' | 'prerestore';
  encrypted: boolean;
}

export interface BackupSettings {
  enabled: boolean;
  hour: number;
  keep: number;
}

export interface PendingRestore {
  name: string | null;
  staged_at?: string;
  created_at?: string;
  file_count?: number;
}

export interface BackupList {
  backups: BackupRow[];
  pending_restore: PendingRestore | null;
  settings: BackupSettings;
  encryption: boolean;
}

/** `GET /api/health/security` (src/kai/security.py): is the API guarded by a token, and is it reachable from other machines? */
export interface SecurityStatus {
  host: string;
  loopback: boolean;
  token_required: boolean;
  level: 'ok' | 'notice' | 'danger';
  warning: string | null;
}

const K = ['backups'] as const;

export const useBackups = () => useQuery({ queryKey: K, queryFn: ({ signal }) => get<BackupList>('/api/backups', signal) });
export const useSecurityStatus = () =>
  useQuery({ queryKey: ['security-status'], queryFn: ({ signal }) => get<SecurityStatus>('/api/health/security', signal) });

/** Download link for one backup (the browser sends the session cookie). */
export const backupUrl = (name: string) => `/api/backups/${encodeURIComponent(name)}`;

function useInvalidating<A, R>(fn: (a: A) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: fn, onSuccess: () => qc.invalidateQueries({ queryKey: K }) });
}

export const useBackupNow = () => useInvalidating((_: void) => post<BackupRow>('/api/backups'));
export const useDeleteBackup = () => useInvalidating((name: string) => del<{ deleted: string }>(backupUrl(name)));
export const useRestoreBackup = () =>
  useInvalidating(({ name, passphrase }: { name: string; passphrase?: string }) =>
    post<{ staged: boolean; restart_required: boolean }>(`${backupUrl(name)}/restore`, { confirm: true, passphrase: passphrase ?? '' }),
  );
export const useCancelRestore = () => useInvalidating((_: void) => del<{ cancelled: boolean }>('/api/backups/pending-restore'));
export const useSaveBackupSettings = () => useInvalidating((b: Partial<BackupSettings>) => put<BackupSettings>('/api/backups/settings', b));
