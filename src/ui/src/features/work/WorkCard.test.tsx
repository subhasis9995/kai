import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WorkCard } from './WorkCard';
import { elapsedSeconds, formatSeconds } from '@/api/workHooks';
import { mockFetch, renderWithClient } from '@/test/utils';

afterEach(() => vi.unstubAllGlobals());

const row = (over: Record<string, unknown> = {}) => ({
  source: 'delegate', kind: 'delegate', id: 'j1', key: 'delegate:j1', title: 'Claude Code: audit the repo', status: 'running', step: 'plan', progress: 0.4,
  started: '2026-10-07T10:00:00+00:00', updated: '2026-10-07T10:00:30+00:00', finished: null, session: null, link: '/activity', cancel: true, steps: [], ...over,
});

describe('WorkCard (any long job)', () => {
  it('shows the title, state, step, a progress bar and cancels through the owning source', async () => {
    const calls = mockFetch({ 'GET /api/work/delegate/j1': () => row(), 'POST /api/work/delegate/j1/cancel': () => row({ status: 'cancelled', cancel: false }) });
    renderWithClient(<WorkCard source="delegate" id="j1" />);
    expect(await screen.findByText('Claude Code: audit the repo')).toBeInTheDocument();
    expect(screen.getByText('Running')).toBeInTheDocument();
    expect(screen.getByText('plan')).toBeInTheDocument();
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('40');
    fireEvent.click(screen.getByRole('button', { name: /cancel/i }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url === '/api/work/delegate/j1/cancel')).toBe(true));
  });

  it('a finished job has no Cancel and a job that left the recent window says where to look', async () => {
    mockFetch({ 'GET /api/work/delegate/j1': () => row({ status: 'done', cancel: false, finished: '2026-10-07T10:01:00+00:00' }) });
    const { unmount } = renderWithClient(<WorkCard source="delegate" id="j1" />);
    expect(await screen.findByText('Done')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /cancel/i })).toBeNull();
    unmount();
    vi.unstubAllGlobals();
    mockFetch({});
    renderWithClient(<WorkCard source="delegate" id="gone" />);
    expect(await screen.findByText(/finished a while ago/i)).toBeInTheDocument();
  });

  it('a job that needs the user is flagged', async () => {
    mockFetch({ 'GET /api/work/runs/r1': () => row({ source: 'runs', id: 'r1', status: 'waiting', step: 'approve the purchase' }) });
    renderWithClient(<WorkCard source="runs" id="r1" />);
    expect(await screen.findByText('Needs you')).toBeInTheDocument();
  });
});

describe('WorkCard for a planned chat turn (sub-questions)', () => {
  const plan = ['direct trains from Kolkata to Puri', 'which railway stations serve Kolkata', '↳ trains from Sealdah to Puri', '↳ trains from Howrah to Puri', 'one list of all trains to Puri'];
  const planned = (over: Record<string, unknown> = {}) =>
    row({
      source: 'runs', kind: 'chat', id: 'r2', key: 'runs:r2', title: 'train service from Kolkata to Puri', step: 'Step 4/5: trains from Howrah to Puri', progress: 0.6, plan,
      plan_status: { [plan[0]!]: 'done', [plan[1]!]: 'done', [plan[2]!]: 'empty', [plan[3]!]: 'running', [plan[4]!]: 'todo' },
      steps: [{ step: plan[0], at: '2026-10-07T10:00:20+00:00' }, { step: plan[1], at: '2026-10-07T10:00:12+00:00' }], ...over,
    });

  it('shows one row per sub-question with its own state, out-of-order finishes included, and cancels the whole run', async () => {
    const calls = mockFetch({ 'GET /api/work/runs/r2': () => planned(), 'POST /api/work/runs/r2/cancel': () => planned({ status: 'cancelled', cancel: false }) });
    renderWithClient(<WorkCard source="runs" id="r2" />);
    expect(await screen.findByText('direct trains from Kolkata to Puri')).toBeInTheDocument();
    const state = (label: string) => screen.getByText(label).closest('li')?.getAttribute('data-state');
    expect(state(plan[0]!)).toBe('done');
    expect(state(plan[2]!)).toBe('empty');
    expect(state(plan[3]!)).toBe('running');
    expect(state(plan[4]!)).toBe('todo');
    expect(screen.getByText('nothing found')).toBeInTheDocument();
    expect(screen.getByText('20s')).toBeInTheDocument();   // elapsed per finished step
    fireEvent.click(screen.getByRole('button', { name: /cancel/i }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url === '/api/work/runs/r2/cancel')).toBe(true));
  });

  it('a skipped step says it was not run', async () => {
    mockFetch({ 'GET /api/work/runs/r2': () => planned({ status: 'done', cancel: false, plan_status: { [plan[0]!]: 'done', [plan[1]!]: 'skipped' } }) });
    renderWithClient(<WorkCard source="runs" id="r2" />);
    expect(await screen.findByText('not run')).toBeInTheDocument();
  });

  it('an expanding step is a known, working state', async () => {
    mockFetch({ 'GET /api/work/runs/r2': () => planned({ plan_status: { [plan[0]!]: 'expanding', [plan[1]!]: 'todo' } }) });
    renderWithClient(<WorkCard source="runs" id="r2" />);
    expect(await screen.findByText('adding sub-steps')).toBeInTheDocument();
  });
});

describe('time helpers', () => {
  it('elapsed seconds and their text', () => {
    expect(elapsedSeconds('2026-10-07T10:00:00+00:00', '2026-10-07T10:01:12+00:00')).toBe(72);
    expect(elapsedSeconds(null)).toBeNull();
    expect(formatSeconds(72)).toBe('1m 12s');
    expect(formatSeconds(9)).toBe('9s');
    expect(formatSeconds(null)).toBe('');
  });
});
