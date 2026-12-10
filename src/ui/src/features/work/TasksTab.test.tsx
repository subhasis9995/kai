import { fireEvent, screen, waitFor } from '@testing-library/react';
import type { AnchorHTMLAttributes, ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TasksTab } from './TasksTab';
import type { WorkItem } from '@/api/schema';
import { mockFetch, renderWithClient } from '@/test/utils';

vi.mock('@tanstack/react-router', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  Link: ({ to, children, params: _p, ...props }: { to: string; children: ReactNode; params?: unknown } & AnchorHTMLAttributes<HTMLAnchorElement>) => <a href={to} {...props}>{children}</a>,
}));
afterEach(() => vi.unstubAllGlobals());

const w = (over: Partial<WorkItem> = {}): WorkItem => ({
  source: 'blog', kind: 'blog', id: 'b1', key: 'blog:b1', title: 'Technical blog: Raft', status: 'done', step: 'Ready', progress: 1,
  started: '2026-10-10T10:00:00Z', finished: '2026-10-10T10:05:00Z', link: '/blog/b1', cancel: false, ...over,
});

describe('Activity Tasks tab', () => {
  it('lists old jobs, filters them, and removes a finished one', async () => {
    const calls = mockFetch({
      'GET /api/work/history': () => ({ work: [w(), w({ id: 'r1', key: 'research:r1', source: 'research', title: 'Research: EV market', status: 'running', step: 'Researching 2/8', progress: 0.25, cancel: true, finished: null })] }),
      'DELETE /api/work/blog/b1': () => ({ removed: 'blog:b1' }),
    });
    renderWithClient(<TasksTab />);
    expect(await screen.findByText('Technical blog: Raft')).toBeInTheDocument();
    expect(screen.getByText('Researching 2/8')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /cancel/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Remove Research: EV market' })).toBeNull();      // a running job cannot be removed
    fireEvent.click(screen.getByRole('button', { name: 'Finished' }));
    expect(screen.queryByText('Research: EV market')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Remove Technical blog: Raft' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.url.endsWith('/api/work/blog/b1'))).toBe(true));
  });

  it('a stopped job offers Resume', async () => {
    const calls = mockFetch({
      'GET /api/work/history': () => ({ work: [w({ status: 'failed', resume: true, error: 'Spending limit reached.', finished: '2026-10-10T10:02:00Z' })] }),
      'POST /api/work/blog/b1/resume': () => w({ status: 'running' }),
    });
    renderWithClient(<TasksTab />);
    expect(await screen.findByText('Spending limit reached.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /resume/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/api/work/blog/b1/resume'))).toBe(true));
  });

  it('Clear finished asks first, then clears', async () => {
    const calls = mockFetch({
      'GET /api/work/history': () => ({ work: [w()] }),
      'POST /api/work/clear': () => ({ cleared: 1 }),
    });
    renderWithClient(<TasksTab />);
    fireEvent.click(await screen.findByRole('button', { name: /clear finished \(1\)/i }));
    expect(calls.some((c) => c.url.includes('/api/work/clear'))).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.includes('/api/work/clear'))).toBe(true));
  });
});

describe('Token counts on jobs', () => {
  it('a task row shows local and Claude tokens, zero included', async () => {
    const tok = (l: number, c: number) => ({ local: { in: l, out: 0, total: l, calls: l ? 2 : 0, cost_usd: 0 }, claude: { in: c, out: 0, total: c, calls: c ? 1 : 0, cost_usd: 0.01 }, local_tokens: l, ext_tokens: c });
    mockFetch({ 'GET /api/work/history': () => ({ work: [w({ tokens: tok(12400, 3100) }), w({ id: 'b2', key: 'blog:b2', title: 'Free one', tokens: tok(0, 0) })] }) });
    renderWithClient(<TasksTab />);
    const badges = await screen.findAllByTestId('token-badge');
    expect(badges.map((b) => b.textContent)).toEqual(['local 12k · Claude 3.1k', 'local 0 · Claude 0']);
    expect(badges[0]).toHaveAttribute('title', expect.stringContaining('Claude: 3100 in'));
  });
});
