import { fireEvent, screen, waitFor } from '@testing-library/react';
import type { AnchorHTMLAttributes, ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ThreadsWidget } from './ThreadsWidget';
import { mockFetch, renderWithClient } from '@/test/utils';

vi.mock('@tanstack/react-router', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  Link: ({ to, children, params: _p, ...props }: { to: string; children: ReactNode; params?: unknown } & AnchorHTMLAttributes<HTMLAnchorElement>) => <a href={to} {...props}>{children}</a>,
}));
afterEach(() => vi.unstubAllGlobals());

const t = (over: Record<string, unknown>) => ({ type: 'thread', id: 'x', ref: 'T-1', title: 'Learn Rust', stage: 'pursued', state: 'open', resolution: '', health: 'moving', reason: '', next: 'Find sources', progress: 0, ask: null, created_at: '', last_activity_at: '', rev: 1, private: false, ...over });
const counts = { state: { open: 2, parked: 0, resolved: 0 }, stage: { captured: 0, shaped: 0, pursued: 2 } };

describe('Today threads widget', () => {
  it('shows what needs you with answer buttons, and what is in motion', async () => {
    const calls = mockFetch({
      'GET /api/threads': () => ({ counts, threads: [t({}), t({ id: 'y', ref: 'T-2', title: 'Run a marathon', health: 'needs_you', ask: { id: 9, question: 'Which plan?', options: ['A', 'B'] } })] }),
      'POST /api/threads/T-2/answer': () => t({}),
    });
    renderWithClient(<ThreadsWidget />);
    expect(await screen.findByText('Which plan?')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'In motion' })).toHaveTextContent('Learn Rust');
    fireEvent.click(screen.getByRole('button', { name: 'B' }));
    await waitFor(() => expect(calls.find((c) => c.method === 'POST' && c.url === '/api/threads/T-2/answer')?.body).toEqual({ ask_id: 9, answer: 'B' }));
  });

  it('renders nothing when no thread is pursued', async () => {
    mockFetch({ 'GET /api/threads': () => ({ counts, threads: [] }) });
    const { container } = renderWithClient(<ThreadsWidget />);
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });
});
