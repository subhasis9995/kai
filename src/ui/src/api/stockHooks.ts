import { useQuery } from '@tanstack/react-query';
import { get } from './client';
import type { WorkStep } from './schema';

/** A finished stock review as the server stores it (kai.stockreview.research.build_report). Every field the card reads is optional-safe. */
export type Cls = 'good' | 'warn' | 'bad' | 'neu';
export interface YoyCell { period: string; value: number | null; pct: number | null; cls: Cls; word: string; note: string }
export interface YoyRow { label: string; unit: '%' | 'pt'; rule: string; cells: YoyCell[]; total: { pct: number | null; per_year: number | null; cls: Cls; word: string } }
export interface HealthItem { key: string; label: string; word: 'Strong' | 'OK' | 'Weak'; cls: Cls; text: string }
export interface FreshRow { item: string; value: string; as_of: string; source: string; cls: Cls; tag: string }
export interface Sect { simple?: string; bullets?: string[]; view?: string; flag?: 'red' | 'amber' | 'green' }
export interface StockReport {
  query: string;
  symbol: string;
  name: string;
  kind: 'bank' | 'company';
  as_of: string;
  written_by: string | null;
  price: { last: number; as_of?: string; low_52w: number; high_52w: number; high_2y: number } | null;
  ratios: Record<string, string>;
  freshness: FreshRow[];
  health: HealthItem[];
  yoy: { kind: string; periods: string[]; rows: YoyRow[] };
  peers: { name: string; pe: number | null; mcap: number | null; roce: number | null }[];
  peer_pe_median: number | null;
  narrative: {
    snapshot?: Sect; business?: Sect; management?: Sect;
    timeline?: { date: string; event: string; effect: 'up' | 'down' | 'neutral'; url: string }[];
    outside?: { event: string; impact: string; direction: 'good' | 'bad' | 'mixed'; size: string }[];
    risks?: { text: string; watch: string }[]; catalysts?: { text: string; watch: string }[];
    fundamentals_view?: string; balance_view?: string; valuation_view?: string; outside_view?: string; one_line_view?: string; change_my_mind?: string;
    next_events?: string[];
  } | null;
  scores: Record<'quality' | 'growth' | 'balance' | 'valuation' | 'management' | 'outside', number> | null;
  verdict: { verdict: 'BUY' | 'HOLD' | 'SELL'; score: number; notes: string[]; provisional?: boolean } | null;
  exit: { stop_loss: number; buy_below: number; book_profit_low: number; book_profit_high: number } | null;
  gaps: string[];
  sources: { title: string; url: string; date: string; source: string }[];
  disclaimer: string;
}

export interface StockReview {
  id: string;
  query: string;
  symbol: string | null;
  name: string | null;
  status: 'queued' | 'running' | 'done' | 'failed' | 'cancelled' | 'interrupted';
  step: string | null;
  error: string | null;
  session: string | null;
  created_at: string;
  finished_at: string | null;
  steps: WorkStep[];
  report?: StockReport | null;
}

export const isStockActive = (s: StockReview['status']) => s === 'queued' || s === 'running';

/** The review row (progress while running, the full report when done). Polls every 2 s only while it is running. */
export const useStockReview = (id: string) =>
  useQuery({
    queryKey: ['stock-review', id],
    queryFn: ({ signal }) => get<StockReview>(`/api/stocks/reviews/${id}`, signal),
    refetchInterval: (q) => (q.state.data && !isStockActive(q.state.data.status) ? false : 2000),
  });
