import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { del, get, post, put } from './client';

export interface Doc {
  id: string;
  name: string;
  mime: string;
  size: number;
  source: string;
  source_ref: string;
  pages: number | null;
  created: string;
  duplicate?: boolean;
  snippet?: string;
}
export interface PdfField {
  name: string;
  type: 'text' | 'checkbox' | 'radio' | 'dropdown' | 'list' | 'signature' | 'button' | 'unknown';
  value: string | null;
  required: boolean;
  readonly: boolean;
  fillable: boolean;
  options?: { value: string; label: string }[];
  page: number | null;
  rects: number[][];
}
export interface PdfInfo {
  pages: number;
  page_sizes: number[][];
  fields: PdfField[];
  text_preview: string;
  scanned: boolean;
}
export interface PdfJob {
  id: string;
  status: 'needs_input' | 'needs_ocr' | 'preview' | 'awaiting_review' | 'sent' | 'rejected' | 'failed';
  source_doc: string;
  filled_doc: string | null;
  thread_id: string;
  reply_to: string;
  subject: string;
  fields: PdfField[];
  review_id: string | null;
  error: string;
  created: string;
}

export const useDocs = (q: string) =>
  useQuery({ queryKey: ['docs', q], queryFn: ({ signal }) => get<{ documents: Doc[]; total_bytes: number }>(`/api/documents?q=${encodeURIComponent(q)}`, signal) });
export const useInspect = (id: string | null, enabled: boolean) =>
  useQuery({ queryKey: ['doc-inspect', id], queryFn: ({ signal }) => get<PdfInfo>(`/api/documents/${id}/inspect`, signal), enabled: !!id && enabled, retry: false });
export const pageUrl = (id: string, n: number, scale: number) => `/api/documents/${id}/page/${n}?scale=${scale}`;
export const fileUrl = (id: string, inline = false) => `/api/documents/${id}/file${inline ? '?inline=1' : ''}`;

function useRefresh() {
  const qc = useQueryClient();
  return () => {
    for (const k of ['docs', 'doc-inspect', 'pdf-jobs']) void qc.invalidateQueries({ queryKey: [k] });
  };
}
export function useUploadDoc() {
  const refresh = useRefresh();
  return useMutation({
    mutationFn: async (file: File) => {
      const fd = new FormData();
      fd.set('file', file);
      const res = await fetch('/api/documents/upload', { method: 'POST', body: fd, credentials: 'same-origin' });
      const data = (await res.json().catch(() => null)) as (Doc & { error?: { message: string; hint?: string } }) | null;
      if (!res.ok) throw new Error(data?.error?.message ?? `Upload failed (HTTP ${res.status})`);
      return data as Doc;
    },
    onSuccess: refresh,
  });
}
export function useDeleteDoc() {
  const refresh = useRefresh();
  return useMutation({ mutationFn: (id: string) => del(`/api/documents/${id}`), onSuccess: refresh });
}
export function useFillDoc() {
  const refresh = useRefresh();
  return useMutation({
    mutationFn: ({ id, values }: { id: string; values: Record<string, string | boolean> }) =>
      post<{ document: Doc; report: { filled: string[]; skipped: { name: string; reason: string }[] } }>(`/api/documents/${id}/fill`, { values }),
    onSuccess: refresh,
  });
}

export const usePdfJobs = () => useQuery({ queryKey: ['pdf-jobs'], queryFn: ({ signal }) => get<{ jobs: PdfJob[] }>('/api/pdfjobs', signal), refetchInterval: 5000 });
export function useStartJob() {
  const refresh = useRefresh();
  return useMutation({
    mutationFn: (b: { thread_id?: string; message_id?: string; attachment_id?: string; document_id?: string }) => post<PdfJob>('/api/pdfjobs', b),
    onSuccess: refresh,
  });
}
export function useJobValues() {
  const refresh = useRefresh();
  return useMutation({ mutationFn: ({ id, values }: { id: string; values: Record<string, string | boolean> }) => post<PdfJob>(`/api/pdfjobs/${id}/values`, { values }), onSuccess: refresh });
}
export function useJobReply() {
  const refresh = useRefresh();
  return useMutation({ mutationFn: ({ id, body, to }: { id: string; body: string; to?: string }) => post<PdfJob>(`/api/pdfjobs/${id}/reply`, { body, to: to ?? '' }), onSuccess: refresh });
}

/* ---------- finance ---------- */
export interface FinSummary {
  currency: string;
  other_currencies: Record<string, number>;
  count: number;
  income_cents: number;
  spending_cents: number;
  net_cents: number;
  period: { from: string; to: string };
  by_category: { category: string; cents: number; pct: number }[];
  by_month: { month: string; income: number; spending: number; net: number }[];
  top_merchants: { merchant: string; cents: number; n: number }[];
  recurring: { merchant: string; cents: number; count: number; last: string; yearly_cents: number }[];
  anomalies: { id: number; date: string; merchant: string; cents: number; category: string; typical_cents: number }[];
  budgets: { category: string; month: string; budget_cents: number; spent_cents: number; pct: number; over: boolean }[];
  uncategorised: number;
}
export interface Txn {
  id: number;
  date: string;
  description: string;
  merchant: string;
  cents: number;
  currency: string;
  category: string;
}
export interface ImportReport {
  import_id: number;
  added: number;
  duplicates_skipped: number;
  error_count: number;
  errors: { line: number; reason: string; raw: string }[];
  assumptions: string[];
}
export const useFinSummary = () => useQuery({ queryKey: ['fin-summary'], queryFn: ({ signal }) => get<FinSummary>('/api/finance/summary', signal), retry: false });
export const useTxns = (category: string, q: string) =>
  useQuery({
    queryKey: ['fin-txns', category, q],
    queryFn: ({ signal }) => get<{ transactions: Txn[] }>(`/api/finance/transactions?limit=100&category=${encodeURIComponent(category)}&q=${encodeURIComponent(q)}`, signal),
  });
function useFinRefresh() {
  const qc = useQueryClient();
  return () => {
    for (const k of ['fin-summary', 'fin-txns', 'docs']) void qc.invalidateQueries({ queryKey: [k] });
  };
}
export function useImportCsv() {
  const refresh = useFinRefresh();
  return useMutation({
    mutationFn: async (file: File) => {
      const fd = new FormData();
      fd.set('file', file);
      const up = await fetch('/api/documents/upload', { method: 'POST', body: fd, credentials: 'same-origin' });
      const doc = (await up.json().catch(() => null)) as (Doc & { error?: { message: string } }) | null;
      if (!up.ok || !doc) throw new Error(doc?.error?.message ?? `Upload failed (HTTP ${up.status})`);
      return post<ImportReport>('/api/finance/import', { document_id: doc.id });
    },
    onSuccess: refresh,
  });
}
export function useSetCategory() {
  const refresh = useFinRefresh();
  return useMutation({ mutationFn: ({ id, category, remember }: { id: number; category: string; remember: boolean }) => put(`/api/finance/transactions/${id}/category`, { category, remember }), onSuccess: refresh });
}
export function useSetBudget() {
  const refresh = useFinRefresh();
  return useMutation({ mutationFn: (b: { category: string; monthly_cents: number }) => put('/api/finance/budgets', b), onSuccess: refresh });
}
export const money = (cents: number, cur = 'INR') =>
  new Intl.NumberFormat(undefined, { style: 'currency', currency: cur || 'INR', maximumFractionDigits: 2 }).format(cents / 100);
export const CATEGORIES = ['Income', 'Rent', 'Groceries', 'Dining', 'Transport', 'Utilities', 'Subscriptions', 'Health', 'Shopping', 'Travel', 'Entertainment', 'Education', 'Insurance', 'Cash', 'Fees', 'Transfers'];
