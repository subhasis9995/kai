import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import type { AnchorHTMLAttributes, ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ResearchPage, ResearchReportPage } from './Research';
import type { ResearchReport } from '@/api/researchHooks';
import { ResearchReportCard } from '@/features/research/ResearchReportCard';
import { WorkCard } from '@/features/work/WorkCard';
import { mockFetch, renderWithClient } from '@/test/utils';

vi.mock('@tanstack/react-router', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  useParams: () => ({}),
  Link: ({ to, children, params: _p, ...props }: { to: string; children: ReactNode; params?: unknown } & AnchorHTMLAttributes<HTMLAnchorElement>) => <a href={to} {...props}>{children}</a>,
}));
afterEach(() => vi.unstubAllGlobals());

const units = [
  { id: 'u1', question: 'EV battery market size India 2025', section: 's1', status: 'done', sources: 2, notes: 5 },
  { id: 'u2', question: 'Top EV battery makers in India', section: 's2', status: 'running', sources: 0, notes: 0 },
] as ResearchReport['units'];
const outline = [
  { id: 's1', title: 'Market size', goal: 'How big', units: ['u1'] },
  { id: 's2', title: 'Players', goal: 'Who competes', units: ['u2'] },
];
const report = (over: Partial<ResearchReport> = {}): ResearchReport => ({
  id: 'rsch_1', session: 's1', topic: 'EV batteries in India', lens: 'market', depth: 'standard', status: 'researching', step: 'Researching 2/2: Top EV battery makers in India',
  title: '', outline, units, sections_done: [], version: 0, cost: 0.42, error: '', flags: {}, created_at: '2026-10-10T10:00:00Z', updated_at: '2026-10-10T10:01:00Z', ...over,
});
const ready = (): ResearchReport => report({
  status: 'ready', step: 'Ready', title: 'EV batteries in India: report', version: 1, sections_done: ['s1', 's2'],
  units: units.map((u) => ({ ...u, status: 'done' })),
  report: {
    title: 'EV batteries in India: report', topic: 'EV batteries in India', lens: 'market', depth: 'standard', version: 1,
    summary: [{ type: 'headline', text: 'A young market with large planned capacity', cite: [1] }, { type: 'keypoints', items: [{ text: 'Capacity of 50 GWh is planned.', cite: [2] }] }],
    sections: [
      { id: 's1', title: 'Market size', goal: 'How big', confidence: 'high', blocks: [{ type: 'keypoints', items: [{ text: 'Valued at 3.2 billion dollars in 2024.', cite: [1] }] }], sources: [1] },
      { id: 's2', title: 'Players', goal: 'Who competes', confidence: 'low', blocks: [{ type: 'callout', tone: 'warn', text: 'The search found nothing usable for this section.' }], sources: [] },
    ],
    limitations: ['Forecasts differ between sources.'],
    sources: [{ n: 1, url: 'https://ev.example.org/a', title: 'EV market report', trust: 'web' }, { n: 2, url: 'https://www.gov.in/ev', title: 'Government EV policy', trust: 'official' }],
  },
  sources: [{ n: 1, url: 'https://ev.example.org/a', title: 'EV market report', trust: 'web' }, { n: 2, url: 'https://www.gov.in/ev', title: 'Government EV policy', trust: 'official' }],
});

describe('Research list page', () => {
  it('starts a report with the chosen lens and depth and lists reports with their controls', async () => {
    const calls = mockFetch({
      'GET /api/research': () => ({ reports: [report(), report({ id: 'rsch_2', topic: 'Solar', status: 'paused', step: 'Paused' })] }),
      'POST /api/research': () => report({ id: 'rsch_3' }),
      'POST /api/research/rsch_1/pause': () => report({ status: 'paused' }),
    });
    renderWithClient(<ResearchPage />);
    expect(await screen.findByText('Research: EV batteries in India')).toBeInTheDocument();
    expect(screen.getAllByText('Paused').length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: 'Resume Research: Solar' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Pause Research: EV batteries in India' }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/api/research/rsch_1/pause'))).toBe(true));
    fireEvent.change(screen.getByLabelText('What should I research?'), { target: { value: 'CRISPR gene editing' } });
    fireEvent.change(screen.getByLabelText('Lens'), { target: { value: 'academic' } });
    fireEvent.change(screen.getByLabelText('Depth'), { target: { value: 'deep' } });
    fireEvent.click(screen.getByRole('button', { name: /^research$/i }));
    await waitFor(() => {
      const post = calls.find((c) => c.method === 'POST' && c.url.endsWith('/api/research'));
      expect(post?.body).toMatchObject({ topic: 'CRISPR gene editing', lens: 'academic', depth: 'deep' });
    });
  });

  it('an empty list explains how to start', async () => {
    mockFetch({ 'GET /api/research': () => ({ reports: [] }) });
    renderWithClient(<ResearchPage />);
    expect(await screen.findByText('No research yet.')).toBeInTheDocument();
  });
});

describe('Research report page', () => {
  it('shows the live checklist of sections while it researches', async () => {
    mockFetch({ 'GET /api/research/rsch_1': () => report() });
    renderWithClient(<ResearchReportPage reportId="rsch_1" />);
    const bar = await screen.findByRole('progressbar');
    expect(bar).toBeInTheDocument();
    expect(screen.getByText('Researching 2/2: Top EV battery makers in India', { exact: false })).toBeInTheDocument();
    const states = Array.from(document.querySelectorAll('li[data-state]')).map((li) => [li.textContent, li.getAttribute('data-state')]);
    expect(states).toEqual([['Market size', 'todo'], ['Players', 'running']]);
    expect(screen.getByRole('button', { name: /^Pause Research: EV batteries/i })).toBeInTheDocument();
  });

  it('a deep plan can be edited and approved', async () => {
    const calls = mockFetch({
      'GET /api/research/rsch_1': () => report({ status: 'awaiting_plan', step: 'Review the plan, then approve', units: units.map((u) => ({ ...u, status: 'todo' })) }),
      'DELETE /api/research/rsch_1/questions/u2': () => report(),
      'POST /api/research/rsch_1/questions': () => report(),
      'POST /api/research/rsch_1/approve': () => report(),
    });
    renderWithClient(<ResearchReportPage reportId="rsch_1" />);
    const plan = await screen.findByLabelText('Research plan');
    expect(within(plan).getByText('Top EV battery makers in India')).toBeInTheDocument();
    fireEvent.click(within(plan).getByRole('button', { name: 'Remove question: Top EV battery makers in India' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.url.endsWith('/questions/u2'))).toBe(true));
    fireEvent.change(within(plan).getByLabelText('Add a question'), { target: { value: 'Which states give EV battery subsidies?' } });
    fireEvent.click(within(plan).getByRole('button', { name: /add/i }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/questions'))).toBe(true));
    fireEvent.click(screen.getByRole('button', { name: /approve plan/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/approve'))).toBe(true));
  });

  it('renders the finished report: summary, sections with confidence, limits and numbered sources', async () => {
    mockFetch({ 'GET /api/research/rsch_1': () => ready() });
    renderWithClient(<ResearchReportPage reportId="rsch_1" />);
    expect(await screen.findByRole('heading', { name: 'EV batteries in India: report' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Executive summary' })).toBeInTheDocument();
    const market = screen.getByRole('region', { name: 'Market size' });
    expect(within(market).getByText('high confidence')).toBeInTheDocument();
    expect(within(market).getByText(/Valued at 3.2 billion dollars/)).toBeInTheDocument();
    expect(within(screen.getByRole('region', { name: 'Players' })).getByText('low confidence')).toBeInTheDocument();
    expect(screen.getByText('Forecasts differ between sources.')).toBeInTheDocument();
    const refs = screen.getByRole('region', { name: 'Sources' });
    expect(within(refs).getByRole('link', { name: 'Government EV policy' })).toHaveAttribute('href', 'https://www.gov.in/ev');
    expect(within(refs).getByText('official')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /markdown/i })).toHaveAttribute('href', '/api/research/rsch_1/markdown');
    expect(screen.getByRole('navigation', { name: 'Report contents' })).toBeInTheDocument();
  });

  it('asks a question and goes deeper from the finished report', async () => {
    const calls = mockFetch({
      'GET /api/research/rsch_1': () => ready(),
      'POST /api/research/rsch_1/ask': () => ({ answer: 'Valued at 3.2 billion dollars [1].', covered: true, cites: [1] }),
      'POST /api/research/rsch_1/deepen': () => report({ status: 'researching', version: 1 }),
    });
    renderWithClient(<ResearchReportPage reportId="rsch_1" />);
    const box = await screen.findByLabelText('Ask a question or say what to add');
    fireEvent.change(box, { target: { value: 'How big was the market?' } });
    fireEvent.click(screen.getByRole('button', { name: /^ask$/i }));
    expect(await screen.findByText('Valued at 3.2 billion dollars [1].')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Ask a question or say what to add'), { target: { value: 'government policy' } });
    fireEvent.click(screen.getByRole('button', { name: /go deeper/i }));
    await waitFor(() => {
      const d = calls.find((c) => c.url.endsWith('/deepen'));
      expect(d?.body).toEqual({ text: 'government policy' });
    });
  });

  it('a failed report shows the reason and Resume', async () => {
    const calls = mockFetch({
      'GET /api/research/rsch_1': () => report({ status: 'failed', step: 'Stopped', error: 'The report reached its spending limit.' }),
      'POST /api/research/rsch_1/resume': () => report(),
    });
    renderWithClient(<ResearchReportPage reportId="rsch_1" />);
    expect(await screen.findByText('The report reached its spending limit.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Resume Research: EV batteries/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/resume'))).toBe(true));
  });
});

describe('Chat cards', () => {
  it('the work card pauses a running job and approves a waiting plan', async () => {
    const calls = mockFetch({
      'GET /api/work/research/rsch_1': () => ({ source: 'research', kind: 'research', id: 'rsch_1', key: 'research:rsch_1', title: 'Research: EV', status: 'running', step: 'Researching 1/4', progress: 0.2, started: '2026-10-10T10:00:00Z', pause: true, resume: false, cancel: true }),
      'POST /api/work/research/rsch_1/pause': () => ({}),
    });
    renderWithClient(<WorkCard source="research" id="rsch_1" />);
    fireEvent.click(await screen.findByRole('button', { name: /pause/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/api/work/research/rsch_1/pause'))).toBe(true));
  });

  it('a waiting plan shows the Approve plan button', async () => {
    const calls = mockFetch({
      'GET /api/work/research/rsch_2': () => ({ source: 'research', kind: 'research', id: 'rsch_2', key: 'research:rsch_2', title: 'Research: Solar', status: 'waiting', step: 'Review the plan, then approve', started: '2026-10-10T10:00:00Z', resume: true, resume_label: 'Approve plan', cancel: true }),
      'POST /api/work/research/rsch_2/resume': () => ({}),
    });
    renderWithClient(<WorkCard source="research" id="rsch_2" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Approve plan' }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/api/work/research/rsch_2/resume'))).toBe(true));
  });

  it('the chat gets an Open report link once there is a report', async () => {
    mockFetch({ 'GET /api/research/rsch_1': () => ready() });
    renderWithClient(<ResearchReportCard id="rsch_1" />);
    expect(await screen.findByRole('link', { name: 'Open report' })).toHaveAttribute('href', '/research/$reportId');
  });
});

describe('Research settings', () => {
  it('shows the cap and approval mode and saves a new cap', async () => {
    const calls = mockFetch({
      'GET /api/research': () => ({ reports: [] }),
      'GET /api/research/settings': () => ({ budget_usd: 3, approve_plan: 'deep', budget_max_usd: 30 }),
      'PUT /api/research/settings': () => ({ budget_usd: 5, approve_plan: 'deep', budget_max_usd: 30 }),
    });
    renderWithClient(<ResearchPage />);
    expect(await screen.findByText(/\$3\.00 per report, plan approval for deep runs/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Spending cap per report'), { target: { value: '5' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({ budget_usd: 5 }));
  });
});
