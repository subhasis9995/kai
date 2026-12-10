import { fireEvent, screen, waitFor } from '@testing-library/react';
import type { AnchorHTMLAttributes, ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BuildJobPage, BuildPage } from './Build';
import type { BuildJob } from '@/api/buildHooks';
import { BuildJobCard } from '@/features/build/BuildCard';
import { mockFetch, renderWithClient } from '@/test/utils';

vi.mock('@tanstack/react-router', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  useParams: () => ({}),
  Link: ({ to, children, params: _p, ...props }: { to: string; children: ReactNode; params?: unknown } & AnchorHTMLAttributes<HTMLAnchorElement>) => <a href={to} {...props}>{children}</a>,
}));
afterEach(() => vi.unstubAllGlobals());

const job = (over: Partial<BuildJob> = {}): BuildJob => ({
  id: 'bld_1', session: 's1', title: 'A tiny todo CLI', idea: 'a tiny todo cli', workspace: 'C:/p/todo', status: 'running', phase: 'architecture', step: 'Writing the architecture',
  cost: 0.8, error: '', flags: { done: ['bootstrap', 'brief', 'prd'], gates: ['prd'] }, created_at: '2026-12-02T10:00:00Z', updated_at: '2026-12-02T10:01:00Z',
  board: null, board_error: '', tail: '', ...over,
});
const board = {
  initiative: 'todo', total: 2, done: 1, progress: 0.5, complete: false, ready: [], blocked: [], problems: [], open_questions: 0,
  columns: [
    { id: 'backlog', title: 'Backlog', cards: [{ ref: '1.2', title: 'List tasks', status: 'draft', epic: 'epic-1', blocked_reason: '', hitl: false, after: [] }] },
    { id: 'done', title: 'Done', cards: [{ ref: '1.1', title: 'Add a task', status: 'done', epic: 'epic-1', blocked_reason: '', hitl: false, after: [] }] },
  ],
};

describe('Build list', () => {
  it('starts a build from the idea box', async () => {
    const calls = mockFetch({ 'GET /api/build': () => ({ jobs: [] }), 'GET /api/build/settings': () => ({ budget_usd: 10, budget_max_usd: 30, run_usd: 2, wall_minutes: 240, gates: ['prd'], all_gates: ['prd', 'architecture'] }), 'POST /api/build': () => job() });
    renderWithClient(<BuildPage />);
    expect(await screen.findByText('Nothing built yet.')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('What should I build?'), { target: { value: 'a tiny todo cli' } });
    fireEvent.click(screen.getByRole('button', { name: /^build$/i }));
    await waitFor(() => expect(calls.find((c) => c.method === 'POST' && c.url.endsWith('/api/build'))?.body).toMatchObject({ idea: 'a tiny todo cli' }));
  });

  it('lists jobs with status and controls', async () => {
    mockFetch({ 'GET /api/build': () => ({ jobs: [job()] }), 'GET /api/build/settings': () => ({ budget_usd: 10, budget_max_usd: 30, run_usd: 2, wall_minutes: 240, gates: [], all_gates: ['prd'] }) });
    renderWithClient(<BuildPage />);
    expect(await screen.findByText('Build: A tiny todo CLI')).toBeInTheDocument();
    expect(screen.getByText('Building')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Pause Build: A tiny todo CLI/ })).toBeInTheDocument();
  });
});

describe('Build job page', () => {
  it('shows the phase stepper and marks the current phase', async () => {
    mockFetch({ 'GET /api/build/bld_1': () => job(), 'GET /api/build/bld_1/artifacts': () => ({ artifacts: [] }) });
    renderWithClient(<BuildJobPage jobId="bld_1" />);
    const steps = await screen.findByRole('list', { name: 'Build phases' });
    expect(steps.querySelector('[aria-current="step"]')?.textContent).toContain('Architecture');
    expect(screen.getByText('No documents yet.')).toBeInTheDocument();
  });

  it('at a gate shows the document and approves or requests changes', async () => {
    const calls = mockFetch({
      'GET /api/build/bld_1': () => job({ status: 'awaiting_approval', phase: 'prd', flags: { done: ['bootstrap', 'brief', 'prd'], gate: 'prd' } }),
      'GET /api/build/bld_1/artifacts': () => ({ artifacts: [{ path: 'initiative-a/prd.md', size: 20 }, { path: 'initiative-a/brief.md', size: 10 }] }),
      'GET /api/build/bld_1/artifact': () => new Response('# The PRD\n\nR1 add a task', { status: 200, headers: { 'Content-Type': 'text/markdown' } }),
      'POST /api/build/bld_1/approve': () => job(),
      'POST /api/build/bld_1/changes': () => job(),
    });
    renderWithClient(<BuildJobPage jobId="bld_1" />);
    expect(await screen.findByRole('heading', { name: 'The PRD' })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('What should change?'), { target: { value: 'add export' } });
    fireEvent.click(screen.getByRole('button', { name: 'Request changes' }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith('/changes'))?.body).toEqual({ comment: 'add export' }));
    fireEvent.click(screen.getByRole('button', { name: /approve/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/approve'))).toBe(true));
  });

  it('shows the story board, a stop reason and a resume button for a stopped build', async () => {
    mockFetch({
      'GET /api/build/bld_1': () => job({ status: 'blocked', phase: 'build', error: 'Story 1.2 is blocked: tests fail', flags: { done: ['bootstrap', 'brief', 'prd', 'architecture', 'stories'], stories: { done: 1, total: 2 } }, board }),
      'GET /api/build/bld_1/artifacts': () => ({ artifacts: [] }),
    });
    renderWithClient(<BuildJobPage jobId="bld_1" />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Story 1.2 is blocked');
    expect(screen.getByRole('button', { name: /^Resume/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: /Stories/ }));
    expect(screen.getByText('List tasks')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Done, 1' })).toBeInTheDocument();
  });
});

describe('Document changes', () => {
  it('shows what a rewrite changed, with a toggle back to the final text', async () => {
    mockFetch({
      'GET /api/build/bld_1': () => job({ status: 'awaiting_approval', phase: 'prd', flags: { done: ['prd'], gate: 'prd' } }),
      'GET /api/build/bld_1/artifacts': () => ({ artifacts: [{ path: 'a/prd.md', size: 9 }] }),
      'GET /api/build/bld_1/artifact': () => new Response('# PRD\nR1 add\nR2 export', { status: 200 }),
      'GET /api/build/bld_1/artifact/previous': () => new Response('# PRD\nR1 add', { status: 200 }),
    });
    renderWithClient(<BuildJobPage jobId="bld_1" />);
    const changes = await screen.findByLabelText('Changes');
    expect(changes).toHaveTextContent('added: R2 export');
    expect(screen.getByText(/1 line changed/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show final text' }));
    expect(await screen.findByRole('heading', { name: 'PRD' })).toBeInTheDocument();
  });

  it('shows plain text when there is no earlier version', async () => {
    mockFetch({
      'GET /api/build/bld_1': () => job({ status: 'awaiting_approval', phase: 'prd', flags: { done: ['prd'], gate: 'prd' } }),
      'GET /api/build/bld_1/artifacts': () => ({ artifacts: [{ path: 'a/prd.md', size: 9 }] }),
      'GET /api/build/bld_1/artifact': () => new Response('# PRD only', { status: 200 }),
      'GET /api/build/bld_1/artifact/previous': () => new Response('{}', { status: 404 }),
    });
    renderWithClient(<BuildJobPage jobId="bld_1" />);
    expect(await screen.findByRole('heading', { name: 'PRD only' })).toBeInTheDocument();
    expect(screen.queryByLabelText('Changes')).toBeNull();
  });
});

describe('Delivery', () => {
  it('shows how to run it and pushes only after the confirm dialog', async () => {
    const done = job({ status: 'done', phase: 'deliver', flags: { done: ['deliver'], summary: { stories: 2, done: 2, progress: 1, branch: 'epic-1', run: ['npm install', 'npm test'], doc: '_bmad-output/DELIVERY.md' } } });
    const calls = mockFetch({ 'GET /api/build/bld_1': () => done, 'GET /api/build/bld_1/artifacts': () => ({ artifacts: [] }), 'POST /api/build/bld_1/push': () => done });
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    renderWithClient(<BuildJobPage jobId="bld_1" />);
    expect(await screen.findByLabelText('How to run')).toHaveTextContent('npm install');
    fireEvent.click(screen.getByRole('button', { name: 'Push branch' }));
    expect(calls.some((c) => c.url.endsWith('/push'))).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Push branch' }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith('/push'))?.body).toEqual({ remote: 'origin', confirm: true }));
    confirm.mockRestore();
  });
});

describe('Build chat card', () => {
  it('links to the build page with a Review label at a gate', async () => {
    mockFetch({ 'GET /api/build/bld_1': () => job({ status: 'awaiting_approval' }) });
    renderWithClient(<BuildJobCard id="bld_1" />);
    expect(await screen.findByRole('link', { name: 'Review' })).toHaveAttribute('href', '/build/$jobId');
    expect(screen.getByText(/Needs your approval/)).toBeInTheDocument();
  });
});
