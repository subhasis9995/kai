import { fireEvent, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AnchorHTMLAttributes, ReactNode } from 'react';
import { ActivityPage } from './Activity';
import { mockFetch, renderWithClient } from '@/test/utils';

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

describe('ActivityPage - Unified Needs-you Queue & Tabs', () => {
  it('shows a pending review once with its mailbox chip and resolves it', async () => {
    let decided = false;
    const review = {
      id: 'rv-1',
      created: '2026-12-02T10:00:00Z',
      expires: new Date(Date.now() + 3600_000).toISOString(),
      status: 'pending',
      tool: 'mail_send',
      risk: 'WRITE_EXTERNAL',
      task_id: null,
      account: 'google:work@gmail.com',
      account_label: 'Work',
      account_color: '#2563EB',
      args: { to: ['boss@work.com'], subject: 'Q4' },
      version: 1,
      summary: 'Send Q4 report to boss@work.com',
      provenance: {},
      reason: 'external write',
    };

    mockFetch({
      'GET /api/agent/state': () => ({ paused: false, reason: '', pending_reviews: decided ? 0 : 1, tools: 10 }),
      'GET /api/reviews': () => ({ reviews: decided ? [] : [review] }),
      'GET /api/needs-you': () => ({
        count: decided ? 0 : 1,
        paused: false,
        reason: '',
        items: decided ? [] : [{ kind: 'review', id: 'rv-1', title: 'Send Q4 report', link: '/activity', account_label: 'Work' }],
        reviews: decided ? [] : [review],
      }),
      'GET /api/agent/activity': () => ({ status: 'idle', headline: 'Ready', paused: false, reason: '', running: [], needs_you: [], recent: [], reviews: [], receipts: [] }),
      'GET /api/receipts': () => ({ receipts: [] }),
      'GET /api/inbox': () => ({ items: [], counts: { unread: 0, badge: 0, by_category: {} } }),
      'POST /api/reviews/rv-1/decide': () => {
        decided = true;
        return { status: 'ok', reason: '', error_code: null, receipt_id: 'rc-1' };
      },
    });

    renderWithClient(<ActivityPage />);

    // Renders Needs you tab with count and mailbox chip
    expect(await screen.findByText('Send Q4 report to boss@work.com')).toBeInTheDocument();
    expect(screen.getAllByText('Work').length).toBeGreaterThan(0);
    expect(screen.getByRole('tab', { name: /Needs you \(1\)/i })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /Running/i })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /History/i })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /Alerts/i })).toBeInTheDocument();

    // Approve clears the review
    fireEvent.click(screen.getByRole('button', { name: /^Approve$/i }));
    expect(await screen.findByText('Nothing waiting')).toBeInTheDocument();
  });
});
