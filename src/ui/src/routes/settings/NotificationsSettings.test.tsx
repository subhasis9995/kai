import { screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { NotificationsSettings } from './NotificationsSettings';
import { mockFetch, renderWithClient } from '@/test/utils';

afterEach(() => vi.unstubAllGlobals());

describe('NotificationsSettings', () => {
  it('renders quiet hours and alert channels for active categories', async () => {
    mockFetch({
      'GET /api/inbox/prefs': () => ({
        categories: {
          needs_you: { badge: true, toast: true, voice: false, digest: false, sinks: [] },
          watch: { badge: true, toast: false, voice: false, digest: true, sinks: [] },
          routine: { badge: true, toast: true, voice: false, digest: false, sinks: [] },
          goal: { badge: false, toast: false, voice: false, digest: true, sinks: [] },
          system: { badge: true, toast: true, voice: false, digest: false, sinks: [] },
          mail: { badge: true, toast: false, voice: false, digest: false, sinks: [] },
        },
        quiet_start: '22:00',
        quiet_end: '07:00',
        quiet_enabled: true,
        labels: {
          needs_you: 'Things waiting for you (approvals, hand-offs)',
          watch: 'Page and price watches',
          routine: 'Routines',
          goal: 'Goals and milestones',
          system: 'System',
          mail: 'Mail',
        },
      }),
    });

    renderWithClient(<NotificationsSettings />);

    // Title and Quiet hours
    expect(await screen.findByText('Quiet Hours & Do Not Disturb')).toBeInTheDocument();
    expect(screen.getByText('Alert Channels by Category')).toBeInTheDocument();

    // Check that active review & alert categories are shown
    expect(screen.getByText('Approvals & Hand-offs')).toBeInTheDocument();
    expect(screen.getByText('Page & Price Watches')).toBeInTheDocument();
    expect(screen.getByText('Routines & Automations')).toBeInTheDocument();
    expect(screen.getByText('Goals & Milestones')).toBeInTheDocument();
    expect(screen.getByText('System & Security')).toBeInTheDocument();

    // Verify "Mail" category is excluded from notification channels matrix
    expect(screen.queryByText(/^Mail$/)).toBeNull();
  });
});
