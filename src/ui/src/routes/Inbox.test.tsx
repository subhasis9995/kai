import { screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { InboxPage } from './Inbox';
import { mockFetch, renderWithClient } from '@/test/utils';

import type { AnchorHTMLAttributes, ReactNode } from 'react';

vi.mock('@tanstack/react-router', async (orig) => {
  const actual = await orig<Record<string, unknown>>();
  return {
    ...actual,
    useSearch: () => ({}),
    Link: ({ to, children, ...props }: { to: string; children: ReactNode } & AnchorHTMLAttributes<HTMLAnchorElement>) => (
      <a href={to} {...props}>
        {children}
      </a>
    ),
  };
});

afterEach(() => vi.unstubAllGlobals());

describe('InboxPage', () => {
  it('lists alerts only - ideas moved to Today, so there is no ideas filter', async () => {
    mockFetch({
      'GET /api/inbox': () => ({
        items: [{ id: 1, ts: '2026-09-28T08:00:00Z', category: 'watch', title: 'Price dropped', body: 'Widget is now 18', link: '/watches', read: 0, urgent: 0 }],
        counts: { unread: 1, badge: 1, by_category: { watch: 1 } },
      }),
      'GET /api/inbox/prefs': () => ({
        categories: { watch: { badge: true, toast: true, voice: false, digest: false, sinks: [] } },
        quiet_start: '22:00',
        quiet_end: '07:00',
        quiet_enabled: false,
        labels: { watch: 'Page and price watches' },
      }),
    });

    renderWithClient(<InboxPage />);

    expect(await screen.findByText('Price dropped')).toBeInTheDocument();
    expect(screen.getByText('1 unread')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open' })).toHaveAttribute('href', '/watches');
    expect(screen.queryByRole('option', { name: /ideas/i })).toBeNull();
    expect(screen.queryByText('Proactive Ideas')).toBeNull();
  });
});
