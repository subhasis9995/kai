import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, get, put } from './client';

/** A file attached to one chat: parsed on this PC, split into chunks and embedded locally, kept only for this chat. */
export interface Attachment {
  id: string;
  name: string;
  size: number;
  pages: number | null;
  chunks: number;
  created: string;
  duplicate?: boolean;
}

export const ATTACH_ACCEPT = '.pdf,.docx,.xlsx,.pptx,.html,.htm,.csv,.txt,.md,.json,.log,.py,.js,.ts,.tsx,.yaml,.yml,.toml,.xml,.sql';
export const MAX_ATTACH_BYTES = 10 * 1024 * 1024;

export const useAttachments = (sid: string | null) =>
  useQuery({
    queryKey: ['attachments', sid],
    queryFn: () => get<{ attachments: Attachment[] }>(`/api/chat/sessions/${sid}/attachments`),
    enabled: !!sid,
    select: (d) => d.attachments,
    // The route is absent when attachments are disabled: treat that as "no files" instead of an error state.
    retry: false,
  });

export function useUploadAttachment() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ sid, file }: { sid: string; file: File }) => {
      const fd = new FormData();
      fd.append('file', file, file.name);
      return api<Attachment>(`/api/chat/sessions/${sid}/attachments`, { method: 'POST', body: fd });
    },
    onSuccess: (_a, v) => void qc.invalidateQueries({ queryKey: ['attachments', v.sid] }),
  });
}

export function useRemoveAttachment() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ sid, id }: { sid: string; id: string }) => api<void>(`/api/chat/sessions/${sid}/attachments/${id}`, { method: 'DELETE' }),
    onSuccess: (_r, v) => void qc.invalidateQueries({ queryKey: ['attachments', v.sid] }),
  });
}

export const prettySize = (n: number) => (n < 1024 ? `${n} B` : n < 1024 * 1024 ? `${Math.round(n / 1024)} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`);

/** Client-side pre-check so an obviously bad file never leaves the browser. The server re-checks everything. */
export function checkFile(f: File): string | null {
  if (f.size > MAX_ATTACH_BYTES) return `${f.name} is over 10 MB`;
  if (f.size === 0) return `${f.name} is empty`;
  const ext = f.name.includes('.') ? `.${f.name.split('.').pop()!.toLowerCase()}` : '';
  if (!ATTACH_ACCEPT.split(',').includes(ext)) return `${f.name}: this file type is not supported`;
  return null;
}

export interface FileSettings {
  docling_installed: boolean;
  docling_enabled: boolean;
  rapidocr_installed: boolean;
}
export const useFileSettings = () => useQuery({ queryKey: ['file-settings'], queryFn: () => get<FileSettings>('/api/chat/attachments/settings'), retry: false });
export function useSetFileSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (docling_enabled: boolean) => put<FileSettings>('/api/chat/attachments/settings', { docling_enabled }),
    onSuccess: (d) => qc.setQueryData(['file-settings'], d),
  });
}
