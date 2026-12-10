import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { del, get, post, put } from './client';

export interface BackendInfo {
  name: string;
  available: boolean;
  reason: string;
  isolation: string;
  network: boolean;
}
export interface ComputerStatus {
  active: string | null;
  backends: BackendInfo[];
  workspace: string;
  used_bytes: number;
  quota_bytes: number;
  jobs: { id: string; command: string; status: string }[];
}
export interface Entry {
  name: string;
  path: string;
  dir: boolean;
  size: number;
  mtime: number;
}
export interface FilesResponse {
  path: string;
  entries: Entry[];
  used_bytes: number;
  quota_bytes: number;
}
export interface CommandRow {
  id: number;
  ts: string;
  command: string;
  exit_code: number | null;
  backend: string | null;
  duration_ms: number | null;
  timed_out: number;
  stdout_tail: string;
  stderr_tail: string;
}
export interface RunResult {
  exit_code: number;
  ok: boolean;
  stdout: string;
  stderr: string;
  timed_out: boolean;
  truncated: boolean;
  duration_ms: number;
  backend: string;
}
export interface JobInfo {
  id: string;
  command: string;
  status: 'running' | 'done' | 'failed' | 'stopped' | 'timeout';
  exit_code: number | null;
  next: number;
  output: { stream: 'stdout' | 'stderr'; text: string }[];
}

export const useComputerStatus = () => useQuery({ queryKey: ['computer-status'], queryFn: ({ signal }) => get<ComputerStatus>('/api/computer/status', signal), refetchInterval: 15_000 });
export const useFiles = (path: string) =>
  useQuery({ queryKey: ['computer-files', path], queryFn: ({ signal }) => get<FilesResponse>(`/api/computer/files?path=${encodeURIComponent(path)}`, signal) });
export const useHistory = () => useQuery({ queryKey: ['computer-history'], queryFn: ({ signal }) => get<{ commands: CommandRow[] }>('/api/computer/history?limit=50', signal) });
export const readFile = (path: string) => get<{ path: string; content: string; truncated: boolean }>(`/api/computer/file?path=${encodeURIComponent(path)}`);
export const downloadUrl = (path: string) => `/api/computer/download?path=${encodeURIComponent(path)}`;

function useRefresh() {
  const qc = useQueryClient();
  return () => {
    for (const k of ['computer-files', 'computer-status', 'computer-history']) void qc.invalidateQueries({ queryKey: [k] });
  };
}
export function useWriteFile() {
  const refresh = useRefresh();
  return useMutation({ mutationFn: ({ path, content }: { path: string; content: string }) => put('/api/computer/file', { path, content }), onSuccess: refresh });
}
export function useMkdir() {
  const refresh = useRefresh();
  return useMutation({ mutationFn: (path: string) => post('/api/computer/mkdir', { path }), onSuccess: refresh });
}
export function useDeletePath() {
  const refresh = useRefresh();
  return useMutation({
    mutationFn: ({ path, recursive }: { path: string; recursive: boolean }) => del<{ files: number }>(`/api/computer/file?path=${encodeURIComponent(path)}&recursive=${recursive}`),
    onSuccess: refresh,
  });
}
export function useUpload() {
  const refresh = useRefresh();
  return useMutation({
    mutationFn: async ({ dir, file }: { dir: string; file: File }) => {
      const fd = new FormData();
      fd.set('path', dir);
      fd.set('file', file);
      const res = await fetch('/api/computer/upload', { method: 'POST', body: fd, credentials: 'same-origin' });
      if (!res.ok) throw new Error((await res.json().catch(() => null))?.error?.message ?? `Upload failed (HTTP ${res.status})`);
      return res.json() as Promise<{ path: string }>;
    },
    onSuccess: refresh,
  });
}
export function useRunCommand() {
  const refresh = useRefresh();
  return useMutation({ mutationFn: (command: string) => post<RunResult>('/api/computer/run', { command }), onSettled: refresh });
}
export const startJob = (command: string, interactive: boolean) => post<JobInfo>('/api/computer/jobs', { command, interactive });
export const jobInfo = (id: string, since: number) => get<JobInfo>(`/api/computer/jobs/${id}?since=${since}`);
export const jobInput = (id: string, text: string) => post(`/api/computer/jobs/${id}/input`, { text });
export const stopJob = (id: string) => post<JobInfo>(`/api/computer/jobs/${id}/stop`);

export const fmtBytes = (n: number) => (n < 1024 ? `${n} B` : n < 1024 ** 2 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1024 ** 2).toFixed(1)} MB`);
