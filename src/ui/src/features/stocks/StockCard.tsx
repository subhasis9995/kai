import { ArrowDown, ArrowUp, Check, Copy, ExternalLink, Minus, ShieldAlert } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api, errorMessage } from '@/api/client';
import { isStockActive, useStockReview, type Cls, type StockReport, type YoyRow } from '@/api/stockHooks';
import { useCancelWork } from '@/api/workHooks';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Collapsible } from '@/components/ui/collapsible';
import { cn } from '@/lib/cn';
import { useJobTokens } from '@/components/TokenBadge';
import { ProgressView } from '@/features/work/WorkCard';

/** Stage names exactly as `StockResearch.run` reports them, and where each puts the bar (mirrors `STEP_PROGRESS` in service.py). */
export const STOCK_PLAN = ['Finding the company', 'Reading the financials and prices', 'Reading the news', 'Writing the review'];
const STEP_PROGRESS: Record<string, number> = { 'Waiting to start': 0.02, Starting: 0.05, 'Finding the company': 0.1, 'Reading the financials and prices': 0.3, 'Reading the news': 0.55, 'Writing the review': 0.75, Done: 1 };

const CELL: Record<Cls, string> = { good: 'bg-ok/15 text-ok', warn: 'bg-warn/15 text-warn', bad: 'bg-bad/15 text-bad', neu: 'bg-fg/[0.06] text-muted' };
const PILL: Record<string, Tone> = { Strong: 'ok', OK: 'warn', Weak: 'bad', good: 'ok', warn: 'warn', bad: 'bad', neu: 'neutral' };
const VERDICT = {
  BUY: { box: 'border-ok/40 bg-ok/10', text: 'text-ok', ring: 'stroke-ok', line: 'Buying looks reasonable now. Buy in parts.' },
  HOLD: { box: 'border-warn/40 bg-warn/10', text: 'text-warn', ring: 'stroke-warn', line: 'Wait if you do not own it. Keep it if you do.' },
  SELL: { box: 'border-bad/40 bg-bad/10', text: 'text-bad', ring: 'stroke-bad', line: 'Do not buy. If you own it, plan to sell.' },
} as const;
const DIMS: [keyof NonNullable<StockReport['scores']>, string][] = [['quality', 'Business quality'], ['growth', 'Growth'], ['balance', 'Balance sheet'], ['valuation', 'Valuation'], ['management', 'Management'], ['outside', 'World events']];

export const rs = (n: number | null | undefined, nd = 0) => (n == null ? 'n/a' : `Rs ${n.toLocaleString('en-IN', { maximumFractionDigits: nd, minimumFractionDigits: nd })}`);
const cellValue = (v: number | null, label: string) => {
  if (v == null) return '';
  if (/per share/i.test(label)) return `Rs ${v.toFixed(2)}`;
  if (/margin|as % of revenue/i.test(label)) return `${v.toFixed(1)}%`;
  return Math.abs(v) >= 100000 ? `Rs ${(v / 100000).toFixed(2)} lakh cr` : `Rs ${Math.round(v).toLocaleString('en-IN')} cr`;
};
const arrow = (p: number | null, unit: string) => (p == null ? 'n/a' : `${p >= 0 ? '▲' : '▼'} ${Math.abs(p).toFixed(1)}${unit === 'pt' ? ' pt' : '%'}`);

function Section({ title, tone, children, className }: { title: string; tone?: Tone; children: ReactNode; className?: string }) {
  return (
    <section className={cn('rounded-xl border border-line bg-panel p-3 shadow-xs', className)}>
      <h4 className="mb-2 flex items-center gap-2 text-[13px] font-semibold tracking-tight">
        {title}
        {tone && <Badge tone={tone}>{tone === 'ok' ? 'Good' : tone === 'bad' ? 'Careful' : 'Mixed'}</Badge>}
      </h4>
      {children}
    </section>
  );
}

const View = ({ text }: { text?: string }) => (text ? <p className="mt-2 rounded-lg bg-accent/10 px-2.5 py-2 text-sm"><b className="text-accent">Our view: </b>{text}</p> : null);

function ScoreRing({ score, verdict }: { score: number; verdict: keyof typeof VERDICT }) {
  const r = 26;
  const c = 2 * Math.PI * r;
  return (
    <svg width="72" height="72" viewBox="0 0 72 72" role="img" aria-label={`score ${score} out of 10`}>
      <circle cx="36" cy="36" r={r} className="fill-none stroke-fg/10" strokeWidth="7" />
      <circle cx="36" cy="36" r={r} className={cn('fill-none', VERDICT[verdict].ring)} strokeWidth="7" strokeLinecap="round" strokeDasharray={`${(score / 10) * c} ${c}`} transform="rotate(-90 36 36)" />
      <text x="36" y="41" textAnchor="middle" className="fill-fg text-[16px] font-bold">{score}</text>
    </svg>
  );
}

export function PriceLadder({ price, exit }: { price: NonNullable<StockReport['price']>; exit: NonNullable<StockReport['exit']> }) {
  const lo = Math.min(exit.stop_loss, price.last) * 0.96;
  const hi = Math.max(exit.book_profit_high, price.last) * 1.04;
  const pos = (v: number) => Math.min(100, Math.max(0, ((v - lo) / (hi - lo)) * 100));
  // two label rows so neighbouring levels (stop-loss and buy-below sit close together) never print on top of each other
  const marks: { v: number; label: string; tone: string; row: number }[] = [
    { v: exit.stop_loss, label: 'Stop-loss', tone: 'text-bad', row: 0 }, { v: exit.buy_below, label: 'Buy below', tone: 'text-ok', row: 1 },
    { v: exit.book_profit_low, label: 'Book profit from', tone: 'text-ok', row: 0 }, { v: exit.book_profit_high, label: 'to', tone: 'text-ok', row: 1 },
  ];
  return (
    <div className="px-2 pb-16 pt-7" data-testid="price-ladder">
      <div className="relative h-3 rounded-full bg-fg/10">
        <div className="absolute inset-y-0 left-0 rounded-l-full bg-bad/40" style={{ width: `${pos(exit.stop_loss)}%` }} />
        <div className="absolute inset-y-0 bg-warn/40" style={{ left: `${pos(exit.stop_loss)}%`, width: `${Math.max(0, pos(exit.buy_below) - pos(exit.stop_loss))}%` }} />
        <div className="absolute inset-y-0 bg-ok/50" style={{ left: `${pos(exit.book_profit_low)}%`, width: `${Math.max(0, pos(exit.book_profit_high) - pos(exit.book_profit_low))}%` }} />
        <div className="absolute -top-6 -translate-x-1/2 text-center" style={{ left: `${pos(price.last)}%` }} data-testid="ladder-now">
          <div className="whitespace-nowrap rounded-md bg-accent px-1.5 py-0.5 text-xs font-bold text-accent-fg">Now {rs(price.last)}</div>
          <div className="mx-auto h-2 w-0.5 bg-accent" />
        </div>
        {marks.map((m) => (
          <div key={m.label + m.v} className="absolute -translate-x-1/2 text-center" style={{ left: `${pos(m.v)}%`, top: '0.875rem' }}>
            <div className={cn('mx-auto w-px bg-fg/40', m.row === 0 ? 'h-1.5' : 'h-7')} />
            <div className={cn('whitespace-nowrap text-xs font-medium leading-tight', m.tone)}>{m.label}<br />{rs(m.v)}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

function YoyTable({ yoy }: { yoy: StockReport['yoy'] }) {
  if (!yoy.rows.length) return <p className="text-sm text-muted">Year-wise figures were not available.</p>;
  return (
    <div className="overflow-x-auto rounded-lg border border-line" data-testid="yoy-table">
      <table className="w-full min-w-[640px] border-collapse text-xs">
        <thead>
          <tr className="text-left text-xs uppercase tracking-wide text-muted">
            <th className="px-2 py-1.5">Row</th>
            {yoy.periods.map((p) => <th key={p} className="px-1.5 py-1.5 text-right">{p.replace(/^Mar 20(\d\d)$/, 'FY$1')}</th>)}
            <th className="px-2 py-1.5 text-right">All years</th>
          </tr>
        </thead>
        <tbody>
          {yoy.rows.map((r: YoyRow) => (
            <tr key={r.label} className="border-t border-line/60">
              <td className="px-2 py-1.5 font-medium">{r.label}</td>
              {r.cells.map((c) => (
                <td key={c.period} className={cn('px-1.5 py-1 text-right align-top', CELL[c.cls])} title={c.note || c.word}>
                  <div className="font-mono font-semibold tabular-nums">{arrow(c.pct, r.unit)}</div>
                  <div className="text-xs opacity-80">{cellValue(c.value, r.label)}</div>
                </td>
              ))}
              <td className={cn('px-1.5 py-1 text-right align-top', CELL[r.total.cls])}>
                <div className="font-mono font-semibold tabular-nums">{arrow(r.total.pct, r.unit)}</div>
                <div className="text-xs opacity-80">{r.total.per_year != null ? `~${r.total.per_year}% a year` : ''}</div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function summaryText(r: StockReport): string {
  const v = r.verdict;
  const ex = r.exit;
  return [`${r.name} (${r.symbol}) as of ${r.as_of}`, v ? `Verdict: ${v.verdict} (${v.score}/10)${v.provisional ? ', provisional' : ''}` : 'No verdict', r.narrative?.one_line_view ?? '',
    ex ? `Stop-loss about ${rs(ex.stop_loss)}; book profit ${rs(ex.book_profit_low)} to ${rs(ex.book_profit_high)}` : '', 'Research aid, not investment advice.'].filter(Boolean).join('\n');
}

export function StockReportView({ r, id }: { r: StockReport; id: string }) {
  const [copied, setCopied] = useState(false);
  const v = r.verdict;
  const n = r.narrative ?? {};
  const vs = v ? VERDICT[v.verdict] : null;
  const freshWorst: Tone = r.freshness.some((f) => f.cls === 'bad') ? 'bad' : r.freshness.some((f) => f.cls === 'warn') ? 'warn' : 'ok';
  const copy = () => {
    void navigator.clipboard?.writeText(summaryText(r)).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); }, () => undefined);
  };
  return (
    <div className="mt-1 w-full max-w-3xl space-y-3" data-testid={`stock-card-${id}`}>
      <div className={cn('flex items-center gap-3 rounded-xl border p-3', vs ? vs.box : 'border-line bg-panel')}>
        {v && <ScoreRing score={v.score} verdict={v.verdict} />}
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-baseline gap-x-2">
            <span className="text-lg font-bold leading-tight">{r.name}</span>
            <span className="text-xs text-muted">{r.symbol} · {r.kind === 'bank' ? 'bank' : 'company'}</span>
          </div>
          <div className="mt-0.5 flex flex-wrap items-center gap-2">
            {v ? <span className={cn('rounded-md px-2 py-0.5 text-sm font-extrabold tracking-wide', vs?.text, 'bg-panel/70')} data-testid="verdict">{v.verdict}</span> : <Badge>No verdict</Badge>}
            {v?.provisional && <Badge tone="warn">provisional</Badge>}
            {r.price && <span className="font-mono text-sm tabular-nums">{rs(r.price.last, 2)}</span>}
            <span className="text-xs text-muted">as of {r.as_of}</span>
          </div>
          {vs && <p className="mt-1 text-xs text-muted">{vs.line}</p>}
        </div>
      </div>
      {n.one_line_view && <p className="rounded-xl border border-accent/30 bg-accent/10 px-3 py-2 text-sm font-medium">{n.one_line_view}</p>}

      <div className="flex flex-wrap gap-1.5" aria-label="Data freshness">
        {r.freshness.map((f) => (
          <span key={f.item} title={`${f.value} · ${f.as_of} · ${f.source}`} className={cn('inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs', CELL[f.cls])}>
            <span className="h-1.5 w-1.5 rounded-full bg-current" />{f.item}: {f.tag}
          </span>
        ))}
        <Badge tone={freshWorst}>{freshWorst === 'ok' ? 'All fresh' : freshWorst === 'warn' ? 'Some gaps' : 'Stale inputs'}</Badge>
      </div>

      <Section title="Quick health check">
        <div className="grid gap-2 sm:grid-cols-2" data-testid="health-grid">
          {r.health.map((h) => (
            <div key={h.key} className={cn('rounded-lg border p-2', h.cls === 'good' ? 'border-ok/25' : h.cls === 'bad' ? 'border-bad/25' : 'border-warn/25')}>
              <div className="flex items-center justify-between gap-2 text-sm font-medium">{h.label}<Badge tone={PILL[h.word]}>{h.word}</Badge></div>
              <p className="mt-0.5 text-xs text-muted">{h.text}</p>
            </div>
          ))}
        </div>
        {n.snapshot?.bullets?.length ? <ul className="mt-2 list-disc space-y-0.5 pl-5 text-sm">{n.snapshot.bullets.map((b) => <li key={b}>{b}</li>)}</ul> : null}
      </Section>

      <Section title="Year by year: change from the year before">
        <YoyTable yoy={r.yoy} />
        <p className="mt-1 text-xs text-muted">Green is good, amber so-so, red poor, grey not comparable (merger year). Costs and debt are judged against sales and profit growth.</p>
        <View text={n.fundamentals_view} />
      </Section>

      {r.exit && r.price && (
        <Section title="Your exit plan">
          <PriceLadder price={r.price} exit={r.exit} />
          <ul className="space-y-0.5 text-sm">
            <li><b className="text-bad">Stop-loss:</b> about {rs(r.exit.stop_loss)} on a closing basis (rough level below the 52-week low).</li>
            <li><b className="text-ok">Book profit:</b> trim between {rs(r.exit.book_profit_low)} and {rs(r.exit.book_profit_high)}.</li>
            <li><b>Leave regardless of price if:</b> regulators act against it, debt jumps, heavy promoter pledge or selling, or two weak results in a row.</li>
          </ul>
        </Section>
      )}

      {r.scores && (
        <Section title="Scorecard">
          <div className="space-y-1.5" data-testid="scorecard">
            {DIMS.map(([k, label]) => {
              const sc = r.scores?.[k] ?? 0;
              return (
                <div key={k} className="flex items-center gap-2 text-xs">
                  <span className="w-28 shrink-0 text-muted">{label}</span>
                  <div className="h-2 flex-1 overflow-hidden rounded-full bg-fg/10"><div className={cn('h-full rounded-full', sc >= 7 ? 'bg-ok' : sc >= 4 ? 'bg-warn' : 'bg-bad')} style={{ width: `${sc * 10}%` }} /></div>
                  <span className="w-9 text-right font-mono tabular-nums">{sc.toFixed(1)}</span>
                </div>
              );
            })}
          </div>
          {v?.notes.length ? <ul className="mt-2 list-disc pl-5 text-xs text-muted">{v.notes.map((x) => <li key={x}>{x}</li>)}</ul> : null}
          <View text={n.change_my_mind ? `What would change our mind: ${n.change_my_mind}` : undefined} />
        </Section>
      )}

      {n.timeline?.length ? (
        <Section title="Last 2 years: ups and downs">
          <ol className="relative ml-2 space-y-1.5 border-l-2 border-line pl-4">
            {n.timeline.map((t, i) => (
              <li key={`${t.date}-${i}`} className="relative text-sm">
                <span className={cn('absolute -left-[22px] top-1 grid h-3.5 w-3.5 place-items-center rounded-full text-white', t.effect === 'up' ? 'bg-ok' : t.effect === 'down' ? 'bg-bad' : 'bg-muted')}>
                  {t.effect === 'up' ? <ArrowUp size={9} /> : t.effect === 'down' ? <ArrowDown size={9} /> : <Minus size={9} />}
                </span>
                <b className="font-mono text-xs tabular-nums">{t.date}</b> {/^https?:\/\//.test(t.url) ? <a href={t.url} target="_blank" rel="noopener noreferrer" className="underline decoration-dotted">{t.event}</a> : t.event}
              </li>
            ))}
          </ol>
        </Section>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2">
        {n.management && (
          <Section title="Management and governance" tone={n.management.flag === 'green' ? 'ok' : n.management.flag === 'red' ? 'bad' : 'warn'}>
            {n.management.simple && <p className="text-sm font-medium">{n.management.simple}</p>}
            {n.management.bullets?.length ? <ul className="mt-1 list-disc space-y-0.5 pl-5 text-sm">{n.management.bullets.map((b) => <li key={b}>{b}</li>)}</ul> : null}
            <View text={n.management.view} />
          </Section>
        )}
        {n.outside?.length ? (
          <Section title="Outside forces">
            <ul className="space-y-1.5 text-sm">
              {n.outside.map((o) => (
                <li key={o.event} className="rounded-lg border border-line p-2">
                  <div className="flex items-center gap-2"><Badge tone={o.direction === 'good' ? 'ok' : o.direction === 'bad' ? 'bad' : 'warn'}>{o.direction === 'good' ? 'Good' : o.direction === 'bad' ? 'Bad' : 'Mixed'}</Badge><span className="text-xs text-muted">{o.size} impact</span></div>
                  <div className="mt-0.5 font-medium">{o.event}</div>
                  <div className="text-xs text-muted">{o.impact}</div>
                </li>
              ))}
            </ul>
            <View text={n.outside_view} />
          </Section>
        ) : null}
      </div>

      {(n.risks?.length || n.catalysts?.length) ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <Section title="Risks" className="border-bad/30"><ul className="list-disc space-y-1 pl-5 text-sm">{n.risks?.map((x) => <li key={x.text}>{x.text}{x.watch && <span className="block text-xs text-muted">Watch: {x.watch}</span>}</li>)}</ul></Section>
          <Section title="Catalysts" className="border-ok/30"><ul className="list-disc space-y-1 pl-5 text-sm">{n.catalysts?.map((x) => <li key={x.text}>{x.text}{x.watch && <span className="block text-xs text-muted">Watch: {x.watch}</span>}</li>)}</ul></Section>
        </div>
      ) : null}

      {(n.business?.bullets?.length || n.valuation_view || n.balance_view) && (
        <Collapsible variant="subtle" className="text-sm" title={<span className="font-medium">Business, balance sheet and valuation</span>}>
          <div className="space-y-2">
            {n.business?.simple && <p className="font-medium">{n.business.simple}</p>}
            {n.business?.bullets?.length ? <ul className="list-disc space-y-0.5 pl-5">{n.business.bullets.map((b) => <li key={b}>{b}</li>)}</ul> : null}
            <View text={n.balance_view} />
            {r.peers.length > 0 && r.peer_pe_median != null && <p className="text-xs text-muted">Typical peer P/E {r.peer_pe_median.toFixed(1)}: {r.peers.map((p) => `${p.name} ${p.pe ?? 'n/a'}`).join(', ')}</p>}
            <View text={n.valuation_view} />
          </div>
        </Collapsible>
      )}

      {(r.gaps.length > 0 || r.sources.length > 0) && (
        <Collapsible variant="subtle" className="text-sm" icon={<ShieldAlert size={13} className="text-warn" />} title={<span className="font-medium">Not found, and sources ({r.gaps.length} gaps, {r.sources.length} sources)</span>}>
          <ul className="list-disc space-y-0.5 pl-5 text-xs text-muted">{r.gaps.map((g) => <li key={g}>{g}</li>)}</ul>
          <ul className="mt-2 space-y-0.5 text-xs">{r.sources.map((s) => <li key={s.url}>{/^https?:\/\//.test(s.url) ? <a href={s.url} target="_blank" rel="noopener noreferrer" className="underline decoration-dotted">{s.title}</a> : s.title} <span className="text-muted">{s.source} {s.date}</span></li>)}</ul>
        </Collapsible>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <a href={`/api/stocks/reviews/${id}/report`} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-panel px-3 py-1.5 text-sm font-medium no-underline hover:border-accent"><ExternalLink size={14} /> Open full report</a>
        <Button size="sm" variant="ghost" onClick={copy}>{copied ? <Check size={14} /> : <Copy size={14} />} {copied ? 'Copied' : 'Copy summary'}</Button>
        <span className="text-xs text-muted">{r.disclaimer} Valid for prices about 1 day.</span>
      </div>
    </div>
  );
}

/** The chat card for a stock review: live progress while it runs, the colour-coded report when it is done. */
export function StockReviewCard({ id, view }: { id: string; view: 'progress' | 'report' }) {
  const q = useStockReview(id);
  const stockTokens = useJobTokens(id).data;
  const cancel = useCancelWork();
  const qc = useQueryClient();
  const retry = useMutation({
    mutationFn: (b: { query: string; session: string }) => api<{ id: string }>('/api/stocks/reviews', { method: 'POST', json: b }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['stock-review'] }),
  });
  const r = q.data;
  if (!r) return <div className="mt-1 text-xs text-muted">{q.isError ? errorMessage(q.error) : 'Loading the stock review…'}</div>;
  const active = isStockActive(r.status);
  const status = active ? (r.status === 'queued' ? 'queued' : 'running') : r.status === 'done' ? 'done' : r.status === 'cancelled' ? 'cancelled' : 'failed';
  const title = `Stock review: ${r.name ?? r.query}`;
  if (view === 'report' && r.status === 'done' && r.report) return <StockReportView r={r.report} id={r.id} />;
  if (view === 'progress' && r.status === 'done') {
    return <ProgressView testId={`stock-progress-${r.id}`} title={title} status="done" step="Finished. The review is below." started={r.steps[0]?.at ?? r.created_at} finished={r.finished_at} />;
  }
  const interrupted = r.status === 'interrupted';
  return (
    <div>
      <ProgressView
        tokens={stockTokens}
        testId={`stock-progress-${r.id}`}
        title={title}
        status={status}
        step={r.step ?? undefined}
        progress={r.step ? STEP_PROGRESS[r.step] : 0}
        started={r.steps[0]?.at ?? r.created_at}
        finished={r.finished_at}
        steps={r.steps}
        plan={STOCK_PLAN}
        hint="Usually about a minute. You can leave this page; I will post the result in this chat."
        error={interrupted ? 'The app restarted while this was running. Run it again.' : (r.error ?? (cancel.isError ? errorMessage(cancel.error) : null))}
        onCancel={() => cancel.mutate({ source: 'stocks', id: r.id })}
        cancelling={cancel.isPending}
      />
      {(r.status === 'failed' || interrupted) && r.session && (
        <Button size="sm" className="mt-2" disabled={retry.isPending} onClick={() => retry.mutate({ query: r.query, session: r.session ?? '' })}>Run it again</Button>
      )}
    </div>
  );
}
