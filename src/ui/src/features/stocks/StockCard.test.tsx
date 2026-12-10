import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StockReviewCard, summaryText } from './StockCard';
import type { StockReview } from '@/api/stockHooks';
import { Markdown } from '@/lib/markdown';
import { mockFetch, renderWithClient } from '@/test/utils';
import { render } from '@testing-library/react';
import done from './review.fixture.json';   // a real review of HDFC Bank saved from the running app

afterEach(() => vi.unstubAllGlobals());

const base = (over: Partial<StockReview> = {}): StockReview => ({
  id: 'r1', query: 'reliance', symbol: null, name: null, status: 'running', step: 'Reading the news', error: null, session: 's1',
  created_at: '2026-10-07T10:00:00+00:00', finished_at: null,
  steps: [{ step: 'Starting', at: '2026-10-07T10:00:00+00:00' }, { step: 'Finding the company', at: '2026-10-07T10:00:02+00:00' },
    { step: 'Reading the financials and prices', at: '2026-10-07T10:00:05+00:00' }, { step: 'Reading the news', at: '2026-10-07T10:00:21+00:00' }], ...over,
});

describe('StockReviewCard while the review runs', () => {
  it('shows every stage as a checklist with the current one marked, a progress bar, elapsed time and Cancel', async () => {
    const calls = mockFetch({ 'GET /api/stocks/reviews/r1': () => base(), 'POST /api/work/stocks/r1/cancel': () => ({}) });
    renderWithClient(<StockReviewCard id="r1" view="progress" />);
    expect(await screen.findByText('Stock review: reliance')).toBeInTheDocument();
    expect(screen.getByText('Running')).toBeInTheDocument();
    for (const s of ['Finding the company', 'Reading the financials and prices', 'Reading the news', 'Writing the review']) expect(screen.getByText(s)).toBeInTheDocument();
    const bar = screen.getByRole('progressbar');
    expect(Number(bar.getAttribute('aria-valuenow'))).toBe(55);                 // "Reading the news" puts the bar at 55%
    expect(screen.getByLabelText('elapsed time')).toBeInTheDocument();
    expect(screen.getByText(/usually about a minute/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /cancel/i }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url === '/api/work/stocks/r1/cancel')).toBe(true));
  });

  it('the start message turns into a short "finished" line once the review is done (the report is the next message)', async () => {
    mockFetch({ 'GET /api/stocks/reviews/r1': () => base({ status: 'done', step: 'Done', name: 'Reliance Industries Ltd', finished_at: '2026-10-07T10:00:49+00:00' }) });
    renderWithClient(<StockReviewCard id="r1" view="progress" />);
    expect(await screen.findByText(/the review is below/i)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /cancel/i })).toBeNull();
  });

  it('an interrupted review says why and offers Run it again, which starts a new review for the same stock', async () => {
    const calls = mockFetch({ 'GET /api/stocks/reviews/r1': () => base({ status: 'interrupted', step: 'Reading the news' }), 'POST /api/stocks/reviews': () => ({ id: 'r2' }) });
    renderWithClient(<StockReviewCard id="r1" view="progress" />);
    expect(await screen.findByText(/app restarted/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /run it again/i }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url === '/api/stocks/reviews' && (c.body as { query: string }).query === 'reliance')).toBe(true));
  });

  it('a failed review shows the plain error', async () => {
    mockFetch({ 'GET /api/stocks/reviews/r1': () => base({ status: 'failed', error: 'Could not load the financials.' }) });
    renderWithClient(<StockReviewCard id="r1" view="progress" />);
    expect(await screen.findByText('Could not load the financials.')).toBeInTheDocument();
    expect(screen.getByText('Failed')).toBeInTheDocument();
  });
});

describe('StockReviewCard with a finished review (real saved report)', () => {
  const report = (done as unknown as StockReview).report!;

  it('shows the verdict, score, price and the colour-coded sections', async () => {
    mockFetch({ 'GET /api/stocks/reviews/fae50c70163d': () => done });
    renderWithClient(<StockReviewCard id="fae50c70163d" view="report" />);
    expect(await screen.findByTestId('verdict')).toHaveTextContent(report.verdict!.verdict);
    expect(screen.getByRole('img', { name: `score ${report.verdict!.score} out of 10` })).toBeInTheDocument();
    expect(screen.getByText(report.name)).toBeInTheDocument();
    // health grid: one tile per indicator, each with a Strong / OK / Weak pill
    const grid = screen.getByTestId('health-grid');
    expect(within(grid).getAllByText(/^(Strong|OK|Weak)$/).length).toBe(report.health.length);
    // year table has heat cells coloured by meaning
    const table = screen.getByTestId('yoy-table');
    expect(table.querySelectorAll('td.bg-ok\\/15').length).toBeGreaterThan(0);
    expect(table.querySelectorAll('td.bg-bad\\/15').length).toBeGreaterThan(0);
    expect(table.textContent).toMatch(/▲/);
    expect(table.textContent).toMatch(/FY26/);
  });

  it('draws the price ladder with today between the stop-loss and the profit zone', async () => {
    mockFetch({ 'GET /api/stocks/reviews/fae50c70163d': () => done });
    renderWithClient(<StockReviewCard id="fae50c70163d" view="report" />);
    const ladder = await screen.findByTestId('price-ladder');
    expect(ladder.textContent).toMatch(/Stop-loss/);
    expect(ladder.textContent).toMatch(/Book profit from/);
    const left = (el: HTMLElement) => parseFloat(el.style.left);
    const now = within(ladder).getByTestId('ladder-now');
    expect(left(now)).toBeGreaterThan(0);
    expect(left(now)).toBeLessThan(100);
  });

  it('scores are bars coloured by level, links open the report page, and the summary can be copied', async () => {
    mockFetch({ 'GET /api/stocks/reviews/fae50c70163d': () => done });
    const write = vi.fn((_t: string) => Promise.resolve());
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: write } });
    renderWithClient(<StockReviewCard id="fae50c70163d" view="report" />);
    const score = await screen.findByTestId('scorecard');
    expect(score.querySelectorAll('div.bg-ok, div.bg-warn, div.bg-bad').length).toBe(6);
    const open = screen.getByRole('link', { name: /open full report/i });
    expect(open.getAttribute('href')).toBe('/api/stocks/reviews/fae50c70163d/report');
    fireEvent.click(screen.getByRole('button', { name: /copy summary/i }));
    await waitFor(() => expect(write).toHaveBeenCalled());
    expect(String(write.mock.calls[0]?.[0] ?? '')).toContain(`Verdict: ${report.verdict!.verdict}`);
  });

  it('summaryText has the name, verdict, exit levels and the disclaimer', () => {
    const t = summaryText(report);
    expect(t).toContain(report.name);
    expect(t).toMatch(/Stop-loss about Rs \d/);
    expect(t).toMatch(/not investment advice/i);
  });

  it('no verdict still renders the card (numbers, exit levels), clearly labelled', async () => {
    mockFetch({ 'GET /api/stocks/reviews/fae50c70163d': () => ({ ...(done as object), report: { ...report, verdict: null, scores: null, narrative: null } }) });
    renderWithClient(<StockReviewCard id="fae50c70163d" view="report" />);
    expect(await screen.findByText('No verdict')).toBeInTheDocument();
    expect(screen.getByTestId('yoy-table')).toBeInTheDocument();
  });
});

describe('Markdown links to our own report pages', () => {
  it('a same-origin /api link is clickable; a javascript: link is not', () => {
    render(<Markdown>{'[Open the full report](/api/stocks/reviews/abc/report) and [bad](javascript:alert(1))'}</Markdown>);
    const a = screen.getByRole('link', { name: 'Open the full report' });
    expect(a.getAttribute('href')).toBe('/api/stocks/reviews/abc/report');
    expect(a.getAttribute('target')).toBe('_blank');
    expect(screen.queryByRole('link', { name: 'bad' })).toBeNull();
  });
});

describe('a stopped review', () => {
  it('marks the stage it reached as stopped and earlier stages as done', async () => {
    mockFetch({ 'GET /api/stocks/reviews/r1': () => base({ status: 'cancelled', step: 'Cancelled', finished_at: '2026-10-07T10:00:30+00:00' }) });
    const { container } = renderWithClient(<StockReviewCard id="r1" view="progress" />);
    expect(await screen.findByText('Cancelled', { selector: 'span' })).toBeInTheDocument();
    const items = [...container.querySelectorAll('ol li')];
    expect(items.length).toBe(4);
    expect(items[0]?.querySelector('svg.text-ok')).not.toBeNull();            // finding the company: done
    expect(items[2]?.querySelector('svg.text-bad')).not.toBeNull();           // reading the news: where it stopped
    expect(items[3]?.querySelector('svg.text-ok, svg.text-bad, svg.animate-spin')).toBeNull();   // writing: never started
  });
});
