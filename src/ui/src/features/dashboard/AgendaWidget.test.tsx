import { screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AgendaWidget } from './AgendaWidget';
import { mockFetch, renderWithClient } from '@/test/utils';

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

describe('AgendaWidget', () => {
  it('shows the next few events and a link to the full calendar when Google is connected', async () => {
    mockFetch({
      'GET /api/google/status': () => ({ client_configured: true, connected: true, email: 'me@x.com', status: 'ok', scopes: ['calendar.read'], redirect_uri: '' }),
      'GET /api/google/calendar': () => ({
        events: [
          { id: '1', summary: 'Standup', location: '', start: { dateTime: '2026-09-28T09:00:00Z' }, end: { dateTime: '2026-09-28T09:30:00Z' }, attendees: [], link: '' },
          { id: '2', summary: '1:1 with Sam', location: '', start: { dateTime: '2026-09-29T10:00:00Z' }, end: { dateTime: '2026-09-29T10:30:00Z' }, attendees: [], link: '' },
        ],
      }),
    });

    renderWithClient(<AgendaWidget />);

    expect(await screen.findByText('Standup')).toBeInTheDocument();
    expect(screen.getByText('1:1 with Sam')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /open calendar/i })).toHaveAttribute('href', '/calendar');
  });

  it('offers to connect Google Calendar when not connected', async () => {
    mockFetch({
      'GET /api/google/status': () => ({ client_configured: true, connected: false, email: null, status: 'disconnected', scopes: [], redirect_uri: '' }),
    });

    renderWithClient(<AgendaWidget />);

    expect(await screen.findByText(/connect google calendar/i)).toBeInTheDocument();
    expect(screen.queryByText('Standup')).toBeNull();
  });
});
