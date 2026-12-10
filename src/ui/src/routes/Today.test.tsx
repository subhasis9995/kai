import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Today } from './Today';
import { mockFetch, renderWithClient } from '@/test/utils';
import { useUi } from '@/store/ui';

import type { AnchorHTMLAttributes, ReactNode } from 'react';

vi.mock('@tanstack/react-router', async (orig) => {
  const actual = await orig<Record<string, unknown>>();
  return {
    ...actual,
    Link: ({ to, children, ...props }: { to: string; children: ReactNode } & AnchorHTMLAttributes<HTMLAnchorElement>) => (
      <a href={to} {...props}>
        {children}
      </a>
    ),
  };
});

afterEach(() => vi.unstubAllGlobals());

describe('Today (dashboard)', () => {
  it('is full-width - no embedded chat dock (chat now lives in the persistent Shell column, PE-16) - and still shows the card feed', async () => {
    mockFetch({
      'GET /api/cards': () => ({ cards: [{ id: 1, kind: 'news', title: 'Big headline', body: 'body', starred: false, day: '2026-09-28', ts: '2026-09-28T00:00:00Z', sources: [] }] }),
      'GET /api/jobs': () => ({ jobs: [] }),
      'GET /api/google/status': () => ({ client_configured: true, connected: false, email: null, status: 'disconnected', scopes: [], redirect_uri: '' }),
      'GET /api/todo': () => ({ todo: [{ id: 1, title: 'Write report', due: '2026-10-01', done: false, source: '', goal_id: null, created_at: '2026-09-29T00:00:00Z', done_at: null }] }),
    });

    renderWithClient(<Today />);

    expect(screen.queryByRole('complementary', { name: 'Ask Kai' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Ask Kai' })).toBeNull();
    expect(await screen.findByText('Big headline')).toBeInTheDocument();
  });

  it('shows the to-do widget with upcoming open items and a link to the full page (C-U4, PC-39)', async () => {
    mockFetch({
      'GET /api/cards': () => ({ cards: [] }),
      'GET /api/jobs': () => ({ jobs: [] }),
      'GET /api/google/status': () => ({ client_configured: true, connected: false, email: null, status: 'disconnected', scopes: [], redirect_uri: '' }),
      'GET /api/todo': () => ({ todo: [{ id: 1, title: 'Write report', due: '2026-10-01', done: false, source: '', goal_id: null, created_at: '2026-09-29T00:00:00Z', done_at: null }] }),
    });

    renderWithClient(<Today />);

    expect(await screen.findByText('Write report')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /view all/i })).toHaveAttribute('href', '/todo');
  });

  it('shows an active-runs strip and opens the Run Theatre companion on click (C-U7, PC-42)', async () => {
    useUi.setState({ companion: null });
    mockFetch({
      'GET /api/cards': () => ({ cards: [] }),
      'GET /api/jobs': () => ({ jobs: [] }),
      'GET /api/google/status': () => ({ client_configured: true, connected: false, email: null, status: 'disconnected', scopes: [], redirect_uri: '' }),
      'GET /api/todo': () => ({ todo: [] }),
      'GET /api/work': () => ({
        work: [
          { source: 'runs', kind: 'browser', id: 'run-1', key: 'runs:run-1', title: 'Book a table', status: 'running', step: '3 steps so far', progress: null,
            started: '2026-09-29T00:00:00Z', updated: '2026-09-29T00:01:00Z', finished: null, session: 's1', link: '/browser', cancel: true, steps: [] },
          { source: 'stocks', kind: 'stock', id: 'r1', key: 'stocks:r1', title: 'Stock review: TCS', status: 'running', step: 'Reading the news', progress: 0.55,
            started: '2026-09-29T00:00:00Z', updated: '2026-09-29T00:01:00Z', finished: null, session: 's1', link: '/chat/s1', cancel: true, steps: [] },
        ],
      }),
    });

    renderWithClient(<Today />);

    expect(await screen.findByText('Book a table')).toBeInTheDocument();
    expect(screen.getByText('Stock review: TCS')).toBeInTheDocument();   // every job source shows here, not only agent runs
    await userEvent.click(screen.getByText('Book a table'));
    expect(useUi.getState().companion).toEqual({ kind: 'run', id: 'run-1', title: 'Book a table' });
  });

  it('shows rule-based suggestions with their evidence and Do it; they no longer live in the inbox', async () => {
    const calls = mockFetch({
      'GET /api/cards': () => ({ cards: [] }),
      'GET /api/jobs': () => ({ jobs: [] }),
      'GET /api/google/status': () => ({ client_configured: true, connected: false, email: null, status: 'disconnected', scopes: [], redirect_uri: '' }),
      'GET /api/todo': () => ({ todo: [] }),
      'GET /api/ideas': () => ({
        ideas: [
          { id: 101, title: 'Reply to Boss', body: 'Boss asked for numbers', kind: 'mail', status: 'new',
            evidence: [{ kind: 'mail', ref: 't1', quote: 'Send summary by EOD', from: 'Boss' }], action: { type: 'task', prompt: 'Draft reply' }, result: '' },
        ],
      }),
      'POST /api/ideas/101/accept': () => ({ id: 101, status: 'accepted', result: 'task #7' }),
    });

    renderWithClient(<Today />);

    const card = await screen.findByLabelText('Idea Reply to Boss');
    expect(screen.getByRole('heading', { name: 'Suggestions' })).toBeInTheDocument();
    expect(card).toHaveTextContent('Send summary by EOD');
    await userEvent.click(screen.getByRole('button', { name: 'Do it' }));
    expect(calls.some((c) => c.method === 'POST' && c.url.includes('/api/ideas/101/accept'))).toBe(true);
  });

  it('hides the suggestions tile when there are none', async () => {
    mockFetch({
      'GET /api/cards': () => ({ cards: [] }),
      'GET /api/jobs': () => ({ jobs: [] }),
      'GET /api/google/status': () => ({ client_configured: true, connected: false, email: null, status: 'disconnected', scopes: [], redirect_uri: '' }),
      'GET /api/todo': () => ({ todo: [] }),
      'GET /api/ideas': () => ({ ideas: [] }),
    });

    renderWithClient(<Today />);

    expect(await screen.findByText('Your day at a glance')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Suggestions' })).toBeNull();
  });

  it('shows three suggestions until asked for the rest', async () => {
    const idea = (id: number) => ({ id, title: `Suggestion ${id}`, body: '', kind: 'mail', status: 'new', evidence: [], action: { type: 'task' }, result: '' });
    mockFetch({
      'GET /api/cards': () => ({ cards: [] }),
      'GET /api/jobs': () => ({ jobs: [] }),
      'GET /api/google/status': () => ({ client_configured: true, connected: false, email: null, status: 'disconnected', scopes: [], redirect_uri: '' }),
      'GET /api/todo': () => ({ todo: [] }),
      'GET /api/ideas': () => ({ ideas: [1, 2, 3, 4, 5].map(idea) }),
    });

    renderWithClient(<Today />);

    expect(await screen.findByText('Suggestion 3')).toBeInTheDocument();
    expect(screen.queryByText('Suggestion 4')).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Show all 5' }));
    expect(screen.getByText('Suggestion 5')).toBeInTheDocument();
  });
});
