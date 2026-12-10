import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { formatElapsed, RunTheatre } from './RunTheatre';
import type { Run, RunTraceEntry } from '@/api/runsHooks';
import { mockFetch, renderWithClient } from '@/test/utils';

const run = (over: Partial<Run> = {}): Run => ({
  id: 'r1',
  kind: 'desktop',
  goal: 'Organize the downloads folder',
  status: 'running',
  final: '',
  session_id: null,
  review_id: null,
  reason: '',
  steps: 0,
  escalated: 0,
  tainted: 0,
  taint_sources: [],
  history: [],
  trace: [],
  created: '2026-09-29T10:00:00Z',
  updated: '2026-09-29T10:00:00Z',
  ...over,
});

function mockRun(r: Run) {
  return mockFetch({ 'GET /api/runs/r1': () => r });
}

afterEach(() => vi.unstubAllGlobals());

describe('formatElapsed', () => {
  it('formats seconds, minutes and hours', () => {
    expect(formatElapsed('2026-09-29T10:00:00Z', '2026-09-29T10:00:08Z')).toBe('8s');
    expect(formatElapsed('2026-09-29T10:00:00Z', '2026-09-29T10:01:05Z')).toBe('1m 5s');
    expect(formatElapsed('2026-09-29T10:00:00Z', '2026-09-29T11:04:00Z')).toBe('1h 4m');
  });
  it('returns empty string for an unparsable timestamp', () => {
    expect(formatElapsed('not-a-date', '2026-09-29T10:00:00Z')).toBe('');
  });
});

describe('RunTheatre', () => {
  it('renders each trace entry type in order, including an unrecognized fallback', async () => {
    const trace: RunTraceEntry[] = [
      { type: 'tool_call', tool: 'desktop_click', args: { x: 10, y: 20 } },
      { type: 'tool_result', tool: 'desktop_click', response: 'clicked' },
      { type: 'review', review_id: 'rev1', status: 'review', reason: 'write outside workspace' },
      { type: 'needs_user', reason: 'please solve the captcha' },
      { type: 'mystery_future_event', foo: 'bar' },
    ];
    mockRun(run({ status: 'awaiting_review', review_id: 'rev1', trace }));
    renderWithClient(<RunTheatre id="r1" />);

    expect(await screen.findByText('Called desktop_click')).toBeInTheDocument();
    expect(screen.getByText('Result from desktop_click')).toBeInTheDocument();
    expect(screen.getByText('Waiting for your approval')).toBeInTheDocument();
    expect(screen.getByText('write outside workspace')).toBeInTheDocument();
    expect(screen.getByText('Needs you')).toBeInTheDocument();
    expect(screen.getByText('please solve the captcha')).toBeInTheDocument();
    // unrecognized type still shows something rather than vanishing
    expect(screen.getByText(/mystery_future_event/)).toBeInTheDocument();

    // order preserved: tool_call block appears before the review block in the DOM
    const calledEl = screen.getByText('Called desktop_click');
    const reviewEl = screen.getByText('Waiting for your approval');
    expect(calledEl.compareDocumentPosition(reviewEl) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('renders the browser flat step shape (no `type` field) with a status badge', async () => {
    const trace: RunTraceEntry[] = [{ step: 1, tool: 'browser_click', status: 'ok', code: null, args: { ref: 'e3' }, target: { role: 'button', name: 'Submit' } }];
    mockRun(run({ kind: 'browser', trace }));
    renderWithClient(<RunTheatre id="r1" />);
    expect(await screen.findByText('browser_click')).toBeInTheDocument();
    expect(screen.getByText('ok')).toBeInTheDocument();
  });

  it('shows an escalation marker and the tier that answered when an escalated entry is present', async () => {
    const trace: RunTraceEntry[] = [{ type: 'tool_call', tool: 'x' }, { type: 'escalated', to: 'claude' }];
    mockRun(run({ trace }));
    renderWithClient(<RunTheatre id="r1" />);
    expect(await screen.findByText(/Escalated to claude/)).toBeInTheDocument();
    expect(screen.getByText(/answered by claude/)).toBeInTheDocument();
  });

  it('shows no tier badge when the run never escalated', async () => {
    mockRun(run({ trace: [{ type: 'tool_call', tool: 'x' }] }));
    renderWithClient(<RunTheatre id="r1" />);
    await screen.findByText('Called x');
    expect(screen.queryByText(/answered by/)).toBeNull();
  });

  it('computes elapsed time from created/updated timestamps for a terminal run', async () => {
    mockRun(run({ status: 'done', final: 'All done', created: '2026-09-29T10:00:00Z', updated: '2026-09-29T10:02:30Z' }));
    renderWithClient(<RunTheatre id="r1" />);
    expect(await screen.findByText('2m 30s')).toBeInTheDocument();
  });

  it('renders the final answer once the run is done', async () => {
    mockRun(run({ status: 'done', final: 'Cleaned up 12 files.' }));
    renderWithClient(<RunTheatre id="r1" />);
    expect(await screen.findByText('Cleaned up 12 files.')).toBeInTheDocument();
    expect(screen.getByText('Result')).toBeInTheDocument();
  });

  it('renders the error text once the run has failed', async () => {
    mockRun(run({ status: 'error', final: 'The desktop run failed unexpectedly.' }));
    renderWithClient(<RunTheatre id="r1" />);
    expect(await screen.findByText('The desktop run failed unexpectedly.')).toBeInTheDocument();
    expect(screen.getByText('Error')).toBeInTheDocument();
  });
});


describe('RunTheatre plan (PD-60)', () => {
  const plan = { steps: [{ title: 'Search flights' }, { title: 'Compare prices' }], revised: true, issues: ['too vague'], status: 'proposed' as const };

  it('shows the stored plan and approves it', async () => {
    const calls = mockFetch({ 'GET /api/runs/r1': () => run({ kind: 'plan', status: 'awaiting_plan', plan }), 'POST /api/plans/r1/approve': () => ({ status: 'running' }) });
    renderWithClient(<RunTheatre id="r1" />);
    expect(await screen.findByText('Search flights')).toBeInTheDocument();
    expect(screen.getByText('Compare prices')).toBeInTheDocument();
    expect(screen.getByText(/revised once/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /approve plan/i }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url === '/api/plans/r1/approve')).toBe(true));
  });

  it('rejects, and shows no buttons once decided', async () => {
    const calls = mockFetch({ 'GET /api/runs/r1': () => run({ kind: 'plan', status: 'awaiting_plan', plan }), 'POST /api/plans/r1/reject': () => ({ status: 'cancelled' }) });
    renderWithClient(<RunTheatre id="r1" />);
    fireEvent.click(await screen.findByRole('button', { name: /reject/i }));
    await waitFor(() => expect(calls.some((c) => c.url === '/api/plans/r1/reject')).toBe(true));
    cleanup();
    vi.unstubAllGlobals();
    mockFetch({ 'GET /api/runs/r1': () => run({ kind: 'plan', status: 'running', plan: { ...plan, status: 'approved' } }) });
    renderWithClient(<RunTheatre id="r1" />);
    expect(await screen.findAllByText('Search flights')).not.toHaveLength(0);
    expect(screen.queryByRole('button', { name: /approve plan/i })).toBeNull();
  });
});
