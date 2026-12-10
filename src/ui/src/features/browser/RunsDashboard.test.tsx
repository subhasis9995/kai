import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { RunsDashboard } from './RunsDashboard';
import type { BrowserRun } from '@/api/browserHooks';
import { mockFetch, renderWithClient } from '@/test/utils';

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, to }: { children: React.ReactNode; to: string }) => <a href={to}>{children}</a>,
}));

afterEach(() => vi.unstubAllGlobals());

const run = (over: Partial<BrowserRun>): BrowserRun => ({
  id: 'r1', goal: 'find the price', status: 'running', final: '', session_id: 's1', review_id: null, reason: '', steps: 2,
  escalated: 0, tainted: 0, history: [], created: '2026-10-06T10:00:00Z', updated: '2026-10-06T10:00:05Z',
  trace: [{ step: 2, tool: 'browser_click', status: 'ok', code: null, args: {}, target: { role: 'link', name: 'Price' } }], ...over,
});

const sessions = (takeover: string[] = []) => ({
  sessions: [
    { id: 's1', url: 'https://shop.example.com/item', title: 'Item', status: 'active', attached: false },
    { id: 's2', url: 'https://news.example.org/', title: 'News', status: 'active', attached: false },
  ],
  saved: [],
  takeover,
});

function setup(runs: BrowserRun[], takeover: string[] = []) {
  return mockFetch({
    'GET /api/browser/runs': () => ({ runs }),
    'GET /api/browser/sessions': () => sessions(takeover),
    'POST /api/browser/runs/r1/pause': () => run({ status: 'running' }),
    'POST /api/browser/runs/r1/cancel': () => run({ status: 'cancelled' }),
    'POST /api/browser/runs/r2/resume': () => run({ id: 'r2', status: 'running' }),
    'POST /api/browser/sessions/s1/takeover': () => ({ takeover: ['s1'] }),
  });
}

describe('RunsDashboard', () => {
  it('lists every live run with its site, current step and status, and hides finished ones', async () => {
    setup([run({}), run({ id: 'r2', goal: 'read the news', session_id: 's2', status: 'paused' }), run({ id: 'r3', goal: 'old', status: 'done' })]);
    renderWithClient(<RunsDashboard />);
    const row1 = await screen.findByTestId('live-run-r1');
    expect(within(row1).getByText('shop.example.com')).toBeInTheDocument();
    expect(within(row1).getByText(/step 2/i)).toBeInTheDocument();
    expect(within(row1).getByText(/click link "Price"/i)).toBeInTheDocument();
    expect(within(row1).getByText('running')).toBeInTheDocument();
    expect(within(screen.getByTestId('live-run-r2')).getByText('news.example.org')).toBeInTheDocument();
    expect(screen.queryByTestId('live-run-r3')).toBeNull();
  });

  it('does not crash when the runs list omits history (GET /api/browser/runs sends no history)', async () => {
    const bare: Record<string, unknown> = { ...run({}) };
    delete bare.history;
    delete bare.trace;
    mockFetch({
      'GET /api/browser/runs': () => ({ runs: [bare] }),
      'GET /api/browser/runs/r1': () => run({}),
      'GET /api/browser/sessions': () => sessions(),
    });
    renderWithClient(<RunsDashboard />);
    expect(await screen.findByText('find the price')).toBeTruthy();
    expect(await screen.findByText(/browser_click|click link "Price"/)).toBeTruthy();   // the step comes from the single run
  });

  it('pauses and cancels one run without touching the others', async () => {
    const calls = setup([run({}), run({ id: 'r2', session_id: 's2', status: 'paused' })]);
    renderWithClient(<RunsDashboard />);
    const row = await screen.findByTestId('live-run-r1');
    fireEvent.click(within(row).getByRole('button', { name: /pause/i }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/runs/r1/pause'))).toBe(true));
    fireEvent.click(within(row).getByRole('button', { name: /cancel/i }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/runs/r1/cancel'))).toBe(true));
    expect(calls.some((c) => c.url.includes('/runs/r2/') && c.method === 'POST')).toBe(false);
  });

  it('a paused run offers Resume instead of Pause', async () => {
    const calls = setup([run({ id: 'r2', session_id: 's2', status: 'paused' })]);
    renderWithClient(<RunsDashboard />);
    const row = await screen.findByTestId('live-run-r2');
    expect(within(row).queryByRole('button', { name: /^pause/i })).toBeNull();
    fireEvent.click(within(row).getByRole('button', { name: /resume/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/runs/r2/resume'))).toBe(true));
  });

  it('Take control targets the run\'s own session; Release shows while the session is held', async () => {
    const calls = setup([run({})]);
    renderWithClient(<RunsDashboard />);
    const row = await screen.findByTestId('live-run-r1');
    fireEvent.click(within(row).getByRole('button', { name: /take control/i }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith('/sessions/s1/takeover'))?.body).toEqual({ active: true }));
  });

  it('shows Release control for a session the user holds', async () => {
    const calls = setup([run({})], ['s1']);
    renderWithClient(<RunsDashboard />);
    const row = await screen.findByTestId('live-run-r1');
    fireEvent.click(within(row).getByRole('button', { name: /release control/i }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith('/sessions/s1/takeover'))?.body).toEqual({ active: false }));
  });

  it('renders nothing when no run is live', async () => {
    setup([run({ status: 'done' })]);
    const { container } = renderWithClient(<RunsDashboard />);
    await waitFor(() => expect(container.querySelector('[data-testid^="live-run-"]')).toBeNull());
    expect(screen.queryByText(/live runs/i)).toBeNull();
  });
});
